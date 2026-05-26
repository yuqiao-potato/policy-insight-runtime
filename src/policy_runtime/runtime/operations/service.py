from __future__ import annotations

from datetime import UTC, datetime, timedelta

from policy_runtime.domains.crawling.service import dispatch_runtime_due_crawls_native
from policy_runtime.infrastructure.adapters.legacy_substrate import source_is_event_news
from policy_runtime.infrastructure.adapters import (
    get_legacy_operations_adapter,
    get_policy_substrate_adapter,
)
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.runtime.notifications import NotificationRequest, build_notification_service

_LATEST_PUSH_RECENT_HOURS = 24
_LATEST_PUSH_WATCH_DAYS = 14
_LATEST_PUSH_MAX_RECENT_ITEMS = 3
_LATEST_PUSH_MAX_WATCH_ITEMS = 2

_COUNTRY_NAME_TO_CODE = {
    "肯尼亚": "KE",
    "kenya": "KE",
    "尼日利亚": "NG",
    "nigeria": "NG",
    "坦桑尼亚": "TZ",
    "tanzania": "TZ",
    "乌干达": "UG",
    "uganda": "UG",
}
_COUNTRY_CODE_TO_LABEL = {
    "KE": "肯尼亚",
    "NG": "尼日利亚",
    "TZ": "坦桑尼亚",
    "UG": "乌干达",
}
_LOW_SIGNAL_TITLE_EXACT = {
    "gaming board of tanzania",
}
_LOW_SIGNAL_SUMMARY_FRAGMENTS = (
    "未涉及博彩监管政策",
    "未见明确新规",
    "未宣布新的税率",
    "未宣布新的税制",
    "未涉及博彩监管变化",
    "活动新闻",
)
_PREFERRED_SUMMARY_FRAGMENTS = (
    "宣布",
    "发布",
    "要求",
    "暂停",
    "停止",
    "调整",
    "更新",
    "directive",
    "suspension",
    "license",
    "licence",
    "compliance",
)


def generate_runtime_latest_push(
    *,
    chat_id: str | None = None,
    countries: list[str] | None = None,
    scan_limit: int = 500,
) -> dict[str, object]:
    resolved_targets = _resolve_latest_push_targets(chat_id=chat_id)
    country_codes = _normalize_country_codes(countries)
    items = _collect_runtime_latest_push_items(
        country_codes=country_codes,
        scan_limit=scan_limit,
    )
    generated_at_dt = _latest_push_now()
    generated_at = generated_at_dt.isoformat()

    title = "每日简报"
    body = _build_runtime_latest_push_body(items, generated_at_dt=generated_at_dt)
    service = build_notification_service()
    deliveries: list[dict[str, object]] = []

    for target_id in resolved_targets:
        result = service.send_notification(
            NotificationRequest(
                notification_key="generated_latest_push",
                title=title,
                body=body,
                group_chat_id=target_id,
                recipients=[],
            )
        )
        deliveries.append(
            {
                "notification_id": result.notification_id,
                "target_id": target_id,
                "receive_id_type": "chat_id",
                "message_id": result.group_message_id,
            }
        )

    primary = deliveries[0] if deliveries else {}
    return {
        "sent": bool(deliveries),
        "delivery_mode": "runtime_notification",
        "chat_id": primary.get("target_id") if len(resolved_targets) == 1 else None,
        "item_count": len(items),
        "message_id": primary.get("message_id"),
        "request_id": None,
        "status_code": None,
        "target_ids": resolved_targets,
        "response_refs": [
            str(delivery.get("message_id") or delivery.get("target_id") or "").strip()
            for delivery in deliveries
            if str(delivery.get("message_id") or delivery.get("target_id") or "").strip()
        ],
        "deliveries": deliveries,
        "generated_at": generated_at,
        "items": items,
    }


def _collect_runtime_latest_push_items(
    *,
    country_codes: list[str],
    scan_limit: int,
) -> list[dict[str, str]]:
    rows = get_policy_substrate_adapter().list_recent_policy_events_by_countries(
        country_codes=country_codes or sorted(_COUNTRY_CODE_TO_LABEL),
        limit=max(1, int(scan_limit)),
    )
    items: list[dict[str, str]] = []
    for row in rows:
        if not source_is_event_news(row):
            continue
        item = {
            "event_id": str(row.get("event_id") or "").strip(),
            "country": str(row.get("country") or "").strip().upper(),
            "country_label": _COUNTRY_CODE_TO_LABEL.get(
                str(row.get("country") or "").strip().upper(),
                str(row.get("country") or "").strip().upper(),
            ),
            "title": str(row.get("title") or "").strip(),
            "summary": str(row.get("summary") or "").strip(),
            "source_url": str(row.get("source_url") or "").strip(),
            "source_name": str(row.get("source_name") or "").strip(),
            "published_at": str(row.get("published_at") or "").strip(),
        }
        if item["event_id"] and item["title"] and item["summary"] and item["published_at"]:
            items.append(item)
    return _deduplicate_and_filter_latest_push_items(items)


