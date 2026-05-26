from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.core.published_at import resolve_publication_datetime
from policy_insight.domain.enums import (
    EntityType,
    EventState,
    ImpactRating,
    NotificationChannel,
    NotificationType,
    ReceiptStatus,
    SendStatus,
)
from policy_insight.domain.events import (
    NOTIFICATION_RECEIPT_CONFIRMED,
    NOTIFICATION_RECEIPT_REMINDER_SENT,
    NOTIFICATION_REQUESTED,
    NOTIFICATION_SENT,
    POLICY_EVENT_NEEDS_REANALYSIS,
)
from policy_insight.integrations.lark import LarkClient
from policy_insight.integrations.lark_delivery import (
    deliver_lark_card_to_targets,
    notification_delivery_targets,
)
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.ops import Notification, NotificationReceipt
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.event_date_policy import event_display_date, event_display_datetime
from policy_insight.services.manual_audit_service import record_manual_operation
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.state_transition_service import record_state_transition

logger = get_logger(__name__)
LARK_CARD_RECEIPT_ACTION = "policy_insight_notification_receipt"
LARK_CARD_ACTION_EVENT_TYPE = "card.action.trigger"
LARK_CARD_CALLBACK_OPERATOR = "lark_card_callback"

NOTIFIABLE_EVENT_STATES = {
    EventState.VALIDATED.value,
    EventState.NOTIFIED.value,
}
IMPACT_RANK = {
    ImpactRating.CRITICAL: 4,
    ImpactRating.HIGH: 3,
    ImpactRating.MEDIUM: 2,
    ImpactRating.LOW: 1,
}


NOTIFICATION_TYPE_LABELS = {
    NotificationType.NEW: "新事件",
    NotificationType.UPDATE: "事件更新",
    NotificationType.ESCALATION: "升级通知",
}


IMPACT_TEMPLATE_MAP = {
    "critical": "red",
    "high": "orange",
    "medium": "yellow",
    "low": "blue",
    "unknown": "grey",
}


IMPACT_EMOJI_MAP = {
    "critical": "🔴",
    "high": "🟠",
    "medium": "🟡",
    "low": "🔵",
    "unknown": "⚪️",
}


@dataclass(slots=True)
class NotificationReceiptSummary:
    total_targets: int
    received_count: int
    pending_count: int
    fully_received: bool
    confirmed_at: datetime | None = None
    latest_received_at: datetime | None = None
    latest_received_by: str | None = None


@dataclass(slots=True)
class NotificationPlan:
    notification_type: NotificationType
    channel: NotificationChannel
    target_user_ids: list[str]
    group_target_ids: list[str]
    receipt_required_target_ids: list[str]
    escalation_level: int


@dataclass(slots=True)
class DeliveryResult:
    send_status: SendStatus
    message_id: str | None
    delivery_mode: str
    delivered_targets: list[dict[str, str | None]] | None = None
    error_message: str | None = None


@dataclass(slots=True)
class NotifyEventResult:
    event_id: str
    notification_id: str | None
    state: str
    notification_type: str | None
    channel: str | None
    send_status: str | None
    target_count: int
    delivery_mode: str
    status: str


@dataclass(slots=True)
class NotificationReceiptReminderResult:
    scanned_count: int
    reminded_count: int
    skipped_count: int
    failed_count: int
    as_of: datetime

    def to_dict(self) -> dict[str, object]:
        return {
            "scanned_count": self.scanned_count,
            "reminded_count": self.reminded_count,
            "skipped_count": self.skipped_count,
            "failed_count": self.failed_count,
            "as_of": self.as_of.isoformat(),
        }


def _coerce_impact_rating(value: ImpactRating | str | None) -> ImpactRating | None:
    if value is None:
        return None
    if isinstance(value, ImpactRating):
        return value
    try:
        return ImpactRating(value)
    except ValueError:
        return None


def _coerce_notification_type(value: NotificationType | str | None) -> NotificationType | None:
    if value is None:
        return None
    if isinstance(value, NotificationType):
        return value
    try:
        return NotificationType(value)
    except ValueError:
        return None


def _coerce_notification_channel(
    value: NotificationChannel | str | None,
) -> NotificationChannel | None:
    if value is None:
        return None
    if isinstance(value, NotificationChannel):
        return value
    try:
        return NotificationChannel(value)
    except ValueError:
        return None


def _coerce_send_status(value: SendStatus | str | None) -> SendStatus | None:
    if value is None:
        return None
    if isinstance(value, SendStatus):
        return value
    try:
        return SendStatus(value)
    except ValueError:
        return None


def _knowledge_conflict_count(event: PolicyEvent) -> int:
    if not isinstance(event.knowledge_conflict_detail, dict):
        return 0
    conflicts = event.knowledge_conflict_detail.get("conflicts")
    if not isinstance(conflicts, list):
        return 0
    return len([item for item in conflicts if isinstance(item, dict)])


def _knowledge_conflict_requires_escalation(event: PolicyEvent) -> bool:
    conflicts = _all_conflicts(event)
    if not conflicts:
        return False
    if _coerce_impact_rating(event.impact_rating) != ImpactRating.CRITICAL:
        return False
    return any(
        str(conflict.get("topic") or "").strip().lower().endswith(
            (".tax_rate", ".effective_date", ".policy_status")
        )
        for conflict in conflicts
    )


def get_latest_notification_for_event(
    session: Session,
    event_id: UUID,
) -> Notification | None:
    stmt = (
        sa.select(Notification)
        .where(Notification.event_id == event_id)
        .order_by(Notification.event_revision_no.desc(), Notification.created_at.desc())
        .limit(1)
    )
    return session.scalar(stmt)


def get_notification_by_idempotency_key(
    session: Session,
    idempotency_key: str,
) -> Notification | None:
    stmt = sa.select(Notification).where(Notification.idempotency_key == idempotency_key)
    return session.scalar(stmt)


def _resolve_targets(event: PolicyEvent, plan_type: NotificationType) -> list[str]:
    settings = get_settings()
    default_targets = list(settings.notification_default_targets or [])
    high_targets = list(settings.notification_high_targets or default_targets)
    critical_targets = list(settings.notification_critical_targets or high_targets)

    rating = _coerce_impact_rating(event.impact_rating)
    if plan_type == NotificationType.ESCALATION or rating == ImpactRating.CRITICAL:
        targets = critical_targets
    elif rating == ImpactRating.HIGH:
        targets = high_targets
    else:
        targets = default_targets

    return targets or ["compliance-team"]


def _resolve_group_targets(event: PolicyEvent, plan_type: NotificationType) -> list[str]:
    settings = get_settings()
    fallback_default_targets = [
        target_id
        for target_id in list(getattr(settings, "notification_default_targets", []) or [])
        if _notification_target_receive_id_type(target_id) == "chat_id"
    ]
    fallback_high_targets = [
        target_id
        for target_id in list(getattr(settings, "notification_high_targets", []) or [])
        if _notification_target_receive_id_type(target_id) == "chat_id"
    ]
    fallback_critical_targets = [
        target_id
        for target_id in list(getattr(settings, "notification_critical_targets", []) or [])
        if _notification_target_receive_id_type(target_id) == "chat_id"
    ]
    default_targets = list(
        getattr(settings, "notification_group_default_targets", []) or fallback_default_targets
    )
    high_targets = list(settings.notification_group_high_targets or default_targets)
    critical_targets = list(settings.notification_group_critical_targets or high_targets)
    if not high_targets:
        high_targets = fallback_high_targets or default_targets
    if not critical_targets:
        critical_targets = fallback_critical_targets or high_targets

    rating = _coerce_impact_rating(event.impact_rating)
    if plan_type == NotificationType.ESCALATION or rating == ImpactRating.CRITICAL:
        return critical_targets
    if rating == ImpactRating.HIGH:
        return high_targets
    return default_targets


