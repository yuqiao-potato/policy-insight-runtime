from __future__ import annotations

from datetime import UTC, datetime, timedelta

from policy_runtime.infrastructure.adapters import get_policy_substrate_adapter
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.models.notifications import (
    NotificationReceiptStateModel,
    NotificationSendModel,
)
from policy_runtime.infrastructure.db.session import SessionLocal
from policy_runtime.domains.crawling.source_repository import acquire_dispatch_lease
from policy_runtime.runtime.notifications import (
    NotificationRecipient,
    NotificationRequest,
    build_notification_service,
)

_BREAKING_NEWS_KEYS = {"breaking-news", "breaking-news-alert"}
_SUCCESSFUL_DELIVERY_STATUSES = {"sent", "acknowledged"}
_COUNTRY_CODE_TO_LABEL = {
    "NG": "NG",
    "TZ": "TZ",
    "KE": "KE",
    "UG": "UG",
}
_COUNTRY_NAME_TO_CODE = {
    "nigeria": "NG",
    "tanzania": "TZ",
    "kenya": "KE",
    "uganda": "UG",
}
_GAMBLING_TERMS = (
    "betting",
    "casino",
    "gambling",
    "gaming",
    "igaming",
    "lottery",
    "sportsbook",
    "slot",
    "博彩",
    "彩票",
    "赌博",
)
_POLICY_TERMS = (
    "aml",
    "advertising",
    "ban",
    "compliance",
    "directive",
    "enforcement",
    "fine",
    "framework",
    "law",
    "license",
    "licence",
    "licensing",
    "penalty",
    "prohibition",
    "regulation",
    "regulatory",
    "supervision",
    "suspension",
    "tax",
    "广告",
    "处罚",
    "法案",
    "合规",
    "牌照",
    "税",
    "执法",
    "监管",
    "暂停",
)
_DEFAULT_COUNTRY_CODES = ("KE", "NG", "TZ", "UG")


def scan_runtime_breaking_news(
    *,
    country_codes: list[str] | None = None,
    scan_limit: int | None = None,
) -> dict[str, object]:
    settings = RuntimeSettings.from_env()
    lease_acquired = _acquire_breaking_news_scan_lease(settings)
    if not lease_acquired:
        return {
            "scanned_count": 0,
            "candidate_count": 0,
            "sent_count": 0,
            "skipped_duplicate_count": 0,
            "failed_count": 0,
            "skipped_reason": "scan lease is held by another worker",
            "target_counts": {"group": 0, "dm": 0},
            "preview_titles": [],
        }
    resolved_countries = _normalize_country_codes(country_codes) or list(_DEFAULT_COUNTRY_CODES)
    rows = get_policy_substrate_adapter().list_recent_policy_events_by_countries(
        country_codes=resolved_countries,
        limit=max(1, int(scan_limit or settings.breaking_news_scan_limit)),
    )
    candidates = [_build_candidate(row) for row in rows if _is_candidate(row)]
    selected = _select_breaking_news_candidates(candidates, settings=settings)
    group_targets = _resolve_group_targets(settings)
    dm_targets = _resolve_dm_targets(settings)
    service = build_notification_service()
    sent_count = 0
    skipped_duplicate_count = 0
    failed_count = 0
    preview_titles: list[str] = []
    for candidate in selected:
        source_ref = candidate["source_ref"]
        delivery_state = _successful_delivery_state_for_source_ref(source_ref)
        successful_group_targets = delivery_state["group_targets"]
        has_dm_receipt = delivery_state["has_dm_receipt"]
        pending_group_targets = [target for target in group_targets if target not in successful_group_targets]
        dm_pending = bool(dm_targets) and not has_dm_receipt
        if dm_pending and not pending_group_targets and group_targets:
            pending_group_targets = [group_targets[0]]
        if pending_group_targets:
            preview_titles.append(candidate["title"])
        elif group_targets:
            skipped_duplicate_count += 1
            continue

        if not group_targets:
            preview_titles.append(candidate["title"])
            failed_count += 1
            continue

        try:
            for group_target in pending_group_targets:
                recipients = dm_targets if dm_pending else []
                service.send_notification(
                    NotificationRequest(
                        notification_key="breaking-news",
                        title=candidate["title"],
                        body=candidate["body"],
                        group_chat_id=group_target,
                        recipients=recipients,
                        source_ref=source_ref,
                    )
                )
                if recipients:
                    dm_pending = False
                sent_count += 1
        except Exception:
            failed_count += 1
    return {
        "scanned_count": len(rows),
        "candidate_count": len(preview_titles),
        "sent_count": sent_count,
        "skipped_duplicate_count": skipped_duplicate_count,
        "failed_count": failed_count,
        "target_counts": {
            "group": len(group_targets),
            "dm": len(dm_targets),
        },
        "preview_titles": preview_titles[:5],
    }