def _build_runtime_latest_push_body(
    items: list[dict[str, str]],
    *,
    generated_at_dt: datetime,
) -> str:
    if not items:
        return _build_runtime_latest_push_anomaly_body(generated_at_dt=generated_at_dt)

    recent_items, watch_items = _partition_runtime_latest_push_items(
        items,
        generated_at_dt=generated_at_dt,
    )
    if recent_items:
        return _build_runtime_latest_push_recent_body(
            recent_items=recent_items,
            watch_items=watch_items,
        )
    return _build_runtime_latest_push_quiet_body(
        items=items,
        watch_items=watch_items,
    )


def _build_runtime_latest_push_recent_body(
    *,
    recent_items: list[dict[str, str]],
    watch_items: list[dict[str, str]],
) -> str:
    lines = ["以下为当前最新政策动态："]
    lines.append(
        f"今日判断：过去{_LATEST_PUSH_RECENT_HOURS}小时内发现 {len(recent_items)} 条高信号新增事件。"
    )
    lines.append("")
    lines.append("重点变化")
    for index, item in enumerate(recent_items[:_LATEST_PUSH_MAX_RECENT_ITEMS], start=1):
        title = item["title"]
        source_url = item.get("source_url") or ""
        linked_title = f"[{title}]({source_url})" if source_url else title
        lines.append(f"{index}. {item['country_label']} | {linked_title}")
        lines.append(f"事实：{_briefen_latest_push_summary(item['summary'])}")
        if item.get("source_name"):
            lines.append(f"来源：{item['source_name']}")
        if item.get("published_at"):
            lines.append(f"时间：{item['published_at']}")
        lines.append("")
    if watch_items:
        lines.append("仍需关注")
        for index, item in enumerate(watch_items[:_LATEST_PUSH_MAX_WATCH_ITEMS], start=1):
            title = item["title"]
            source_url = item.get("source_url") or ""
            linked_title = f"[{title}]({source_url})" if source_url else title
            lines.append(f"{index}. {item['country_label']} | {linked_title}")
            lines.append(f"说明：{_briefen_latest_push_summary(item['summary'])}")
            if item.get("published_at"):
                lines.append(f"时间：{item['published_at']}")
            lines.append("")
    lines.append("数据状态")
    latest_published_at = _latest_push_latest_published_at(recent_items + watch_items)
    if latest_published_at is not None:
        lines.append(f"最近一条证据时间：{latest_published_at.isoformat()}")
    else:
        lines.append("最近一条证据时间：未知")
    lines.append("")
    lines.append("原文链接")
    for item in recent_items[:_LATEST_PUSH_MAX_RECENT_ITEMS]:
        source_url = item.get("source_url") or ""
        if not source_url:
            continue
        lines.append(f"- {item['country_label']}：[{item['title']}]({source_url})")
    return "\n".join(lines).strip()


def _build_runtime_latest_push_quiet_body(
    *,
    items: list[dict[str, str]],
    watch_items: list[dict[str, str]],
) -> str:
    lines = ["今日判断"]
    lines.append(
        f"过去{_LATEST_PUSH_RECENT_HOURS}小时未发现高信号新增政策、监管或市场事件。"
    )
    lines.append("")
    if watch_items:
        lines.append("仍需关注")
        for index, item in enumerate(watch_items[:_LATEST_PUSH_MAX_WATCH_ITEMS], start=1):
            title = item["title"]
            source_url = item.get("source_url") or ""
            linked_title = f"[{title}]({source_url})" if source_url else title
            lines.append(f"{index}. {item['country_label']} | {linked_title}")
            lines.append(f"说明：{_briefen_latest_push_summary(item['summary'])}")
            if item.get("published_at"):
                lines.append(f"时间：{item['published_at']}")
            lines.append("")
        lines.append("市场含义")
        lines.append("这些事项仍处于观察窗口内，适合继续盯后续细则、执行口径或生效节奏。")
        lines.append("")
    else:
        lines.append("仍需关注")
        lines.append("暂无需要升级跟踪的存量重点。")
        lines.append("")
    lines.append("数据状态")
    latest_published_at = _latest_push_latest_published_at(items)
    if latest_published_at is not None:
        lines.append(f"最近一条证据时间：{latest_published_at.isoformat()}")
    else:
        lines.append("最近一条证据时间：未知")
    lines.append("")
    lines.append("原文链接")
    for item in watch_items[:_LATEST_PUSH_MAX_WATCH_ITEMS]:
        source_url = item.get("source_url") or ""
        if not source_url:
            continue
        lines.append(f"- {item['country_label']}：[{item['title']}]({source_url})")
    return "\n".join(lines).strip()


def _build_runtime_latest_push_anomaly_body(*, generated_at_dt: datetime) -> str:
    lines = [
        "今日判断",
        "本次日报未检索到可用事件证据，不能据此判断为无新增。",
        "",
        "数据异常",
        "请排查抓取、入库或证据筛选链路；当前结果不代表昨日无新增。",
        "",
        "数据状态",
        f"生成时间：{generated_at_dt.isoformat()}",
    ]
    return "\n".join(lines).strip()