def _receipt_required_for_event(event: PolicyEvent) -> bool:
    raw_values = list(getattr(get_settings(), "notification_receipt_required_ratings", []) or [])
    normalized = {str(item or "").strip().lower() for item in raw_values if str(item or "").strip()}
    if not normalized:
        return False
    rating = _coerce_impact_rating(event.impact_rating)
    return rating is not None and rating.value.lower() in normalized


def _receipt_target_ids(event: PolicyEvent, plan_type: NotificationType) -> list[str]:
    if not _receipt_required_for_event(event):
        return []
    return [
        target_id
        for target_id in _resolve_targets(event, plan_type)
        if _notification_target_receive_id_type(target_id) == "user_id"
    ]


def _notification_lark_receive_id_type(target_ids: list[str]) -> str:
    configured = str(
        getattr(get_settings(), "notification_lark_receive_id_type", "user_id") or "user_id"
    )
    if configured != "user_id":
        return configured
    resolved_targets = notification_delivery_targets(target_ids)
    if resolved_targets:
        return resolved_targets[0].receive_id_type
    return configured


def _notification_target_receive_id_type(target_id: str) -> str:
    resolved_targets = notification_delivery_targets([target_id])
    if resolved_targets:
        return resolved_targets[0].receive_id_type
    return str(getattr(get_settings(), "notification_lark_receive_id_type", "user_id") or "user_id")


def _notification_plan_targets(
    *,
    group_target_ids: list[str],
    receipt_required_target_ids: list[str],
) -> list[str]:
    seen: set[str] = set()
    results: list[str] = []
    for raw_target in [*group_target_ids, *receipt_required_target_ids]:
        target = str(raw_target or "").strip()
        if not target or target in seen:
            continue
        seen.add(target)
        results.append(target)
    return results


def _determine_notification_type(
    event: PolicyEvent,
    latest_notification: Notification | None,
) -> NotificationType:
    if _knowledge_conflict_requires_escalation(event):
        return NotificationType.ESCALATION
    if latest_notification is None:
        return NotificationType.NEW

    rating = _coerce_impact_rating(event.impact_rating)
    if rating == ImpactRating.CRITICAL:
        return NotificationType.ESCALATION
    return NotificationType.UPDATE


def _reuse_existing_notification_plan(
    event: PolicyEvent,
    latest_notification: Notification | None,
) -> NotificationPlan | None:
    if latest_notification is None:
        return None
    if int(latest_notification.event_revision_no or 0) != int(event.revision_no or 1):
        return None

    send_status = _coerce_send_status(latest_notification.send_status)
    if send_status == SendStatus.SENT:
        notification_type = (
            _coerce_notification_type(latest_notification.notification_type) or NotificationType.NEW
        )
        return NotificationPlan(
            notification_type=notification_type,
            channel=(
                _coerce_notification_channel(latest_notification.channel)
                or NotificationChannel.LARK_MESSAGE
            ),
            target_user_ids=list(latest_notification.target_user_ids or []),
            group_target_ids=[
                target_id
                for target_id in list(latest_notification.target_user_ids or [])
                if _notification_target_receive_id_type(str(target_id)) == "chat_id"
            ],
            receipt_required_target_ids=[
                target_id
                for target_id in list(latest_notification.target_user_ids or [])
                if _notification_target_receive_id_type(str(target_id)) == "user_id"
            ],
            escalation_level=int(latest_notification.escalation_level or 0),
        )

    return None


def _all_conflicts(event: PolicyEvent) -> list[dict[str, object]]:
    if not isinstance(event.knowledge_conflict_detail, dict):
        return []
    conflicts = event.knowledge_conflict_detail.get("conflicts")
    if not isinstance(conflicts, list):
        return []
    return [item for item in conflicts if isinstance(item, dict)]


def _primary_conflict(event: PolicyEvent) -> dict[str, object] | None:
    conflicts = _all_conflicts(event)
    if not conflicts:
        return None
    return conflicts[0]


def _parse_iso_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _parse_iso_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _historical_notification_reference_datetime(
    event: PolicyEvent,
    *,
    source_published_at: datetime | None = None,
) -> datetime | None:
    reference_at = _notification_reference_datetime(
        event,
        source_published_at=source_published_at,
    )
    if reference_at is None:
        return None
    return reference_at if reference_at.tzinfo is not None else reference_at.replace(tzinfo=UTC)


def _is_cross_year_historical_event(
    event: PolicyEvent,
    *,
    source_published_at: datetime | None = None,
) -> tuple[bool, datetime | None]:
    reference_at = _historical_notification_reference_datetime(
        event,
        source_published_at=source_published_at,
    )
    if reference_at is None:
        return False, None
    now = datetime.now(UTC)
    return reference_at.year < now.year, reference_at


def _lookup_event_reference(
    session: Session | None,
    event_id: str,
) -> tuple[str, str, datetime | None]:
    normalized_id = str(event_id or "").strip()
    if session is None or not normalized_id:
        return "", "", None
    try:
        parsed_id = UUID(normalized_id)
    except ValueError:
        return "", normalized_id, None

    existing_event = session.get(PolicyEvent, parsed_id)
    if existing_event is None:
        return "", normalized_id, None
    title, _link, published_at = _primary_source_reference(session, existing_event)
    return title, str(existing_event.id), _notification_reference_datetime(
        existing_event,
        source_published_at=published_at,
    )


def _conflict_reference_lines(event: PolicyEvent) -> list[str]:
    return _conflict_reference_lines_with_context(None, event)