def _acquire_breaking_news_scan_lease(settings: RuntimeSettings) -> bool:
    ttl_seconds = max(60, min(int(settings.breaking_news_scan_interval_seconds or 3600), 3600))
    expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
    try:
        with SessionLocal() as session:
            return acquire_dispatch_lease(
                session,
                lease_key="breaking-news-scan",
                owner="runtime-breaking-news-scan",
                expires_at=expires_at,
            )
    except Exception:
        return True


def _build_candidate(row: dict[str, object]) -> dict[str, object]:
    title = str(row.get("title") or "").strip()
    summary = str(row.get("summary") or "").strip()
    source_url = str(row.get("source_url") or "").strip()
    source_name = str(row.get("source_name") or "").strip()
    event_id = str(row.get("event_id") or "").strip()
    country = str(row.get("country") or "").strip().upper()
    published_at = str(row.get("published_at") or "").strip()
    source_ref = f"runtime-breaking-news:{event_id or source_url}".strip()
    body = _build_notification_body(
        title=title,
        summary=summary,
        source_name=source_name,
        source_url=source_url,
        published_at=published_at,
    )
    return {
        "event_id": event_id,
        "country": country,
        "title": title,
        "summary": summary,
        "source_url": source_url,
        "source_name": source_name,
        "published_at": published_at,
        "source_ref": source_ref,
        "body": body,
    }


def _select_breaking_news_candidates(
    candidates: list[dict[str, object]],
    *,
    settings: RuntimeSettings,
) -> list[dict[str, object]]:
    cutoff = datetime.now(UTC) - timedelta(hours=settings.breaking_news_lookback_hours)
    selected: list[dict[str, object]] = []
    seen_keys: set[str] = set()
    for candidate in candidates:
        title = str(candidate.get("title") or "")
        summary = str(candidate.get("summary") or "")
        source_url = str(candidate.get("source_url") or "")
        source_ref = str(candidate.get("source_ref") or "")
        published_at = _parse_timestamp(str(candidate.get("published_at") or ""))
        if not title or not summary or not source_url or published_at is None or published_at < cutoff:
            continue
        if source_ref in seen_keys:
            continue
        seen_keys.add(source_ref)
        selected.append(candidate)
    return selected


def _is_candidate(row: dict[str, object]) -> bool:
    title = str(row.get("title") or "").strip().lower()
    summary = str(row.get("summary") or "").strip().lower()
    source_url = str(row.get("source_url") or "").strip()
    if not title or not summary or not source_url:
        return False
    haystack = f"{title} {summary}"
    if not any(term in haystack for term in _GAMBLING_TERMS):
        return False
    if not any(term in haystack for term in _POLICY_TERMS):
        return False
    source_kind = str(row.get("source_kind") or "").strip().lower()
    institution_role = str(row.get("institution_role") or "").strip().lower()
    source_semantic_class = str(row.get("source_semantic_class") or "").strip().lower()
    if source_semantic_class in {"reference_inventory", "signal_only"}:
        return False
    if source_kind in {"reference_inventory", "signal_only", "aggregator"}:
        return False
    if institution_role in {"inventory", "news_aggregator"}:
        return False
    if len(summary) < 10:
        return False
    return True