def _deduplicate_and_filter_latest_push_items(items: list[dict[str, str]]) -> list[dict[str, str]]:
    selected: dict[tuple[str, str], dict[str, str]] = {}
    for item in items:
        if _is_low_signal_latest_push_item(item):
            continue
        key = (item["country"], (item.get("source_url") or item["title"]).strip().lower())
        existing = selected.get(key)
        if existing is None or _latest_push_item_priority(item) > _latest_push_item_priority(existing):
            selected[key] = item
    return list(selected.values())


def _is_low_signal_latest_push_item(item: dict[str, str]) -> bool:
    title = str(item.get("title") or "").strip().lower()
    summary = str(item.get("summary") or "").strip()
    if not title or not summary:
        return True
    if title in _LOW_SIGNAL_TITLE_EXACT:
        return True
    return any(fragment in summary for fragment in _LOW_SIGNAL_SUMMARY_FRAGMENTS)


def _latest_push_item_priority(item: dict[str, str]) -> tuple[int, int, str]:
    summary = str(item.get("summary") or "").lower()
    preferred = sum(1 for fragment in _PREFERRED_SUMMARY_FRAGMENTS if fragment in summary)
    return (
        preferred,
        len(str(item.get("summary") or "")),
        str(item.get("event_id") or ""),
    )


def _partition_runtime_latest_push_items(
    items: list[dict[str, str]],
    *,
    generated_at_dt: datetime,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    recent_cutoff = generated_at_dt - timedelta(hours=_LATEST_PUSH_RECENT_HOURS)
    watch_cutoff = generated_at_dt - timedelta(days=_LATEST_PUSH_WATCH_DAYS)
    recent_items: list[dict[str, str]] = []
    watch_items: list[dict[str, str]] = []
    for item in items:
        published_at = _parse_latest_push_timestamp(item.get("published_at") or "")
        if published_at is None:
            continue
        if published_at >= recent_cutoff:
            recent_items.append(item)
        elif published_at >= watch_cutoff:
            watch_items.append(item)
    return recent_items, watch_items


def _latest_push_latest_published_at(items: list[dict[str, str]]) -> datetime | None:
    latest: datetime | None = None
    for item in items:
        published_at = _parse_latest_push_timestamp(item.get("published_at") or "")
        if published_at is None:
            continue
        if latest is None or published_at > latest:
            latest = published_at
    return latest


def _parse_latest_push_timestamp(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _latest_push_now() -> datetime:
    return datetime.now(UTC)


def _briefen_latest_push_summary(summary: str) -> str:
    text = str(summary or "").strip()
    if not text:
        return ""
    normalized = text.replace("；", ";")
    parts = [part.strip() for part in normalized.split(";") if part.strip()]
    cleaned: list[str] = []
    for part in parts:
        if part.startswith("关键词包括"):
            continue
        if part.startswith("博彩政策事件："):
            continue
        if "此事件属于" in part:
            cleaned.append(part.split("此事件属于", 1)[1].strip())
            continue
        if "主要发布/牵头机构为" in part:
            cleaned.append("主要机构为 " + part.split("主要发布/牵头机构为", 1)[1].strip())
            continue
        if "Tier-1 影响评级为" in part:
            cleaned.append("Tier-1 影响评级为 " + part.split("Tier-1 影响评级为", 1)[1].strip())
            continue
        cleaned.append(part)
    if not cleaned:
        return text
    return "；".join(cleaned).rstrip("。") + "。"


def _resolve_latest_push_targets(*, chat_id: str | None) -> list[str]:
    explicit = str(chat_id or "").strip()
    if explicit:
        return [explicit]

    settings = RuntimeSettings.from_env()
    targets: list[str] = []
    for candidate in list(settings.notification_group_default_targets) + list(
        settings.notification_default_targets
    ):
        normalized = str(candidate or "").strip()
        if normalized.startswith("oc_") and normalized not in targets:
            targets.append(normalized)
    if not targets:
        raise ValueError("No latest push target provided and no default group targets configured")
    return targets


def _normalize_country_codes(countries: list[str] | None) -> list[str]:
    normalized: list[str] = []
    for country in countries or []:
        raw = str(country or "").strip()
        if not raw:
            continue
        upper = raw.upper()
        code = upper if upper in _COUNTRY_CODE_TO_LABEL else _COUNTRY_NAME_TO_CODE.get(raw.casefold())
        if code and code not in normalized:
            normalized.append(code)
    return normalized


def dispatch_runtime_due_crawls() -> dict[str, object]:
    return dispatch_runtime_due_crawls_native()


def rebuild_runtime_knowledge(
    *,
    event_ids: list[str] | None = None,
    states: list[str] | None = None,
    limit: int = 100,
) -> dict[str, object]:
    return get_legacy_operations_adapter().rebuild_knowledge(
        event_ids=event_ids,
        states=states,
        limit=limit,
    )


def replay_runtime_notifications(
    *,
    event_ids: list[str] | None = None,
    states: list[str] | None = None,
    limit: int = 50,
    preview_limit: int = 5,
) -> dict[str, object]:
    return get_legacy_operations_adapter().replay_notifications(
        event_ids=event_ids,
        states=states,
        limit=limit,
        preview_limit=preview_limit,
    )