def _conflict_reference_lines_with_context(
    session: Session | None,
    event: PolicyEvent,
) -> list[str]:
    conflicts = _all_conflicts(event)
    if not conflicts:
        return []

    if isinstance(event.knowledge_conflict_detail, dict):
        conflict_detail = dict(event.knowledge_conflict_detail)
    else:
        conflict_detail = {}
    first_conflict_at = _parse_iso_datetime(conflict_detail.get("first_conflict_at"))
    checked_at = _parse_iso_datetime(conflict_detail.get("checked_at"))

    lines: list[str] = []
    topic_label_map = {
        "policy_status": "政策状态",
        "effective_date": "生效日期",
        "tax_rate": "税率",
    }
    for index, conflict in enumerate(conflicts, start=1):
        topic = str(conflict.get("topic") or "").strip()
        existing_value = str(conflict.get("existing_value") or "").strip()
        candidate_value = str(conflict.get("candidate_value") or "").strip()
        existing_source_event_id = str(conflict.get("existing_source_event_id") or "").strip()
        existing_effective_date = _parse_iso_date(conflict.get("existing_effective_date"))
        candidate_effective_date = _parse_iso_date(conflict.get("candidate_effective_date"))
        conflicting_title, conflicting_event_id, conflicting_reference_at = _lookup_event_reference(
            session,
            existing_source_event_id,
        )
        if index > 1:
            lines.append("- ----")
        lines.append(f"- 冲突序号：{index}")
        topic_suffix = topic.split(".")[-1] if topic else ""
        topic_label = topic_label_map.get(topic_suffix)
        if conflicting_title:
            lines.append(f"- 冲突对象：{conflicting_title}")
        if conflicting_reference_at is not None:
            lines.append(f"- 冲突事件日期：{conflicting_reference_at.date().isoformat()}")
        if topic:
            lines.append(f"- 冲突字段：`{topic}`")
        if topic_label:
            lines.append(f"- 字段含义：{topic_label}")
        if existing_value or candidate_value:
            lines.append(
                f"- 旧值：{existing_value or 'N/A'}；新值：{candidate_value or 'N/A'}"
            )
        if existing_effective_date or candidate_effective_date:
            existing_effective_date_label = (
                existing_effective_date.isoformat() if existing_effective_date else "N/A"
            )
            candidate_effective_date_label = (
                candidate_effective_date.isoformat() if candidate_effective_date else "N/A"
            )
            lines.append(
                f"- 旧日期：{existing_effective_date_label}；"
                f"新日期：{candidate_effective_date_label}"
            )
        if conflicting_event_id:
            lines.append(f"- 冲突事件ID：`{conflicting_event_id}`")
        elif existing_source_event_id:
            lines.append(f"- 冲突事件ID：`{existing_source_event_id}`")
    if first_conflict_at is not None:
        lines.append(
            "- 首次发现冲突："
            f"{first_conflict_at.astimezone(UTC).strftime('%Y-%m-%d %H:%M UTC')}"
        )
        now = datetime.now(UTC)
        recent_conflict = first_conflict_at >= now - timedelta(days=7)
        lines.append(f"- 是否最近 7 天新冲突：{'是' if recent_conflict else '否'}")
    elif checked_at is not None:
        lines.append(f"- 最近检测时间：{checked_at.astimezone(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
    return lines


def _normalize_source_title(value: object) -> str:
    title = str(value or "").strip()
    if not title:
        return ""
    title = re.sub(r"^(?:[A-Z]{2,10}\s*[/|:-]\s*)+", "", title).strip()
    title = re.sub(r"\s+\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}.*$", "", title).strip()
    return title.strip(" -–—:：.;,")


def _primary_source_reference(
    session: Session | None,
    event: PolicyEvent,
) -> tuple[str, str, datetime | None]:
    key_values = event.key_values if isinstance(event.key_values, dict) else {}
    primary_sources = key_values.get("primary_sources")
    fallback_title = ""
    fallback_link = ""
    fallback_published_at: datetime | None = None
    if isinstance(primary_sources, list):
        for item in primary_sources:
            if not isinstance(item, dict):
                continue
            title = _normalize_source_title(item.get("title"))
            link = str(item.get("url") or item.get("link") or "").strip()
            published_at = resolve_publication_datetime(
                None,
                canonical_url=link,
                url=link,
            )
            raw_published_at = str(item.get("published_at") or "").strip()
            if raw_published_at:
                try:
                    published_at = datetime.fromisoformat(raw_published_at.replace("Z", "+00:00"))
                except ValueError:
                    pass
            if title and not fallback_title:
                fallback_title = title
            if link and not fallback_link:
                fallback_link = link
            if published_at is not None and fallback_published_at is None:
                fallback_published_at = published_at
    if session is None or not hasattr(session, "execute"):
        return fallback_title, fallback_link, fallback_published_at

    row = session.execute(
        sa.select(
            CleanedArticle.title,
            RawContent.canonical_url,
            RawContent.url,
            CleanedArticle.published_at,
        )
        .join(EventSource, EventSource.article_id == CleanedArticle.id)
        .join(RawContent, RawContent.id == CleanedArticle.raw_content_id)
        .where(EventSource.event_id == event.id)
        .order_by(EventSource.added_at.asc())
        .limit(1)
    ).first()
    if row is None:
        return fallback_title, fallback_link, fallback_published_at

    title, canonical_url, url, published_at = row
    resolved_title = _normalize_source_title(title) or fallback_title
    resolved_link = str(canonical_url or url or fallback_link or "").strip()
    resolved_published_at = resolve_publication_datetime(
        published_at,
        canonical_url=canonical_url,
        url=url,
    )
    return resolved_title, resolved_link, resolved_published_at or fallback_published_at


def _notification_reference_datetime(
    event: PolicyEvent,
    *,
    source_published_at: datetime | None = None,
) -> datetime | None:
    return event_display_datetime(
        event,
        source_published_at=source_published_at,
    )


def _stale_first_ingest_suppress_days() -> int:
    settings = get_settings()
    return max(
        1,
        int(getattr(settings, "notification_stale_first_ingest_suppress_days", 30) or 30),
    )


def _should_suppress_stale_first_notification(
    event: PolicyEvent,
    latest_notification: Notification | None,
    plan: NotificationPlan,
    *,
    source_published_at: datetime | None = None,
) -> tuple[bool, datetime | None]:
    if latest_notification is not None:
        return False, None
    if plan.notification_type != NotificationType.NEW:
        return False, None

    reference_at = _notification_reference_datetime(
        event,
        source_published_at=source_published_at,
    )
    if reference_at is None:
        return False, None
    if reference_at.tzinfo is None:
        reference_at = reference_at.replace(tzinfo=UTC)

    cutoff = datetime.now(UTC) - timedelta(days=_stale_first_ingest_suppress_days())
    return reference_at <= cutoff, reference_at


def _should_suppress_historical_notification(
    event: PolicyEvent,
    latest_notification: Notification | None,
    plan: NotificationPlan,
    *,
    source_published_at: datetime | None = None,
) -> tuple[bool, datetime | None, str | None]:
    is_cross_year_historical, reference_at = _is_cross_year_historical_event(
        event,
        source_published_at=source_published_at,
    )
    if is_cross_year_historical:
        return True, reference_at, "historical_cross_year_notification_suppressed"

    suppress_stale_first_ingest, reference_at = _should_suppress_stale_first_notification(
        event,
        latest_notification,
        plan,
        source_published_at=source_published_at,
    )
    if suppress_stale_first_ingest:
        return True, reference_at, "historical_first_ingest_notification_suppressed"
    return False, reference_at, None


def _notification_display_label(
    event: PolicyEvent,
    plan: NotificationPlan,
    *,
    source_published_at: datetime | None = None,
) -> str:
    default_label = NOTIFICATION_TYPE_LABELS.get(
        plan.notification_type,
        plan.notification_type.value,
    )
    if plan.notification_type != NotificationType.NEW:
        return default_label
    reference_at = _notification_reference_datetime(
        event,
        source_published_at=source_published_at,
    )
    if reference_at is None:
        return default_label
    if reference_at.tzinfo is None:
        reference_at = reference_at.replace(tzinfo=UTC)
    settings = get_settings()
    max_age_days = max(
        1,
        int(getattr(settings, "notification_new_event_max_age_days", 90) or 90),
    )
    if reference_at <= datetime.now(UTC) - timedelta(days=max_age_days):
        return "历史事件"
    return default_label


def _format_notification_date(
    event: PolicyEvent,
    *,
    source_published_at: datetime | None = None,
) -> str:
    display_date = event_display_date(
        event,
        source_published_at=source_published_at,
    )
    if display_date is None:
        return "N/A"
    return display_date.isoformat()


def _notification_title_markdown(source_title: str, source_link: str) -> str:
    normalized_title = str(source_title or "").strip()
    normalized_link = str(source_link or "").strip()
    if normalized_title and normalized_link:
        return f"**标题**\n[{normalized_title}]({normalized_link})"
    if normalized_title:
        return f"**标题**\n{normalized_title}"
    if normalized_link:
        return f"**标题**\n[查看原文]({normalized_link})"
    return "**标题**\n暂无来源"


def _notification_subtitle(event: PolicyEvent) -> str:
    countries = ", ".join(
        country.value if hasattr(country, "value") else str(country)
        for country in event.countries or []
    ).strip()
    policy_type_raw = event.policy_type
    if hasattr(policy_type_raw, "value"):
        policy_type_raw = policy_type_raw.value
    policy_type_value = str(policy_type_raw or "").strip()
    if policy_type_value.lower() in {"", "n/a", "other", "unknown"}:
        return countries or "N/A"
    if countries:
        return f"{countries} · {policy_type_value}"
    return policy_type_value or "N/A"


def _notification_risk_markdown(event: PolicyEvent) -> str:
    lines: list[str] = []
    if bool(getattr(event, "knowledge_conflict", False)):
        lines.append("- 存在知识冲突，建议人工复核原文。")
    if bool(getattr(event, "degraded_processing", False)):
        lines.append("- 当前结果包含降级处理，建议补充官方原文。")
    if not lines:
        return ""
    return "**风险提示**\n" + "\n".join(lines)


def _notification_conflict_markdown(
    session: Session | None,
    event: PolicyEvent,
) -> str:
    lines = _conflict_reference_lines_with_context(session, event)
    if not lines:
        return ""
    return (
        "**冲突信息**\n"
        "- 含义：本次事件提取出的知识口径，与知识库中已有口径不一致。\n"
        + "\n".join(lines)
    )


def _build_notification_plan(
    event: PolicyEvent,
    latest_notification: Notification | None,
) -> NotificationPlan:
    notification_type = _determine_notification_type(event, latest_notification)
    escalation_level = 0
    if notification_type == NotificationType.ESCALATION:
        escalation_level = int(getattr(latest_notification, "escalation_level", 0) or 0) + 1
    group_target_ids = _resolve_group_targets(event, notification_type)
    receipt_required_target_ids = _receipt_target_ids(event, notification_type)

    return NotificationPlan(
        notification_type=notification_type,
        channel=NotificationChannel.LARK_MESSAGE,
        group_target_ids=group_target_ids,
        receipt_required_target_ids=receipt_required_target_ids,
        target_user_ids=_notification_plan_targets(
            group_target_ids=group_target_ids,
            receipt_required_target_ids=receipt_required_target_ids,
        ),
        escalation_level=escalation_level,
    )


def _mark_event_for_historical_first_ingest_review(
    session: Session,
    *,
    event: PolicyEvent,
    current_state: str,
    plan: NotificationPlan,
    reference_at: datetime | None,
    reason: str,
) -> None:
    previous_validation = (
        dict(event.validation_result) if isinstance(event.validation_result, dict) else {}
    )
    review_reasons = previous_validation.get("review_reasons")
    normalized_review_reasons = [
        str(item).strip()
        for item in review_reasons
        if str(item).strip()
    ] if isinstance(review_reasons, list) else []
    if reason not in normalized_review_reasons:
        normalized_review_reasons.append(reason)

    event.validation_result = {
        **previous_validation,
        "review_reasons": normalized_review_reasons,
        "notification_suppressed": True,
        "notification_suppressed_reason": reason,
        "notification_suppressed_at": datetime.now(UTC).isoformat(),
        "notification_suppressed_policy": {
            "mode": (
                "historical_cross_year"
                if reason == "historical_cross_year_notification_suppressed"
                else "historical_first_ingest"
            ),
            "suppress_days": _stale_first_ingest_suppress_days(),
            "reference_datetime": reference_at.isoformat() if reference_at is not None else None,
            "notification_type": plan.notification_type.value,
        },
    }
    event.current_state = EventState.NEEDS_REANALYSIS
    session.add(event)
    session.flush()

    if current_state != EventState.NEEDS_REANALYSIS.value:
        record_state_transition(
            session,
            entity_type=EntityType.EVENT,
            entity_id=event.id,
            from_state=current_state,
            to_state=EventState.NEEDS_REANALYSIS.value,
            triggered_by="notification_worker",
            reason="Historical notification suppressed",
            metadata={
                "suppressed_reason": reason,
                "notification_type": plan.notification_type.value,
                "reference_datetime": (
                    reference_at.isoformat() if reference_at is not None else None
                ),
                "suppress_days": _stale_first_ingest_suppress_days(),
            },
        )

    enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event.id,
        event_name=POLICY_EVENT_NEEDS_REANALYSIS,
        payload={
            "event_id": str(event.id),
            "reason": reason,
            "notification_type": plan.notification_type.value,
            "reference_datetime": reference_at.isoformat() if reference_at is not None else None,
        },
        idempotency_key=(
            f"policy_event:{event.id}:{POLICY_EVENT_NEEDS_REANALYSIS}:"
            f"{reason}:{event.revision_no}"
        ),
    )
    enqueue_bitable_sync_request(
        session,
        event_id=event.id,
        trigger_event_name=POLICY_EVENT_NEEDS_REANALYSIS,
        trigger_idempotency_suffix=f"{reason}:{event.revision_no}",
        payload={
            "reason": reason,
        },
    )