def _successful_delivery_state_for_source_ref(source_ref: str) -> dict[str, object]:
    with SessionLocal() as session:
        rows = (
            session.query(
                NotificationSendModel.id,
                NotificationSendModel.group_receive_id,
                NotificationSendModel.receipt_status,
                NotificationSendModel.requires_receipt,
            )
            .filter(NotificationSendModel.notification_key.in_(_BREAKING_NEWS_KEYS))
            .filter(NotificationSendModel.source_ref == source_ref)
            .filter(NotificationSendModel.delivery_status.in_(_SUCCESSFUL_DELIVERY_STATUSES))
            .all()
        )
        send_ids = {
            str(row[0] or "").strip()
            for row in rows
            if bool(row[3]) and str(row[0] or "").strip()
        }
        receipt_count = 0
        if send_ids:
            receipt_count = (
                session.query(NotificationReceiptStateModel.id)
                .filter(NotificationReceiptStateModel.notification_send_id.in_(send_ids))
                .count()
            )
        group_targets = {
            str(row[1] or "").strip()
            for row in rows
            if str(row[1] or "").strip()
        }
        has_dm_receipt = receipt_count > 0
        return {"group_targets": group_targets, "has_dm_receipt": has_dm_receipt}


def _resolve_group_targets(settings: RuntimeSettings) -> list[str]:
    targets: list[str] = []
    for candidate in (
        list(settings.breaking_news_group_targets)
        + list(settings.notification_group_default_targets)
        + list(settings.notification_default_targets)
    ):
        normalized = str(candidate or "").strip()
        if normalized.startswith("oc_") and normalized not in targets:
            targets.append(normalized)
    return targets


def _resolve_dm_targets(settings: RuntimeSettings) -> list[NotificationRecipient]:
    targets: list[NotificationRecipient] = []
    raw_targets = list(settings.breaking_news_dm_targets)
    if not raw_targets:
        fallback = str(settings.daily_briefing_dispatch_receipt_target_id or "").strip()
        if fallback:
            raw_targets = [fallback]
    for candidate in raw_targets:
        normalized = str(candidate or "").strip()
        if not normalized:
            continue
        targets.append(
            NotificationRecipient(
                user_id=normalized,
                receive_id_type=_resolve_dm_receive_id_type(settings, target_id=normalized),
            )
        )
    return targets


def _resolve_dm_receive_id_type(settings: RuntimeSettings, *, target_id: str) -> str:
    if target_id.startswith("ou_"):
        return "open_id"
    if settings.breaking_news_dm_targets:
        return _normalize_dm_receive_id_type(settings.breaking_news_dm_target_type)
    fallback = str(settings.daily_briefing_dispatch_receipt_target_type or "").strip()
    return _normalize_dm_receive_id_type(fallback)


def _normalize_dm_receive_id_type(value: str) -> str:
    normalized = str(value or "").strip()
    if normalized in {"open_id", "user_id", "union_id", "email"}:
        return normalized
    return "open_id"


def _build_notification_body(
    *,
    title: str,
    summary: str,
    source_name: str,
    source_url: str,
    published_at: str,
) -> str:
    lines = [
        "突发博彩政策动态",
        "",
        "核心事实",
        f"- 标题：{title}",
        f"- 摘要：{summary}",
    ]
    if source_name:
        lines.append(f"- 来源：{source_name}")
    if published_at:
        lines.append(f"- 时间：{published_at}")
    lines.extend(
        [
            "",
            "业务含义",
            "这类变化可能影响牌照、税务、广告或执法节奏，建议继续跟踪官方口径。",
            "",
            "下一步关注",
            "- 继续盯后续通告、执行细则与生效时间。",
        ]
    )
    if source_url:
        lines.extend(["", "原文链接", f"- [{title}]({source_url})"])
    return "\n".join(lines)


def _parse_timestamp(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _normalize_country_codes(country_codes: list[str] | None) -> list[str]:
    normalized: list[str] = []
    for country in country_codes or []:
        raw = str(country or "").strip()
        if not raw:
            continue
        upper = raw.upper()
        code = upper if upper in _COUNTRY_CODE_TO_LABEL else _COUNTRY_NAME_TO_CODE.get(raw.casefold())
        if code and code not in normalized:
            normalized.append(code)
    return normalized