def _build_idempotency_key(
    event: PolicyEvent,
    notification_type: NotificationType,
    channel: NotificationChannel,
) -> str:
    revision_no = int(event.revision_no or 1)
    return f"notification:{event.id}:{revision_no}:{notification_type.value}:{channel.value}"


def _build_notification_card(
    event: PolicyEvent,
    plan: NotificationPlan,
    *,
    session: Session | None = None,
    notification: Notification | None = None,
    include_receipt_action: bool = False,
) -> dict[str, object]:
    impact_rating = _coerce_impact_rating(event.impact_rating)
    rating = impact_rating.value if impact_rating is not None else "unknown"
    rating_label = rating.upper()
    rating_template = IMPACT_TEMPLATE_MAP.get(rating, "grey")
    rating_emoji = IMPACT_EMOJI_MAP.get(rating, "⚪️")
    source_title, source_link, source_published_at = _primary_source_reference(session, event)
    notification_label = _notification_display_label(
        event,
        plan,
        source_published_at=source_published_at,
    )
    title = f"{rating_emoji} {notification_label}"
    subtitle = _notification_subtitle(event)
    summary = event.summary_zh or event.summary_en or "暂无摘要"
    title_block = _notification_title_markdown(source_title, source_link)
    overview = "\n".join(
        [
            "**事件摘要**",
            summary,
        ]
    )
    key_facts = "\n".join(
        [
            "**关键信息**",
            f"- 影响等级：{rating_label}",
            f"- 日期：{_format_notification_date(event, source_published_at=source_published_at)}",
            f"- 发布机构：{event.issuing_body or 'N/A'}",
        ]
    )
    risk_block = _notification_risk_markdown(event)
    conflict_block = _notification_conflict_markdown(session, event)

    elements: list[dict[str, object]] = [
        {
            "tag": "markdown",
            "text_align": "left",
            "text_size": "heading",
            "content": (
                f"<text_tag color='{rating_template}'>{rating_label}</text_tag> {subtitle}"
            ),
        },
        {
            "tag": "markdown",
            "text_align": "left",
            "content": title_block,
        },
        {
            "tag": "hr",
        },
        {
            "tag": "markdown",
            "text_align": "left",
            "content": overview,
        },
        {
            "tag": "hr",
        },
        {
            "tag": "markdown",
            "text_align": "left",
            "content": key_facts,
        },
    ]
    if risk_block:
        elements.extend(
            [
                {
                    "tag": "hr",
                },
                {
                    "tag": "markdown",
                    "text_align": "left",
                    "text_size": "notation",
                    "content": risk_block,
                },
            ]
        )
    if conflict_block:
        elements.extend(
            [
                {
                    "tag": "hr",
                },
                {
                    "tag": "markdown",
                    "text_align": "left",
                    "text_size": "notation",
                    "content": conflict_block,
                },
            ]
        )
    if notification is not None and include_receipt_action:
        elements.extend(
            [
                {"tag": "hr"},
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "确认收到"},
                            "type": "primary",
                            "value": {
                                "action": LARK_CARD_RECEIPT_ACTION,
                                "notification_id": str(notification.id),
                                "event_id": str(event.id),
                            },
                        }
                    ],
                },
            ]
        )

    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": title,
            },
            "template": rating_template,
        },
        "elements": elements,
    }


def _deliver_notification(
    session: Session,
    notification: Notification,
    event: PolicyEvent,
    plan: NotificationPlan,
) -> DeliveryResult:
    settings = get_settings()
    has_lark_config = bool(settings.lark_app_id and settings.lark_app_secret)

    if not has_lark_config:
        return DeliveryResult(
            send_status=SendStatus.SENT,
            message_id=f"mock-{notification.id}",
            delivery_mode="mock",
            delivered_targets=[
                {
                    "target_id": target_id,
                    "receive_id_type": _notification_target_receive_id_type(str(target_id)),
                    "message_id": f"mock-{notification.id}-{index + 1}",
                }
                for index, target_id in enumerate(plan.target_user_ids)
            ],
        )

    receipt_targets = notification_delivery_targets(plan.receipt_required_target_ids or [])
    group_targets = notification_delivery_targets(plan.group_target_ids or [])
    delivered_targets: list[dict[str, str | None]] = []
    send_errors: list[str] = []

    def _deliver_targets(
        *,
        targets,
        include_receipt_action: bool,
    ) -> None:
        for target in targets or []:
            try:
                delivered_targets.extend(
                    deliver_lark_card_to_targets(
                        card=_build_notification_card(
                            event,
                            plan,
                            session=session,
                            notification=notification,
                            include_receipt_action=include_receipt_action,
                        ),
                        targets=[target],
                        client=client,
                    )
                )
            except Exception as exc:  # pragma: no cover
                send_errors.append(str(exc))
                logger.warning(
                    "notification.lark_target_send_failed",
                    event_id=str(event.id),
                    notification_id=str(notification.id),
                    include_receipt_action=include_receipt_action,
                    target_id=str(getattr(target, "target_id", "")),
                    error=str(exc),
                )

    try:
        client = LarkClient()
        _deliver_targets(targets=group_targets, include_receipt_action=False)
        _deliver_targets(targets=receipt_targets, include_receipt_action=True)
        if not group_targets and not receipt_targets:
            _deliver_targets(
                targets=notification_delivery_targets(["compliance-team"]),
                include_receipt_action=False,
            )
    except NotImplementedError:
        logger.info(
            "notification.lark_unavailable_fallback",
            event_id=str(event.id),
            notification_id=str(notification.id),
        )
        return DeliveryResult(
            send_status=SendStatus.SENT,
            message_id=f"mock-{notification.id}",
            delivery_mode="mock",
            delivered_targets=[
                {
                    "target_id": target_id,
                    "receive_id_type": _notification_target_receive_id_type(str(target_id)),
                    "message_id": f"mock-{notification.id}-{index + 1}",
                }
                for index, target_id in enumerate(plan.receipt_required_target_ids)
            ],
        )
    except Exception as exc:  # pragma: no cover
        logger.warning(
            "notification.lark_send_failed",
            event_id=str(event.id),
            notification_id=str(notification.id),
            error=str(exc),
        )
        return DeliveryResult(
            send_status=SendStatus.FAILED,
            message_id=None,
            delivery_mode="lark",
            delivered_targets=[],
            error_message=str(exc),
        )

    if delivered_targets:
        delivery_mode = "lark_partial" if send_errors else "lark"
        message_id = delivered_targets[0]["message_id"] if delivered_targets else None
        return DeliveryResult(
            send_status=SendStatus.SENT,
            message_id=message_id or f"lark-{notification.id}",
            delivery_mode=delivery_mode,
            delivered_targets=delivered_targets,
            error_message="; ".join(send_errors) if send_errors else None,
        )

    return DeliveryResult(
        send_status=SendStatus.FAILED,
        message_id=None,
        delivery_mode="lark",
        delivered_targets=[],
        error_message="; ".join(send_errors) if send_errors else "No notification target delivered",
    )


def _upsert_notification_receipts(
    session: Session,
    *,
    notification: Notification,
    event: PolicyEvent,
    plan: NotificationPlan,
    delivery_result: DeliveryResult,
) -> None:
    delivered_map = {
        str(item.get("target_id") or ""): dict(item)
        for item in list(delivery_result.delivered_targets or [])
        if isinstance(item, dict) and str(item.get("target_id") or "").strip()
    }
    now = datetime.now(UTC)
    existing_rows = list(
        session.scalars(
            sa.select(NotificationReceipt).where(
                NotificationReceipt.notification_id == notification.id
            )
        ).all()
    )
    existing_by_target = {str(row.target_id): row for row in existing_rows}
    for target_id in plan.receipt_required_target_ids:
        normalized_target = str(target_id).strip()
        if not normalized_target:
            continue
        receipt = existing_by_target.get(normalized_target)
        if receipt is None:
            receipt = NotificationReceipt(
                id=uuid4(),
                notification_id=notification.id,
                event_id=event.id,
                target_id=normalized_target,
                target_type=_notification_target_receive_id_type(normalized_target),
                status=ReceiptStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
        delivered_entry = delivered_map.get(normalized_target, {})
        receipt.target_type = str(
            delivered_entry.get("receive_id_type")
            or receipt.target_type
            or _notification_target_receive_id_type(normalized_target)
        )
        receipt.message_id = str(delivered_entry.get("message_id") or "").strip() or None
        receipt.delivered_at = notification.sent_at or now
        receipt.response_payload = {
            "notification_id": str(notification.id),
            "event_id": str(event.id),
            "target_id": normalized_target,
            "message_id": receipt.message_id,
            "receive_id_type": receipt.target_type,
            "delivery_mode": delivery_result.delivery_mode,
        }
        session.add(receipt)


def summarize_notification_receipts(
    session: Session,
    notification_id: UUID,
) -> NotificationReceiptSummary:
    rows = list(
        session.scalars(
            sa.select(NotificationReceipt)
            .where(NotificationReceipt.notification_id == notification_id)
            .order_by(NotificationReceipt.created_at.asc(), NotificationReceipt.updated_at.asc())
        ).all()
    )
    total_targets = len(rows)
    received_rows = [
        row
        for row in rows
        if (
            row.status == ReceiptStatus.RECEIVED
            or getattr(row.status, "value", row.status) == ReceiptStatus.RECEIVED.value
        )
    ]
    pending_count = max(0, total_targets - len(received_rows))
    latest_row = max(
        received_rows,
        key=lambda row: row.received_at or row.updated_at or row.created_at,
        default=None,
    )
    return NotificationReceiptSummary(
        total_targets=total_targets,
        received_count=len(received_rows),
        pending_count=pending_count,
        fully_received=bool(total_targets) and pending_count == 0,
        confirmed_at=latest_row.received_at
        if pending_count == 0 and latest_row is not None
        else None,
        latest_received_at=latest_row.received_at if latest_row is not None else None,
        latest_received_by=latest_row.received_by if latest_row is not None else None,
    )


def _extract_lark_event_type(payload: dict[str, object]) -> str:
    header = payload.get("header")
    if isinstance(header, dict) and header.get("event_type") is not None:
        return str(header.get("event_type"))
    event = payload.get("event")
    if isinstance(event, dict) and event.get("type") is not None:
        return str(event.get("type"))
    return str(payload.get("type") or "")


def _card_action_payload(payload: dict[str, object]) -> dict[str, object]:
    event = payload.get("event")
    if isinstance(event, dict):
        action = event.get("action")
        if isinstance(action, dict) and isinstance(action.get("value"), dict):
            return dict(action["value"])
    action = payload.get("action")
    if isinstance(action, dict) and isinstance(action.get("value"), dict):
        return dict(action["value"])
    return {}


def is_lark_notification_receipt_action(payload: dict[str, object]) -> bool:
    event_type = _extract_lark_event_type(payload)
    if event_type and event_type not in {LARK_CARD_ACTION_EVENT_TYPE, "card_callback"}:
        return False
    return _card_action_payload(payload).get("action") == LARK_CARD_RECEIPT_ACTION


def _card_action_operator(payload: dict[str, object]) -> str:
    event = payload.get("event")
    operator = event.get("operator") if isinstance(event, dict) else None
    if isinstance(operator, dict):
        for key in ("user_id", "open_id", "union_id"):
            value = operator.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    for key in ("user_id", "open_id", "union_id"):
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return LARK_CARD_CALLBACK_OPERATOR


def _card_action_context(payload: dict[str, object]) -> dict[str, object]:
    event = payload.get("event")
    if isinstance(event, dict) and isinstance(event.get("context"), dict):
        return dict(event["context"])
    return {}


def _mark_event_confirmed_after_all_receipts(
    session: Session,
    *,
    event: PolicyEvent,
    notification: Notification,
    confirmed_by: str,
    confirmed_at: datetime,
) -> None:
    previous_state = (
        event.current_state.value
        if hasattr(event.current_state, "value")
        else str(event.current_state)
    )
    if previous_state == EventState.CONFIRMED.value:
        return
    event.current_state = EventState.CONFIRMED
    session.add(event)
    record_state_transition(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        from_state=previous_state,
        to_state=EventState.CONFIRMED.value,
        triggered_by="notification_receipt_worker",
        reason="All required notification receipts confirmed",
        metadata={
            "notification_id": str(notification.id),
            "confirmed_by": confirmed_by,
            "confirmed_at": confirmed_at.isoformat(),
        },
    )


def _pending_notification_receipt_count(
    session: Session,
    *,
    notification_id: UUID,
) -> int:
    return int(
        session.scalar(
            sa.select(sa.func.count(NotificationReceipt.id))
            .where(NotificationReceipt.notification_id == notification_id)
            .where(NotificationReceipt.status == ReceiptStatus.PENDING)
        )
        or 0
    )


def _receipt_confirmation_needs_reconcile(
    *,
    event: PolicyEvent,
    notification: Notification,
) -> bool:
    current_state = (
        event.current_state.value
        if hasattr(event.current_state, "value")
        else str(event.current_state)
    )
    return current_state != EventState.CONFIRMED.value or notification.confirmed_at is None


def _reconcile_notification_receipt_completion(
    session: Session,
    *,
    event: PolicyEvent,
    notification: Notification,
    receipt: NotificationReceipt,
    operator: str,
    confirmed_at: datetime,
    enqueue_sync: bool = False,
) -> int:
    pending_count = _pending_notification_receipt_count(
        session,
        notification_id=notification.id,
    )
    if pending_count != 0:
        return pending_count

    resolved_operator = str(receipt.received_by or operator or "").strip()
    resolved_confirmed_at = receipt.received_at or confirmed_at
    notification.confirmed_by = resolved_operator or notification.confirmed_by
    notification.confirmed_at = resolved_confirmed_at
    session.add(notification)
    if _receipt_confirmation_needs_reconcile(event=event, notification=notification):
        _mark_event_confirmed_after_all_receipts(
            session,
            event=event,
            notification=notification,
            confirmed_by=resolved_operator or operator,
            confirmed_at=resolved_confirmed_at,
        )
    if enqueue_sync:
        enqueue_bitable_sync_request(
            session,
            event_id=event.id,
            trigger_event_name=NOTIFICATION_RECEIPT_CONFIRMED,
            trigger_idempotency_suffix=f"reconcile:{receipt.id}",
            payload={
                "notification_id": str(notification.id),
                "receipt_id": str(receipt.id),
                "received_by": resolved_operator or operator,
                "reconciled": True,
            },
        )
    return 0


def _notification_receipt_result_card(
    *,
    event: PolicyEvent,
    notification: Notification,
    received_by: str,
    received_at: datetime,
    remaining_count: int,
) -> dict[str, object]:
    summary = event.summary_zh or event.summary_en or "暂无摘要"
    note_line = (
        "当前所有目标已确认接收。"
        if remaining_count == 0
        else f"当前仍有 {remaining_count} 个目标未确认接收。"
    )
    notification_type_label = NOTIFICATION_TYPE_LABELS.get(
        notification.notification_type,
        notification.notification_type.value,
    )
    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "title": {"tag": "plain_text", "content": "政策通知已确认接收"},
            "template": "green",
        },
        "elements": [
            {
                "tag": "markdown",
                "content": (
                    f"**事件摘要**\n{summary}\n\n"
                    f"通知类型：{notification_type_label}\n"
                    f"确认人：{received_by}\n"
                    f"确认时间：{received_at.astimezone(UTC).strftime('%Y-%m-%d %H:%M UTC')}"
                ),
            },
            {"tag": "note", "elements": [{"tag": "plain_text", "content": note_line}]},
        ],
    }


def build_lark_notification_receipt_action_response(
    outcome: dict[str, object],
) -> dict[str, object]:
    result_card = outcome.get("result_card")
    response: dict[str, object] = {}
    if isinstance(result_card, dict):
        response["card"] = {"type": "raw", "data": result_card}
    status_value = str(outcome.get("status") or "")
    if status_value == "receipt_recorded":
        response["toast"] = {"type": "success", "content": "已确认收到该条政策通知"}
        return response
    if status_value == "receipt_already_recorded":
        response["toast"] = {"type": "warning", "content": "你已经确认过这条政策通知"}
        return response
    response["toast"] = {"type": "warning", "content": "未处理该卡片操作"}
    return response


def notification_receipt_summary_payload(
    session: Session,
    notification: Notification,
) -> dict[str, object]:
    summary = summarize_notification_receipts(session, notification.id)
    return {
        "total_targets": int(summary.total_targets),
        "received_count": int(summary.received_count),
        "pending_count": int(summary.pending_count),
        "fully_received": bool(summary.fully_received),
        "confirmed_at": (
            summary.confirmed_at.isoformat() if summary.confirmed_at is not None else None
        ),
        "latest_received_at": (
            summary.latest_received_at.isoformat()
            if summary.latest_received_at is not None
            else None
        ),
        "latest_received_by": summary.latest_received_by,
    }


def apply_lark_notification_receipt_action(
    session: Session,
    *,
    payload: dict[str, object],
) -> dict[str, object]:
    if not is_lark_notification_receipt_action(payload):
        return {"status": "ignored", "reason": "unsupported_notification_card_action"}
    action_value = _card_action_payload(payload)
    notification_id = action_value.get("notification_id")
    if notification_id is None:
        raise ValueError("Notification card action is missing notification_id")
    notification = session.get(Notification, UUID(str(notification_id)))
    if notification is None:
        raise ValueError("Notification not found")
    event = session.get(PolicyEvent, notification.event_id)
    if event is None:
        raise ValueError("Event not found")
    operator = _card_action_operator(payload)
    receive_context = _card_action_context(payload)

    receipt = None
    open_message_id = str(receive_context.get("open_message_id") or "").strip()
    if open_message_id:
        receipt = session.scalar(
            sa.select(NotificationReceipt)
            .where(NotificationReceipt.notification_id == notification.id)
            .where(NotificationReceipt.message_id == open_message_id)
            .limit(1)
        )
    open_chat_id = str(receive_context.get("open_chat_id") or "").strip()
    if receipt is None and open_chat_id:
        receipt = session.scalar(
            sa.select(NotificationReceipt)
            .where(NotificationReceipt.notification_id == notification.id)
            .where(NotificationReceipt.target_id == open_chat_id)
            .limit(1)
        )
    if receipt is None and operator:
        receipt = session.scalar(
            sa.select(NotificationReceipt)
            .where(NotificationReceipt.notification_id == notification.id)
            .where(NotificationReceipt.target_id == operator)
            .limit(1)
        )

    now = datetime.now(UTC)
    if receipt is None:
        raise ValueError("Notification receipt target could not be resolved")
    elif receipt.status == ReceiptStatus.RECEIVED:
        remaining = _pending_notification_receipt_count(
            session,
            notification_id=notification.id,
        )
        if int(remaining) == 0 and _receipt_confirmation_needs_reconcile(
            event=event,
            notification=notification,
        ):
            remaining = _reconcile_notification_receipt_completion(
                session,
                event=event,
                notification=notification,
                receipt=receipt,
                operator=operator,
                confirmed_at=receipt.received_at or now,
                enqueue_sync=True,
            )
            record_manual_operation(
                session,
                operation_type="notifications.receipt_reconcile",
                operator_id=operator or LARK_CARD_CALLBACK_OPERATOR,
                auth_mode="lark_card_callback",
                resource_type="notification",
                resource_id=notification.id,
                payload_snapshot={
                    "notification_id": str(notification.id),
                    "event_id": str(event.id),
                    "context": receive_context,
                },
                result_summary={
                    "status": "reconciled",
                    "receipt_id": str(receipt.id),
                    "remaining_pending_count": int(remaining),
                },
            )
            session.commit()
        result_card = _notification_receipt_result_card(
            event=event,
            notification=notification,
            received_by=receipt.received_by or operator,
            received_at=receipt.received_at or now,
            remaining_count=int(remaining),
        )
        return {
            "status": "receipt_already_recorded",
            "notification_id": str(notification.id),
            "event_id": str(event.id),
            "operator": operator,
            "result_card": result_card,
        }
    else:
        receipt.status = ReceiptStatus.RECEIVED
        receipt.received_at = now
        receipt.received_by = operator
        receipt.response_payload = {"context": receive_context, "raw_action": dict(action_value)}
        session.add(receipt)

    # This session runs with autoflush disabled. Flush before counting pending
    # receipts so the current click is reflected in the query result.
    session.flush()
    pending_count = _pending_notification_receipt_count(
        session,
        notification_id=notification.id,
    )
    if int(pending_count) == 0:
        pending_count = _reconcile_notification_receipt_completion(
            session,
            event=event,
            notification=notification,
            receipt=receipt,
            operator=operator,
            confirmed_at=now,
        )
    session.flush()
    enqueue_outbox_event(
        session,
        aggregate_type="notification_receipt",
        aggregate_id=receipt.id,
        event_name=NOTIFICATION_RECEIPT_CONFIRMED,
        payload={
            "notification_id": str(notification.id),
            "event_id": str(event.id),
            "receipt_id": str(receipt.id),
            "target_id": receipt.target_id,
            "received_by": operator,
        },
        idempotency_key=f"notification_receipt:{receipt.id}:{NOTIFICATION_RECEIPT_CONFIRMED}",
    )
    enqueue_bitable_sync_request(
        session,
        event_id=event.id,
        trigger_event_name=NOTIFICATION_RECEIPT_CONFIRMED,
        trigger_idempotency_suffix=str(receipt.id),
        payload={
            "notification_id": str(notification.id),
            "receipt_id": str(receipt.id),
            "received_by": operator,
        },
    )
    record_manual_operation(
        session,
        operation_type="notifications.receipt_action",
        operator_id=operator or LARK_CARD_CALLBACK_OPERATOR,
        auth_mode="lark_card_callback",
        resource_type="notification",
        resource_id=notification.id,
        payload_snapshot={
            "notification_id": str(notification.id),
            "event_id": str(event.id),
            "action_value": dict(action_value),
            "context": receive_context,
        },
        result_summary={
            "status": "receipt_recorded",
            "receipt_id": str(receipt.id),
            "remaining_pending_count": int(pending_count),
        },
    )
    session.commit()
    result_card = _notification_receipt_result_card(
        event=event,
        notification=notification,
        received_by=operator,
        received_at=now,
        remaining_count=int(pending_count),
    )
    return {
        "status": "receipt_recorded",
        "notification_id": str(notification.id),
        "event_id": str(event.id),
        "operator": operator,
        "receipt_id": str(receipt.id),
        "result_card": result_card,
    }


def notify_event_record(session: Session, event_id: UUID) -> NotifyEventResult:
    event = session.get(PolicyEvent, event_id)
    if event is None:
        raise ValueError(f"Policy event not found: {event_id}")

    current_state = (
        event.current_state.value
        if hasattr(event.current_state, "value")
        else str(event.current_state)
    )
    if current_state not in NOTIFIABLE_EVENT_STATES:
        return NotifyEventResult(
            event_id=str(event.id),
            notification_id=None,
            state=current_state,
            notification_type=None,
            channel=None,
            send_status=None,
            target_count=0,
            delivery_mode="none",
            status="skipped",
        )

    current_revision_no = int(event.revision_no or 1)
    latest_notification = get_latest_notification_for_event(session, event.id)
    plan = _reuse_existing_notification_plan(event, latest_notification)
    if plan is None:
        plan = _build_notification_plan(event, latest_notification)

    source_title, source_link, source_published_at = _primary_source_reference(session, event)
    del source_title, source_link
    suppress_notification, reference_at, suppress_reason = _should_suppress_historical_notification(
        event,
        latest_notification,
        plan,
        source_published_at=source_published_at,
    )
    if suppress_notification:
        _mark_event_for_historical_first_ingest_review(
            session,
            event=event,
            current_state=current_state,
            plan=plan,
            reference_at=reference_at,
            reason=str(suppress_reason or "historical_first_ingest_notification_suppressed"),
        )
        session.commit()
        return NotifyEventResult(
            event_id=str(event.id),
            notification_id=None,
            state=EventState.NEEDS_REANALYSIS.value,
            notification_type=plan.notification_type.value,
            channel=plan.channel.value,
            send_status=None,
            target_count=0,
            delivery_mode=(
                "suppressed_historical_first_ingest"
                if suppress_reason == "historical_first_ingest_notification_suppressed"
                else str(suppress_reason or "suppressed_historical_first_ingest")
            ),
            status="skipped",
        )

    idempotency_key = _build_idempotency_key(
        event,
        plan.notification_type,
        plan.channel,
    )
    notification = get_notification_by_idempotency_key(session, idempotency_key)
    created = False

    if notification is None:
        notification = Notification(
            id=uuid4(),
            event_id=event.id,
            event_revision_no=current_revision_no,
            notification_type=plan.notification_type,
            channel=plan.channel,
            idempotency_key=idempotency_key,
            target_user_ids=list(plan.target_user_ids),
            escalation_level=plan.escalation_level,
        )
        session.add(notification)
        session.flush()
        created = True
        enqueue_outbox_event(
            session,
            aggregate_type="notification",
            aggregate_id=notification.id,
            event_name=NOTIFICATION_REQUESTED,
            payload={
                "notification_id": str(notification.id),
                "event_id": str(event.id),
                "notification_type": plan.notification_type.value,
                "channel": plan.channel.value,
                "target_count": len(plan.target_user_ids),
            },
            idempotency_key=f"notification:{notification.id}:{NOTIFICATION_REQUESTED}",
        )

    send_status = _coerce_send_status(notification.send_status)
    if send_status == SendStatus.SENT:
        if current_state != EventState.NOTIFIED.value:
            event.current_state = EventState.NOTIFIED
            session.add(event)
            session.flush()
            record_state_transition(
                session,
                entity_type=EntityType.EVENT,
                entity_id=event.id,
                from_state=current_state,
                to_state=EventState.NOTIFIED.value,
                triggered_by="notification_worker",
                reason="Existing notification already delivered",
                metadata={
                    "notification_id": str(notification.id),
                    "notification_type": plan.notification_type.value,
                },
            )
        _upsert_notification_receipts(
            session,
            notification=notification,
            event=event,
            plan=plan,
            delivery_result=DeliveryResult(
                send_status=SendStatus.SENT,
                message_id=notification.lark_message_id,
                delivery_mode="existing",
                delivered_targets=[
                    {
                        "target_id": target_id,
                        "message_id": notification.lark_message_id,
                        "receive_id_type": _notification_target_receive_id_type(str(target_id)),
                    }
                    for target_id in list(notification.target_user_ids or [])
                ],
            ),
        )
        session.commit()
        return NotifyEventResult(
            event_id=str(event.id),
            notification_id=str(notification.id),
            state=EventState.NOTIFIED.value,
            notification_type=plan.notification_type.value,
            channel=plan.channel.value,
            send_status=SendStatus.SENT.value,
            target_count=len(notification.target_user_ids or []),
            delivery_mode="existing",
            status="already_sent",
        )

    delivery_result = _deliver_notification(session, notification, event, plan)
    notification.send_status = delivery_result.send_status
    notification.lark_message_id = delivery_result.message_id
    if delivery_result.send_status == SendStatus.SENT:
        notification.sent_at = datetime.now(UTC)
        event.current_state = EventState.NOTIFIED
        session.add(notification)
        session.add(event)
        session.flush()

        if current_state != EventState.NOTIFIED.value:
            record_state_transition(
                session,
                entity_type=EntityType.EVENT,
                entity_id=event.id,
                from_state=current_state,
                to_state=EventState.NOTIFIED.value,
                triggered_by="notification_worker",
                reason="Notification delivered",
                metadata={
                    "notification_id": str(notification.id),
                    "notification_type": plan.notification_type.value,
                    "delivery_mode": delivery_result.delivery_mode,
                },
            )

        enqueue_outbox_event(
            session,
            aggregate_type="notification",
            aggregate_id=notification.id,
            event_name=NOTIFICATION_SENT,
            payload={
                "notification_id": str(notification.id),
                "event_id": str(event.id),
                "notification_type": plan.notification_type.value,
                "channel": plan.channel.value,
                "message_id": delivery_result.message_id,
                "delivery_mode": delivery_result.delivery_mode,
            },
            idempotency_key=f"notification:{notification.id}:{NOTIFICATION_SENT}",
        )
        enqueue_bitable_sync_request(
            session,
            event_id=event.id,
            trigger_event_name=NOTIFICATION_SENT,
            trigger_idempotency_suffix=str(notification.id),
            payload={
                "notification_id": str(notification.id),
                "notification_type": plan.notification_type.value,
            },
        )
        _upsert_notification_receipts(
            session,
            notification=notification,
            event=event,
            plan=plan,
            delivery_result=delivery_result,
        )
        session.commit()
        return NotifyEventResult(
            event_id=str(event.id),
            notification_id=str(notification.id),
            state=EventState.NOTIFIED.value,
            notification_type=plan.notification_type.value,
            channel=plan.channel.value,
            send_status=SendStatus.SENT.value,
            target_count=len(notification.target_user_ids or []),
            delivery_mode=delivery_result.delivery_mode,
            status="sent" if created else "resent",
        )

    notification.send_status = SendStatus.FAILED
    session.add(notification)
    session.commit()
    return NotifyEventResult(
        event_id=str(event.id),
        notification_id=str(notification.id),
        state=current_state,
        notification_type=plan.notification_type.value,
        channel=plan.channel.value,
        send_status=SendStatus.FAILED.value,
        target_count=len(notification.target_user_ids or []),
        delivery_mode=delivery_result.delivery_mode,
        status="failed",
    )


def process_pending_notification_receipts(
    session: Session,
    *,
    limit: int | None = None,
    as_of: datetime | None = None,
) -> NotificationReceiptReminderResult:
    settings = get_settings()
    now = as_of or datetime.now(UTC)
    batch_size = int(limit or getattr(settings, "notification_receipt_ops_batch_size", 50) or 50)
    reminder_after_hours = max(
        1,
        int(getattr(settings, "notification_receipt_reminder_after_hours", 24) or 24),
    )
    reminder_interval_hours = max(
        1,
        int(getattr(settings, "notification_receipt_reminder_interval_hours", 24) or 24),
    )
    reminder_cutoff = now - timedelta(hours=reminder_after_hours)
    resend_cutoff = now - timedelta(hours=reminder_interval_hours)

    stmt = (
        sa.select(NotificationReceipt, Notification, PolicyEvent)
        .join(Notification, Notification.id == NotificationReceipt.notification_id)
        .join(PolicyEvent, PolicyEvent.id == NotificationReceipt.event_id)
        .where(NotificationReceipt.status == ReceiptStatus.PENDING)
        .where(Notification.sent_at.is_not(None))
        .where(Notification.sent_at <= reminder_cutoff)
        .where(
            sa.or_(
                NotificationReceipt.updated_at.is_(None),
                NotificationReceipt.updated_at <= resend_cutoff,
            )
        )
        .order_by(NotificationReceipt.updated_at.asc(), NotificationReceipt.created_at.asc())
        .limit(max(1, batch_size))
    )
    rows = list(session.execute(stmt).all())

    reminded_count = 0
    skipped_count = 0
    failed_count = 0
    client: LarkClient | None = None

    for receipt, notification, event in rows:
        if (
            event is None
            or notification is None
            or str(getattr(receipt, "target_id", "")).strip() == ""
        ):
            skipped_count += 1
            continue
        is_cross_year_historical, _reference_at = _is_cross_year_historical_event(event)
        if is_cross_year_historical:
            skipped_count += 1
            continue
        target_id = str(receipt.target_id).strip()
        receive_id_type = _notification_target_receive_id_type(target_id)
        if receive_id_type != "user_id":
            skipped_count += 1
            continue
        try:
            if client is None:
                client = LarkClient()
            plan = NotificationPlan(
                notification_type=_coerce_notification_type(notification.notification_type)
                or NotificationType.NEW,
                channel=_coerce_notification_channel(notification.channel)
                or NotificationChannel.LARK_MESSAGE,
                target_user_ids=[target_id],
                group_target_ids=[],
                receipt_required_target_ids=[target_id],
                escalation_level=int(getattr(notification, "escalation_level", 0) or 0),
            )
            delivered = deliver_lark_card_to_targets(
                card=_build_notification_card(
                    event,
                    plan,
                    session=session,
                    notification=notification,
                    include_receipt_action=True,
                ),
                targets=notification_delivery_targets([target_id]),
                client=client,
            )
            if delivered:
                receipt.message_id = str(delivered[0].get("message_id") or receipt.message_id or "")
            receipt.delivered_at = now
            receipt.updated_at = now
            payload = dict(receipt.response_payload or {})
            payload["last_reminder_at"] = now.isoformat()
            payload["last_reminder_message_id"] = receipt.message_id
            payload["reminder_count"] = int(payload.get("reminder_count") or 0) + 1
            receipt.response_payload = payload
            session.add(receipt)
            enqueue_outbox_event(
                session,
                aggregate_type="notification",
                aggregate_id=notification.id,
                event_name=NOTIFICATION_RECEIPT_REMINDER_SENT,
                payload={
                    "notification_id": str(notification.id),
                    "event_id": str(event.id),
                    "receipt_id": str(receipt.id),
                    "target_id": target_id,
                },
                idempotency_key=f"notification:{notification.id}:receipt_reminder:{receipt.id}:{payload['reminder_count']}",
            )
            record_manual_operation(
                session,
                operation_type="notifications.receipt_reminder",
                operator_id="notification_receipt_worker",
                auth_mode="system_task",
                resource_type="notification_receipt",
                resource_id=receipt.id,
                payload_snapshot={
                    "notification_id": str(notification.id),
                    "event_id": str(event.id),
                    "target_id": target_id,
                },
                result_summary={
                    "status": "reminded",
                    "message_id": receipt.message_id,
                    "reminder_count": payload["reminder_count"],
                },
            )
            reminded_count += 1
        except Exception as exc:  # pragma: no cover
            failed_count += 1
            logger.warning(
                "notification.receipt_reminder_failed",
                notification_id=str(notification.id),
                receipt_id=str(receipt.id),
                target_id=target_id,
                error=str(exc),
            )

    if rows:
        session.commit()

    return NotificationReceiptReminderResult(
        scanned_count=len(rows),
        reminded_count=reminded_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        as_of=now,
    )


__all__ = [
    "DeliveryResult",
    "NotificationPlan",
    "NotificationReceiptReminderResult",
    "NotificationReceiptSummary",
    "NotifyEventResult",
    "_build_notification_plan",
    "_determine_notification_type",
    "get_latest_notification_for_event",
    "get_notification_by_idempotency_key",
    "notification_receipt_summary_payload",
    "notify_event_record",
    "process_pending_notification_receipts",
    "summarize_notification_receipts",
]
