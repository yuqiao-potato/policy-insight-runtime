from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.core.metrics import record_approval_card_action
from policy_insight.core.published_at import resolve_publication_datetime
from policy_insight.domain.enums import (
    ApprovalStatus,
    CountryCode,
    EntityType,
    EventState,
    ImpactRating,
    PolicyType,
)
from policy_insight.domain.events import (
    APPROVAL_DECIDED,
    APPROVAL_REMINDER_SENT,
    APPROVAL_REQUESTED,
)
from policy_insight.integrations.lark import LarkAPIError, LarkClient, get_lark_runtime_status
from policy_insight.integrations.lark_delivery import (
    approval_delivery_targets,
    deliver_lark_card_to_targets,
)
from policy_insight.integrations.llm import LLMClient
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.event import EventSource, PolicyEvent
from policy_insight.models.ops import ApprovalTask, Notification
from policy_insight.schemas.approval import ApprovalCallback
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.manual_audit_service import (
    get_manual_operation_audit_summary,
    record_manual_operation,
)
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.state_transition_service import record_state_transition

logger = get_logger(__name__)
LARK_APPROVAL_EVENT_TYPE = "approval_instance"
LARK_CARD_ACTION_EVENT_TYPE = "card.action.trigger"
LARK_CARD_APPROVAL_ACTION = "policy_insight_approval_decision"
LARK_CARD_CALLBACK_OPERATOR = "lark_card_callback"
LARK_CALLBACK_OPERATOR = "lark_callback"
APPROVAL_OPS_OPERATOR = "approval_ops_worker"

COUNTRY_NAMES_ZH = {
    CountryCode.NG.value: "尼日利亚",
    CountryCode.KE.value: "肯尼亚",
    CountryCode.TZ.value: "坦桑尼亚",
    CountryCode.UG.value: "乌干达",
}
POLICY_TYPE_LABELS_ZH = {
    PolicyType.LICENSE_CHANGE.value: "牌照调整",
    PolicyType.TAX_CHANGE.value: "税务调整",
    PolicyType.OPERATING_COMPLIANCE.value: "经营合规要求",
    PolicyType.ADVERTISING_RESTRICTION.value: "广告限制",
    PolicyType.CONSUMER_PROTECTION.value: "消费者保护",
    PolicyType.AML_COMPLIANCE.value: "反洗钱合规",
    PolicyType.MARKET_ACCESS_RESTRICTION.value: "市场准入限制",
    PolicyType.ENFORCEMENT_PENALTY.value: "执法处罚",
    PolicyType.OTHER.value: "其他政策变化",
}
IMPACT_LABELS_ZH = {
    ImpactRating.CRITICAL.value: "严重",
    ImpactRating.HIGH.value: "高",
    ImpactRating.MEDIUM.value: "中",
    ImpactRating.LOW.value: "低",
}
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_APPROVAL_SUMMARY_NOISE_PATTERNS = (
    r"^.*?博彩政策事件[:：]\s*",
    r"^综合\s*\d+\s*个来源判断[，,:：；;]?\s*",
    r"^此事件属于[^；;。]+[；;。]?\s*",
    r"^主要发布/牵头机构为[^；;。]+[；;。]?\s*",
    r"^Tier-1\s*影响评级为[^；;。]+[；;。]?\s*",
    r"^识别到的生效日期为[^；;。]+[；;。]?\s*",
    r"^关键词包括[^。]+[。]?\s*",
)
_LEGACY_APPROVAL_TARGETS = {
    "compliance-team",
    "compliance-manager",
    "compliance-director",
}

TERMINAL_APPROVAL_STATUSES = {
    ApprovalStatus.APPROVED,
    ApprovalStatus.REJECTED,
    ApprovalStatus.CANCELLED,
    ApprovalStatus.EXPIRED,
}

_APPROVAL_REVIEW_REASON_ALLOWLIST = {
    "knowledge_conflict_detected",
    "feedback_merge_error",
    "state_validation_failed",
    "validation_status_failed",
}
_APPROVAL_VALIDATION_WARNING_ALLOWLIST = {
    "source_discrepancies_detected",
}


@dataclass(slots=True)
class ApprovalRequestResult:
    approval_task_id: str
    event_id: str
    notification_id: str | None
    status: str
    approval_mode: str
    target_count: int
    created: bool


@dataclass(slots=True)
class ApprovalCallbackEnvelope:
    payload: dict[str, Any]
    is_url_verification: bool = False
    challenge: str | None = None


@dataclass(slots=True)
class ApprovalRecord:
    approval_task_id: UUID
    event_id: UUID
    notification_id: UUID | None
    lark_approval_code: str | None
    approval_mode: str
    requested_to: list[str]
    status: ApprovalStatus | str
    event_summary_zh: str | None
    impact_rating: str | None
    event_current_state: str | None
    approved_by: str | None
    approved_at: datetime | None
    rejected_by: str | None
    rejected_at: datetime | None
    response_payload: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_task_id": self.approval_task_id,
            "event_id": self.event_id,
            "notification_id": self.notification_id,
            "lark_approval_code": self.lark_approval_code,
            "approval_mode": self.approval_mode,
            "requested_to": list(self.requested_to or []),
            "status": _event_value(self.status),
            "event_summary_zh": self.event_summary_zh,
            "impact_rating": self.impact_rating,
            "event_current_state": self.event_current_state,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "rejected_by": self.rejected_by,
            "rejected_at": self.rejected_at,
            "response_payload": dict(self.response_payload or {}),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(slots=True)
class ApprovalSummary:
    total_count: int
    pending_count: int
    approved_count: int
    rejected_count: int
    expired_count: int
    cancelled_count: int
    unique_event_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_count": self.total_count,
            "pending_count": self.pending_count,
            "approved_count": self.approved_count,
            "rejected_count": self.rejected_count,
            "expired_count": self.expired_count,
            "cancelled_count": self.cancelled_count,
            "unique_event_count": self.unique_event_count,
        }


@dataclass(slots=True)
class ApprovalStatusSummary:
    status: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "count": self.count}


@dataclass(slots=True)
class ApprovalModeSummary:
    approval_mode: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"approval_mode": self.approval_mode, "count": self.count}


@dataclass(slots=True)
class ApprovalImpactSummary:
    impact_rating: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"impact_rating": self.impact_rating, "count": self.count}


@dataclass(slots=True)
class ApprovalOperatorSummary:
    operator: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"operator": self.operator, "count": self.count}


@dataclass(slots=True)
class ApprovalHistorySummary:
    lookback_hours: int
    window_start: datetime
    as_of: datetime
    approval_summary: ApprovalSummary
    by_status: list[ApprovalStatusSummary]
    by_approval_mode: list[ApprovalModeSummary]
    by_impact_rating: list[ApprovalImpactSummary]
    by_operator: list[ApprovalOperatorSummary]

    def to_dict(self) -> dict[str, Any]:
        return {
            "lookback_hours": self.lookback_hours,
            "window_start": self.window_start,
            "as_of": self.as_of,
            "approval_summary": self.approval_summary.to_dict(),
            "by_status": [item.to_dict() for item in self.by_status],
            "by_approval_mode": [item.to_dict() for item in self.by_approval_mode],
            "by_impact_rating": [item.to_dict() for item in self.by_impact_rating],
            "by_operator": [item.to_dict() for item in self.by_operator],
        }


@dataclass(slots=True)
class ApprovalOpsProcessResult:
    scanned_count: int
    processed_count: int
    expired_count: int
    reminded_count: int
    failed_count: int
    skipped_count: int
    as_of: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned_count": self.scanned_count,
            "processed_count": self.processed_count,
            "expired_count": self.expired_count,
            "reminded_count": self.reminded_count,
            "failed_count": self.failed_count,
            "skipped_count": self.skipped_count,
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


def _coerce_approval_status(value: ApprovalStatus | str | None) -> ApprovalStatus | None:
    if value is None:
        return None
    if isinstance(value, ApprovalStatus):
        return value
    try:
        return ApprovalStatus(value)
    except ValueError:
        return None


def approval_required_for_event(event: PolicyEvent) -> bool:
    if bool(event.knowledge_conflict):
        return True
    if isinstance(getattr(event, "knowledge_conflict_detail", None), dict):
        conflicts = event.knowledge_conflict_detail.get("conflicts")
        if isinstance(conflicts, list) and any(isinstance(item, dict) for item in conflicts):
            return True
    if isinstance(getattr(event, "source_discrepancies", None), list) and any(
        isinstance(item, dict) for item in event.source_discrepancies
    ):
        return True
    if bool(getattr(event, "degraded_processing", False)):
        return True

    validation_result = (
        dict(event.validation_result) if isinstance(event.validation_result, dict) else {}
    )
    review_reasons = validation_result.get("review_reasons")
    if isinstance(review_reasons, list):
        normalized_reasons = {
            str(item or "").strip().lower()
            for item in review_reasons
            if str(item or "").strip()
        }
        if normalized_reasons & _APPROVAL_REVIEW_REASON_ALLOWLIST:
            return True

    warnings = validation_result.get("warnings")
    if isinstance(warnings, list):
        normalized_warnings = {
            str(item or "").strip().lower() for item in warnings if str(item or "").strip()
        }
        if normalized_warnings & _APPROVAL_VALIDATION_WARNING_ALLOWLIST:
            return True

    return False


def _resolve_approval_targets(event: PolicyEvent) -> list[str]:
    settings = get_settings()
    rating = _coerce_impact_rating(event.impact_rating)
    if rating == ImpactRating.CRITICAL:
        return list(
            settings.approval_critical_targets or settings.notification_critical_targets or []
        )
    if rating == ImpactRating.HIGH:
        return list(settings.approval_high_targets or settings.notification_high_targets or [])
    return []


def _build_approval_payload(
    event: PolicyEvent,
    notification: Notification | None,
) -> dict[str, object]:
    detail = (
        dict(event.knowledge_conflict_detail)
        if isinstance(event.knowledge_conflict_detail, dict)
        else {}
    )
    conflicts = detail.get("conflicts")
    conflict_topics = (
        [
            str(topic)
            for topic in (item.get("topic") for item in conflicts if isinstance(item, dict))
            if topic
        ]
        if isinstance(conflicts, list)
        else []
    )
    return {
        "event_id": str(event.id),
        "notification_id": str(notification.id) if notification is not None else None,
        "impact_rating": (
            event.impact_rating.value
            if hasattr(event.impact_rating, "value")
            else event.impact_rating
        ),
        "summary_zh": event.summary_zh,
        "countries": [
            country.value if hasattr(country, "value") else str(country)
            for country in event.countries or []
        ],
        "knowledge_conflict": bool(event.knowledge_conflict),
        "knowledge_conflict_count": len(conflict_topics),
        "knowledge_conflict_topics": conflict_topics,
        "requested_at": datetime.now(UTC).isoformat(),
    }


def get_latest_approval_for_event(session: Session, event_id: UUID) -> ApprovalTask | None:
    stmt = (
        sa.select(ApprovalTask)
        .where(ApprovalTask.event_id == event_id)
        .order_by(ApprovalTask.created_at.desc())
        .limit(1)
    )
    return session.scalar(stmt)


def list_approvals_for_event(session: Session, event_id: UUID) -> list[ApprovalTask]:
    stmt = (
        sa.select(ApprovalTask)
        .where(ApprovalTask.event_id == event_id)
        .order_by(ApprovalTask.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def get_approval_task(session: Session, approval_task_id: UUID) -> ApprovalTask:
    approval_task = session.get(ApprovalTask, approval_task_id)
    if approval_task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval task not found",
        )
    return approval_task


def _build_lark_approval_code(approval_task: ApprovalTask) -> str:
    return f"mock-approval-{approval_task.id}"


def _build_lark_card_approval_code(approval_task: ApprovalTask) -> str:
    return f"lark-card-approval-{approval_task.id}"


def _is_lark_card_approval_code(value: object) -> bool:
    return isinstance(value, str) and value.startswith("lark-card-approval-")


def _event_value(value) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _resolve_approval_mode(approval_task: ApprovalTask) -> str:
    ops_metadata = _approval_ops_metadata(approval_task.response_payload)
    delivery_state = str(ops_metadata.get("delivery_state") or "").strip().lower()
    if delivery_state == "pending_delivery":
        return "pending_delivery"
    approval_code = approval_task.lark_approval_code
    if approval_code is None:
        return "mock"
    if str(approval_code).startswith("mock-approval-"):
        return "mock"
    if _is_lark_card_approval_code(str(approval_code)):
        return "lark_card"
    return "lark"


def _approval_mode_expr():
    return sa.case(
        (
            ApprovalTask.response_payload["ops"]["delivery_state"].astext == "pending_delivery",
            "pending_delivery",
        ),
        (ApprovalTask.lark_approval_code.is_(None), "mock"),
        (ApprovalTask.lark_approval_code.like("mock-approval-%"), "mock"),
        (ApprovalTask.lark_approval_code.like("lark-card-approval-%"), "lark_card"),
        else_="lark",
    )


def _approval_operator_expr():
    return sa.func.coalesce(ApprovalTask.approved_by, ApprovalTask.rejected_by)


def _parse_iso_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _approval_ops_config_value(name: str, default: int, *, minimum: int = 1) -> int:
    raw_value = getattr(get_settings(), name, default)
    try:
        return max(minimum, int(raw_value or default))
    except (TypeError, ValueError):
        return default


def _approval_expire_after_hours() -> int:
    return _approval_ops_config_value("approval_expire_after_hours", 72)


def _approval_reminder_after_hours() -> int:
    return _approval_ops_config_value("approval_reminder_after_hours", 24)


def _approval_reminder_interval_hours() -> int:
    return _approval_ops_config_value("approval_reminder_interval_hours", 24)


def _approval_ops_batch_size(limit: int | None = None) -> int:
    if limit is not None:
        return max(1, int(limit))
    return _approval_ops_config_value("approval_ops_batch_size", 50)


def _approval_reminder_receive_id_type() -> str:
    return str(getattr(get_settings(), "approval_lark_approver_id_type", "user_id") or "user_id")


def _approval_has_lark_config() -> bool:
    settings = get_settings()
    return bool(
        getattr(settings, "lark_app_id", None) and getattr(settings, "lark_app_secret", None)
    )


def _configured_approval_targets(event: PolicyEvent | None = None) -> list[str]:
    settings = get_settings()
    if event is not None:
        resolved_targets = [
            str(target).strip()
            for target in _resolve_approval_targets(event)
            if isinstance(target, str) and str(target).strip()
        ]
        if resolved_targets:
            return resolved_targets
    for candidates in (
        getattr(settings, "approval_high_targets", []),
        getattr(settings, "notification_high_targets", []),
        getattr(settings, "notification_default_targets", []),
    ):
        normalized_targets = [
            str(target).strip()
            for target in (candidates or [])
            if isinstance(target, str) and str(target).strip()
        ]
        if normalized_targets:
            return normalized_targets
    return []


def _is_legacy_approval_target(value: object) -> bool:
    if not isinstance(value, str):
        return False
    normalized = value.strip()
    return normalized in _LEGACY_APPROVAL_TARGETS or normalized.startswith("compliance-")


def _approval_targets(
    approval_task: ApprovalTask,
    *,
    event: PolicyEvent | None = None,
) -> list[str]:
    requested_targets = [
        str(target).strip()
        for target in (approval_task.requested_to or [])
        if isinstance(target, str) and str(target).strip()
    ]
    non_legacy_targets = [
        target for target in requested_targets if not _is_legacy_approval_target(target)
    ]
    if non_legacy_targets:
        return non_legacy_targets
    configured_targets = _configured_approval_targets(event)
    if configured_targets:
        return configured_targets
    if requested_targets:
        return requested_targets
    return ["compliance-manager"]


def _approval_ops_metadata(current_payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(current_payload, dict):
        return {}
    ops_metadata = current_payload.get("ops")
    return dict(ops_metadata) if isinstance(ops_metadata, dict) else {}


def _merge_approval_ops_payload(
    current_payload: dict[str, Any] | None,
    *,
    ops_updates: dict[str, Any],
) -> dict[str, Any]:
    payload = dict(current_payload or {}) if isinstance(current_payload, dict) else {}
    payload["ops"] = {
        **_approval_ops_metadata(payload),
        **ops_updates,
    }
    return payload


def _approval_reminder_count(approval_task: ApprovalTask) -> int:
    raw_value = _approval_ops_metadata(approval_task.response_payload).get("reminder_count", 0)
    try:
        return max(0, int(raw_value))
    except (TypeError, ValueError):
        return 0


def _approval_expire_at(approval_task: ApprovalTask, *, expire_after_hours: int) -> datetime:
    created_at = approval_task.created_at or datetime.now(UTC)
    return created_at + timedelta(hours=max(1, expire_after_hours))


def _approval_reminder_due(
    approval_task: ApprovalTask,
    *,
    as_of: datetime,
    expire_after_hours: int,
    reminder_after_hours: int,
    reminder_interval_hours: int,
) -> bool:
    if _coerce_approval_status(approval_task.status) != ApprovalStatus.PENDING:
        return False
    created_at = approval_task.created_at or as_of
    if as_of < created_at + timedelta(hours=max(1, reminder_after_hours)):
        return False
    if as_of >= _approval_expire_at(approval_task, expire_after_hours=expire_after_hours):
        return False
    last_reminded_at = _parse_iso_datetime(
        _approval_ops_metadata(approval_task.response_payload).get("last_reminded_at")
    )
    if last_reminded_at is None:
        return True
    return as_of >= last_reminded_at + timedelta(hours=max(1, reminder_interval_hours))


def list_pending_approval_tasks_for_ops(
    session: Session,
    *,
    as_of: datetime | None = None,
    limit: int | None = None,
) -> list[ApprovalTask]:
    effective_as_of = as_of or datetime.now(UTC)
    stmt = (
        sa.select(ApprovalTask)
        .where(ApprovalTask.status == ApprovalStatus.PENDING)
        .where(ApprovalTask.created_at <= effective_as_of)
        .order_by(ApprovalTask.created_at.asc())
        .limit(_approval_ops_batch_size(limit))
    )
    return list(session.scalars(stmt).all())


def _approval_card_template(event: PolicyEvent | None) -> str:
    impact_rating = _event_value(event.impact_rating) if event is not None else None
    if impact_rating == ImpactRating.CRITICAL.value:
        return "red"
    if impact_rating == ImpactRating.HIGH.value:
        return "orange"
    return "blue"


def _build_approval_reminder_card(
    approval_task: ApprovalTask,
    *,
    event: PolicyEvent | None,
    reminder_count: int,
    expire_at: datetime,
) -> dict[str, Any]:
    impact_rating = _event_value(event.impact_rating) if event is not None else "pending"
    return {
        "header": {
            "title": f"[{str(impact_rating).upper()}] approval reminder",
            "template": _approval_card_template(event),
        },
        "approval": {
            "approval_task_id": str(approval_task.id),
            "event_id": str(approval_task.event_id),
            "notification_id": (
                str(approval_task.notification_id) if approval_task.notification_id else None
            ),
            "approval_mode": _resolve_approval_mode(approval_task),
            "lark_approval_code": approval_task.lark_approval_code,
            "status": _event_value(approval_task.status),
            "requested_to": _approval_targets(approval_task, event=event),
            "summary_zh": event.summary_zh if event is not None else None,
            "current_state": _event_value(event.current_state) if event is not None else None,
            "impact_rating": impact_rating,
            "reminder_count": reminder_count,
            "expires_at": expire_at.isoformat(),
        },
    }


def _deliver_approval_reminder(
    session: Session,
    approval_task: ApprovalTask,
    *,
    event: PolicyEvent | None,
    reminder_count: int,
    expire_at: datetime,
) -> tuple[str, list[str], list[str]]:
    target_ids = _approval_targets(approval_task, event=event)
    approval_task.requested_to = list(target_ids)
    if not _approval_has_lark_config() or event is None:
        return (
            "mock",
            target_ids,
            [f"mock-reminder-{approval_task.id}-{index + 1}" for index, _ in enumerate(target_ids)],
        )

    receive_id_type, response_refs, delivered_targets = _deliver_lark_card_approval(
        session,
        approval_task,
        event,
        session.get(Notification, approval_task.notification_id)
        if approval_task.notification_id is not None
        else None,
        targets=target_ids,
    )
    approval_task.lark_approval_code = _build_lark_card_approval_code(approval_task)
    approval_task.response_payload = _merge_approval_card_delivery_payload(
        approval_task.response_payload,
        receive_id_type=receive_id_type,
        target_ids=target_ids,
        response_refs=response_refs,
        delivered_targets=delivered_targets,
        sent_at=datetime.now(UTC),
    )
    return "lark_card", target_ids, response_refs


def _mark_approval_expired(
    session: Session,
    approval_task: ApprovalTask,
    *,
    as_of: datetime,
    expire_after_hours: int,
) -> None:
    approval_task.status = ApprovalStatus.EXPIRED
    approval_task.updated_at = as_of
    approval_task.response_payload = _merge_approval_ops_payload(
        approval_task.response_payload,
        ops_updates={
            "expired_at": as_of.isoformat(),
            "expired_by": APPROVAL_OPS_OPERATOR,
            "expire_after_hours": expire_after_hours,
        },
    )
    session.add(approval_task)
    session.flush()
    enqueue_outbox_event(
        session,
        aggregate_type="approval_task",
        aggregate_id=approval_task.id,
        event_name=APPROVAL_DECIDED,
        payload={
            "approval_task_id": str(approval_task.id),
            "event_id": str(approval_task.event_id),
            "status": ApprovalStatus.EXPIRED.value,
            "operator": APPROVAL_OPS_OPERATOR,
        },
        idempotency_key=f"approval:{approval_task.id}:{APPROVAL_DECIDED}:{ApprovalStatus.EXPIRED.value}",
    )
    enqueue_bitable_sync_request(
        session,
        event_id=approval_task.event_id,
        trigger_event_name=APPROVAL_DECIDED,
        trigger_idempotency_suffix=f"{approval_task.id}:{ApprovalStatus.EXPIRED.value}",
        payload={
            "approval_task_id": str(approval_task.id),
            "status": ApprovalStatus.EXPIRED.value,
        },
    )


def _record_approval_reminder(
    session: Session,
    approval_task: ApprovalTask,
    *,
    as_of: datetime,
    reminder_count: int,
    reminder_after_hours: int,
    reminder_interval_hours: int,
    expire_at: datetime,
    delivery_mode: str,
    target_ids: list[str],
    response_refs: list[str],
) -> None:
    approval_task.updated_at = as_of
    approval_task.response_payload = _merge_approval_ops_payload(
        approval_task.response_payload,
        ops_updates={
            "last_reminded_at": as_of.isoformat(),
            "reminder_count": reminder_count,
            "reminder_after_hours": reminder_after_hours,
            "reminder_interval_hours": reminder_interval_hours,
            "expire_at": expire_at.isoformat(),
            "last_reminder_delivery_mode": delivery_mode,
            "last_reminder_targets": list(target_ids),
            "last_reminder_response_refs": list(response_refs),
        },
    )
    session.add(approval_task)
    session.flush()
    enqueue_outbox_event(
        session,
        aggregate_type="approval_task",
        aggregate_id=approval_task.id,
        event_name=APPROVAL_REMINDER_SENT,
        payload={
            "approval_task_id": str(approval_task.id),
            "event_id": str(approval_task.event_id),
            "notification_id": (
                str(approval_task.notification_id) if approval_task.notification_id else None
            ),
            "approval_mode": _resolve_approval_mode(approval_task),
            "delivery_mode": delivery_mode,
            "target_ids": list(target_ids),
            "response_refs": list(response_refs),
            "reminder_count": reminder_count,
            "expires_at": expire_at.isoformat(),
        },
        idempotency_key=f"approval:{approval_task.id}:{APPROVAL_REMINDER_SENT}:{reminder_count}",
    )


def _record_approval_expire_notice(
    approval_task: ApprovalTask,
    *,
    as_of: datetime,
    delivery_mode: str,
    target_ids: list[str],
    response_refs: list[str],
) -> None:
    approval_task.updated_at = as_of
    approval_task.response_payload = _merge_approval_ops_payload(
        approval_task.response_payload,
        ops_updates={
            "last_expire_notice_at": as_of.isoformat(),
            "last_expire_notice_delivery_mode": delivery_mode,
            "last_expire_notice_targets": list(target_ids),
            "last_expire_notice_response_refs": list(response_refs),
        },
    )


def _build_lark_approval_form(
    event: PolicyEvent,
    notification: Notification | None,
    *,
    targets: list[str],
) -> list[dict[str, str]]:
    widget_ids = dict(getattr(get_settings(), "approval_lark_form_widget_ids", {}) or {})
    field_values = {
        "summary": event.summary_zh or "",
        "event_id": str(event.id),
        "notification_id": str(notification.id) if notification is not None else "",
        "impact_rating": _event_value(event.impact_rating) or "",
        "policy_type": _event_value(event.policy_type) or "",
        "countries": ", ".join(_event_value(country) or "" for country in (event.countries or [])),
        "requested_to": ", ".join(targets),
    }
    field_types = {
        "summary": "textarea",
        "event_id": "input",
        "notification_id": "input",
        "impact_rating": "input",
        "policy_type": "input",
        "countries": "input",
        "requested_to": "input",
    }
    form: list[dict[str, str]] = []
    for field_name, widget_id in widget_ids.items():
        normalized_widget_id = str(widget_id or "").strip()
        if not normalized_widget_id or field_name not in field_values:
            continue
        form.append(
            {
                "id": normalized_widget_id,
                "type": field_types[field_name],
                "value": field_values[field_name],
            }
        )
    return form


def _build_lark_approval_request(
    approval_task: ApprovalTask,
    event: PolicyEvent,
    notification: Notification | None,
    *,
    targets: list[str],
) -> tuple[dict[str, object] | None, list[str]]:
    settings = get_settings()
    approval_code = getattr(settings, "approval_lark_approval_code", None)
    initiator_user_id = getattr(settings, "approval_lark_user_id", None)
    initiator_open_id = getattr(settings, "approval_lark_open_id", None)

    missing: list[str] = []
    if not approval_code:
        missing.append("approval_lark_approval_code")
    if not initiator_user_id and not initiator_open_id:
        missing.append("approval_lark_user_id|approval_lark_open_id")

    form = _build_lark_approval_form(event, notification, targets=targets)
    if not form:
        missing.append("approval_lark_form_widget_ids")
    if missing:
        return None, missing

    payload: dict[str, object] = {
        "approval_code": str(approval_code),
        "form": form,
        "uuid": str(approval_task.id),
    }
    if initiator_user_id:
        payload["user_id"] = str(initiator_user_id)
    elif initiator_open_id:
        payload["open_id"] = str(initiator_open_id)

    approver_node_id = getattr(settings, "approval_lark_approver_node_id", None)
    approver_id_type = str(
        getattr(settings, "approval_lark_approver_id_type", "user_id") or "user_id"
    )
    if approver_node_id and targets:
        approver_key = (
            "node_approver_open_id_list"
            if approver_id_type == "open_id"
            else "node_approver_user_id_list"
        )
        payload[approver_key] = [{"key": str(approver_node_id), "value": list(targets)}]

    return payload, []


def _approval_lark_card_enabled() -> bool:
    return bool(getattr(get_settings(), "approval_lark_card_enabled", False))


def get_approval_readiness() -> dict[str, Any]:
    settings = get_settings()
    lark_status = get_lark_runtime_status()
    configured_targets = _configured_approval_targets()
    card_enabled = _approval_lark_card_enabled()
    app_id_ready = bool(getattr(settings, "lark_app_id", None))
    app_secret_ready = bool(getattr(settings, "lark_app_secret", None))
    approval_code_ready = bool(getattr(settings, "approval_lark_approval_code", None))
    initiator_ready = bool(
        getattr(settings, "approval_lark_user_id", None)
        or getattr(settings, "approval_lark_open_id", None)
    )
    approver_node_ready = bool(getattr(settings, "approval_lark_approver_node_id", None))
    form_ready = bool(getattr(settings, "approval_lark_form_widget_ids", None))

    ready_for_card = bool(app_id_ready and app_secret_ready and card_enabled and configured_targets)
    ready_for_native = bool(
        app_id_ready and app_secret_ready and approval_code_ready and initiator_ready and form_ready
    )
    routing_ready = bool(
        ready_for_card or approver_node_ready or lark_status.approval_routing_ready
    )
    recommended_mode = "lark_card" if ready_for_card else ("lark" if ready_for_native else "mock")
    diagnostics = {
        "lark_runtime": lark_status.to_dict(),
        "card_enabled": card_enabled,
        "approver_id_type": str(
            getattr(settings, "approval_lark_approver_id_type", "user_id") or "user_id"
        ),
        "missing_for_card": []
        if ready_for_card
        else list(
            item
            for item in [
                None if app_id_ready else "lark_app_id",
                None if app_secret_ready else "lark_app_secret",
                None if card_enabled else "approval_lark_card_enabled",
                None if configured_targets else "approval_targets",
            ]
            if item
        ),
        "missing_for_native": []
        if ready_for_native
        else list(
            item
            for item in [
                None if app_id_ready else "lark_app_id",
                None if app_secret_ready else "lark_app_secret",
                None if approval_code_ready else "approval_lark_approval_code",
                None if initiator_ready else "approval_lark_user_id|approval_lark_open_id",
                None if form_ready else "approval_lark_form_widget_ids",
            ]
            if item
        ),
    }

    checks = [
        {
            "key": "lark_app_id",
            "label": "Lark App ID",
            "ready": app_id_ready,
            "required": True,
            "details": None,
        },
        {
            "key": "lark_app_secret",
            "label": "Lark App Secret",
            "ready": app_secret_ready,
            "required": True,
            "details": None,
        },
        {
            "key": "approval_lark_card_enabled",
            "label": "Approval Card Enabled",
            "ready": card_enabled,
            "required": False,
            "details": "启用后优先走卡片审批分发。",
        },
        {
            "key": "approval_targets",
            "label": "Approval Targets",
            "ready": bool(configured_targets),
            "required": True,
            "details": ", ".join(configured_targets) if configured_targets else None,
        },
        {
            "key": "approval_lark_approval_code",
            "label": "Native Approval Code",
            "ready": approval_code_ready,
            "required": False,
            "details": None,
        },
        {
            "key": "approval_lark_user_id_or_open_id",
            "label": "Approval Initiator",
            "ready": initiator_ready,
            "required": False,
            "details": None,
        },
        {
            "key": "approval_lark_form_widget_ids",
            "label": "Approval Form Widgets",
            "ready": form_ready,
            "required": False,
            "details": None,
        },
        {
            "key": "approval_lark_approver_node_id",
            "label": "Approval Routing Node",
            "ready": approver_node_ready,
            "required": False,
            "details": None,
        },
    ]
    return {
        "ready_for_card": ready_for_card,
        "ready_for_native": ready_for_native,
        "routing_ready": routing_ready,
        "recommended_mode": recommended_mode,
        "configured_targets": configured_targets,
        "diagnostics": diagnostics,
        "checks": checks,
    }


def enrich_approval_readiness_with_recent_activity(
    session: Session,
    readiness: dict[str, Any],
) -> dict[str, Any]:
    payload = dict(readiness)
    diagnostics = dict(payload.get("diagnostics") or {})
    if not hasattr(session, "scalar"):
        diagnostics["recent_activity"] = {
            "latest_task": None,
            "latest_card_task": None,
        }
        payload["diagnostics"] = diagnostics
        return payload

    latest_task = session.scalar(
        sa.select(ApprovalTask).order_by(ApprovalTask.created_at.desc()).limit(1)
    )
    latest_card_task = session.scalar(
        sa.select(ApprovalTask)
        .where(ApprovalTask.lark_approval_code.like("lark-card-approval-%"))
        .order_by(ApprovalTask.updated_at.desc(), ApprovalTask.created_at.desc())
        .limit(1)
    )

    def _task_snapshot(task: ApprovalTask | None) -> dict[str, Any] | None:
        if task is None:
            return None
        approval_card = (
            dict(task.response_payload.get("approval_card") or {})
            if isinstance(task.response_payload, dict)
            else {}
        )
        return {
            "approval_task_id": str(task.id),
            "event_id": str(task.event_id),
            "status": _event_value(task.status),
            "approval_mode": _resolve_approval_mode(task),
            "created_at": task.created_at.isoformat() if task.created_at is not None else None,
            "updated_at": task.updated_at.isoformat() if task.updated_at is not None else None,
            "approved_at": task.approved_at.isoformat() if task.approved_at is not None else None,
            "rejected_at": task.rejected_at.isoformat() if task.rejected_at is not None else None,
            "requested_to": list(task.requested_to or []),
            "card_send_count": int(approval_card.get("send_count", 0) or 0),
            "card_last_sent_at": approval_card.get("last_sent_at"),
            "card_response_refs": list(approval_card.get("response_refs") or []),
        }

    diagnostics["recent_activity"] = {
        "latest_task": _task_snapshot(latest_task),
        "latest_card_task": _task_snapshot(latest_card_task),
    }
    audit_ops = [
        "approvals.create",
        "approvals.resend_card",
        "approvals.process_pending",
        "ops.lark.probe",
    ]
    audit_summary: dict[str, Any] = {}
    for operation_type in audit_ops:
        summary = get_manual_operation_audit_summary(
            session,
            operation_type=operation_type,
            lookback_hours=24 * 14,
            top_n=3,
        )
        audit_summary[operation_type] = {
            "total_count": summary.total_count,
            "success_count": summary.success_count,
            "failed_count": summary.failed_count,
            "last_window_start": summary.window_start.isoformat(),
            "as_of": summary.as_of.isoformat(),
        }
    diagnostics["recent_manual_audits"] = audit_summary
    payload["diagnostics"] = diagnostics
    return payload


def _approval_card_receive_id_type(target_ids: list[str]) -> str:
    resolved_targets = approval_delivery_targets(target_ids)
    if resolved_targets:
        types = {target.receive_id_type for target in resolved_targets}
        if len(types) == 1:
            return resolved_targets[0].receive_id_type
        return "mixed"
    return str(getattr(get_settings(), "approval_lark_approver_id_type", "user_id") or "user_id")


def _approval_country_label(event: PolicyEvent) -> str:
    labels = [
        COUNTRY_NAMES_ZH.get(_event_value(country) or "", _event_value(country) or "")
        for country in (event.countries or [])
        if (_event_value(country) or "").strip()
    ]
    return ", ".join(labels) or "未识别"


def _approval_policy_type_label(policy_type: object) -> str:
    value = _event_value(policy_type) or ""
    return POLICY_TYPE_LABELS_ZH.get(value, value or "未识别")


def _approval_impact_label(impact_rating: object) -> str:
    value = _event_value(impact_rating) or ""
    return IMPACT_LABELS_ZH.get(value, value.upper() or "UNKNOWN")


def _approval_primary_source_title(event: PolicyEvent) -> str:
    key_values = event.key_values if isinstance(event.key_values, dict) else {}
    primary_sources = key_values.get("primary_sources")
    if not isinstance(primary_sources, list):
        return ""
    for item in primary_sources:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        title = re.sub(r"^(?:[A-Z]{2,10}\s*[/|:-]\s*)+", "", title).strip()
        title = re.sub(r"\s+\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}.*$", "", title).strip()
        return title.strip(" -–—:：.;,")
    return ""


def _normalize_approval_source_title(value: object) -> str:
    title = str(value or "").strip()
    if not title:
        return ""
    title = re.sub(r"^(?:[A-Z]{2,10}\s*[/|:-]\s*)+", "", title).strip()
    title = re.sub(r"\s+\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}.*$", "", title).strip()
    return title.strip(" -–—:：.;,")


def _approval_primary_source_reference(
    session: Session | None,
    event: PolicyEvent,
) -> tuple[str, str, str]:
    key_values = event.key_values if isinstance(event.key_values, dict) else {}
    primary_sources = key_values.get("primary_sources")
    fallback_title = ""
    fallback_link = ""
    fallback_published_at = ""
    if isinstance(primary_sources, list):
        for item in primary_sources:
            if not isinstance(item, dict):
                continue
            title = _normalize_approval_source_title(item.get("title"))
            link = str(item.get("url") or item.get("link") or "").strip()
            published_at = str(item.get("published_at") or "").strip()
            if title and not fallback_title:
                fallback_title = title
            if link and not fallback_link:
                fallback_link = link
            if published_at and not fallback_published_at:
                fallback_published_at = published_at
    if session is None or not hasattr(session, "execute"):
        inferred_fallback = resolve_publication_datetime(
            None,
            canonical_url=fallback_link,
            url=fallback_link,
        )
        return (
            fallback_title,
            fallback_link,
            fallback_published_at or (inferred_fallback.isoformat() if inferred_fallback else ""),
        )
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
        inferred_fallback = resolve_publication_datetime(
            None,
            canonical_url=fallback_link,
            url=fallback_link,
        )
        return (
            fallback_title,
            fallback_link,
            fallback_published_at or (inferred_fallback.isoformat() if inferred_fallback else ""),
        )
    title, canonical_url, url, published_at = row
    normalized_title = _normalize_approval_source_title(title) or fallback_title
    normalized_link = str(canonical_url or url or fallback_link or "").strip()
    normalized_published_at = resolve_publication_datetime(
        published_at,
        canonical_url=canonical_url,
        url=url,
    )
    if normalized_published_at is None and fallback_published_at:
        return normalized_title, normalized_link, fallback_published_at
    return (
        normalized_title,
        normalized_link,
        normalized_published_at.isoformat() if normalized_published_at is not None else "",
    )


def _format_approval_source_date(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return ""
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%d")
    utc_dt = dt.astimezone(UTC)
    if utc_dt.hour == 0 and utc_dt.minute == 0 and utc_dt.second == 0:
        return utc_dt.strftime("%Y-%m-%d")
    return utc_dt.strftime("%Y-%m-%d %H:%M UTC")


def _approval_source_markdown(
    source_title: str,
    source_link: str,
    source_published_at: str,
) -> str:
    normalized_title = str(source_title or "").strip()
    normalized_link = str(source_link or "").strip()
    normalized_date = _format_approval_source_date(source_published_at)
    lines: list[str] = []
    if normalized_title and normalized_link:
        lines.append(f"原文：[{normalized_title}]({normalized_link})")
    elif normalized_link:
        lines.append(f"原文：[查看原文]({normalized_link})")
    elif normalized_title:
        lines.append(f"原文：{normalized_title}")
    else:
        lines.append("原文：暂无来源")
    if normalized_date:
        lines.append(f"发布时间：{normalized_date}")
    return "\n".join(lines)


def _approval_contains_cjk(value: str | None) -> bool:
    return bool(value and _HAS_CJK_RE.search(value))


def _approval_translate_text_to_zh(
    text: str,
    *,
    policy_type: str,
    issuing_body: str,
) -> str:
    normalized = str(text or "").strip()
    if not normalized or _approval_contains_cjk(normalized):
        return normalized
    try:
        response = LLMClient().summarize_event_text_zh(
            {
                "question": "审批卡片摘要翻译",
                "text": normalized[:500],
                "policy_type": policy_type,
                "issuing_body": issuing_body,
                "language": "zh-CN",
            }
        )
        summary = str(response.get("summary_zh") or "").strip()
        return summary or normalized
    except Exception as exc:  # pragma: no cover
        logger.warning("approval.summary_translate_failed", error=str(exc))
        return normalized


def _approval_clean_summary_text(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    cleaned = raw
    for pattern in _APPROVAL_SUMMARY_NOISE_PATTERNS:
        cleaned = re.sub(pattern, "", cleaned, count=1)
    clauses = [
        clause.strip(" ：:；;，,。")
        for clause in re.split(r"[；;]", cleaned)
        if clause.strip(" ：:；;，,。")
    ]
    filtered = [
        clause
        for clause in clauses
        if not clause.startswith("主要发布/牵头机构为")
        and not clause.startswith("Tier-1 影响评级为")
        and not clause.startswith("关键词包括")
        and not clause.startswith("识别到的生效日期为")
        and not clause.startswith("此事件属于")
    ]
    return "；".join(filtered).strip(" ：:；;，,。")


def _approval_display_summary(event: PolicyEvent, *, allow_llm: bool = True) -> str:
    cleaned_summary = _approval_clean_summary_text(event.summary_zh)
    if cleaned_summary:
        return cleaned_summary + "。"

    primary_title = _approval_primary_source_title(event)
    issuing_body = str(event.issuing_body or "").strip() or "相关监管机构"
    policy_type_label = _approval_policy_type_label(event.policy_type)
    country_label = _approval_country_label(event)
    if primary_title:
        if allow_llm:
            translated_summary = _approval_translate_text_to_zh(
                f"{issuing_body}: {primary_title}",
                policy_type=policy_type_label,
                issuing_body=issuing_body,
            ).strip()
            if translated_summary and _approval_contains_cjk(translated_summary):
                return translated_summary.rstrip("。") + "。"
        return (
            f"{issuing_body} 发布《{primary_title}》相关动态，"
            f"当前系统识别为{policy_type_label}，建议审批前复核原文。"
        )
    return f"{country_label}{issuing_body}发布{policy_type_label}相关动态，建议审批前复核原文。"


def _approval_action_value(
    approval_task: ApprovalTask,
    event: PolicyEvent,
    *,
    status_value: str,
    decision: str,
) -> dict[str, str]:
    return {
        "action": LARK_CARD_APPROVAL_ACTION,
        "approval_task_id": str(approval_task.id),
        "event_id": str(event.id),
        "status": status_value,
        "decision": decision,
    }


def _approval_decision_label(decision: str, approval_status: ApprovalStatus | str | None) -> str:
    normalized_decision = str(decision or "").strip()
    if normalized_decision == "approved":
        return "已通过"
    if normalized_decision == "review_needed":
        return "需要复核"
    if normalized_decision == "rejected":
        return "已拒绝"
    normalized_status = _event_value(approval_status) or ""
    if normalized_status == ApprovalStatus.APPROVED.value:
        return "已通过"
    if normalized_status == ApprovalStatus.REJECTED.value:
        return "已拒绝"
    return "已处理"


def _extract_existing_card_decision(approval_task: ApprovalTask) -> str:
    payload = approval_task.response_payload
    if isinstance(payload, dict):
        action_payload = payload.get("card_action")
        if isinstance(action_payload, dict):
            decision = action_payload.get("decision")
            if isinstance(decision, str) and decision.strip():
                return decision.strip()
    status_value = _event_value(approval_task.status) or ""
    if status_value == ApprovalStatus.APPROVED.value:
        return "approved"
    if status_value == ApprovalStatus.REJECTED.value:
        return "rejected"
    return "processed"


def _build_lark_card_approval_expired_card(
    approval_task: ApprovalTask,
    event: PolicyEvent,
    notification: Notification | None,
    *,
    expired_at: datetime | None,
    expire_after_hours: int,
    source_title: str = "",
    source_link: str = "",
    source_published_at: str = "",
    allow_llm: bool = True,
) -> dict[str, Any]:
    impact_rating = _approval_impact_label(event.impact_rating)
    policy_type = _approval_policy_type_label(event.policy_type)
    countries = _approval_country_label(event)
    summary = _approval_display_summary(event, allow_llm=allow_llm)
    expired_time_text = (
        expired_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        if isinstance(expired_at, datetime)
        else "时间不详"
    )
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "政策事件审批已过期",
            },
            "template": "orange",
        },
        "elements": [
            {
                "tag": "markdown",
                "content": (
                    f"**事件摘要**\n{summary}\n\n"
                    f"国家/地区：{countries}｜事件类型：{policy_type}｜影响评级：{impact_rating}\n"
                    f"审批状态：已过期"
                ),
            },
            {
                "tag": "note",
                "elements": [
                    {
                        "tag": "plain_text",
                        "content": (
                            f"该审批已于 {expired_time_text} 自动过期，"
                            f"超过 {max(1, expire_after_hours)} 小时无人处理。"
                        ),
                    },
                    {
                        "tag": "plain_text",
                        "content": "如需继续处理，请重新发起审批。",
                    },
                ],
            },
            {
                "tag": "markdown",
                "content": _approval_source_markdown(
                    source_title, source_link, source_published_at
                ),
            },
        ],
    }


def _build_lark_card_approval_result_card(
    approval_task: ApprovalTask,
    event: PolicyEvent,
    notification: Notification | None,
    *,
    decision: str,
    operator: str,
    processed_at: datetime | None,
    source_title: str = "",
    source_link: str = "",
    source_published_at: str = "",
    duplicate: bool = False,
    allow_llm: bool = True,
) -> dict[str, Any]:
    impact_rating = _approval_impact_label(event.impact_rating)
    policy_type = _approval_policy_type_label(event.policy_type)
    countries = _approval_country_label(event)
    summary = _approval_display_summary(event, allow_llm=allow_llm)
    decision_label = _approval_decision_label(decision, approval_task.status)
    processed_time_text = (
        processed_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        if isinstance(processed_at, datetime)
        else "时间不详"
    )
    status_line = (
        f"审批结果：{decision_label}｜处理人：{operator or '未知'}｜处理时间：{processed_time_text}"
    )
    note_line = "该审批卡片已锁定，不可重复操作。"
    if duplicate:
        note_line = "该审批已处理完成，当前卡片仅展示最终结果。"
    template = "green" if decision == "approved" else "red"
    if decision == "review_needed":
        template = "orange"
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "政策事件审批结果",
            },
            "template": template,
        },
        "elements": [
            {
                "tag": "markdown",
                "content": (
                    f"**事件摘要**\n{summary}\n\n"
                    f"国家/地区：{countries}｜事件类型：{policy_type}｜影响评级：{impact_rating}\n"
                    f"审批状态：{decision_label}"
                ),
            },
            {
                "tag": "note",
                "elements": [
                    {"tag": "plain_text", "content": status_line},
                    {"tag": "plain_text", "content": note_line},
                ],
            },
            {
                "tag": "markdown",
                "content": _approval_source_markdown(
                    source_title, source_link, source_published_at
                ),
            },
        ],
    }


def _build_lark_card_approval_card(
    approval_task: ApprovalTask,
    event: PolicyEvent,
    notification: Notification | None,
    *,
    source_title: str = "",
    source_link: str = "",
    source_published_at: str = "",
    allow_llm: bool = True,
) -> dict[str, Any]:
    impact_rating = _approval_impact_label(event.impact_rating)
    policy_type = _approval_policy_type_label(event.policy_type)
    countries = _approval_country_label(event)
    summary = _approval_display_summary(event, allow_llm=allow_llm)
    validation_status = None
    if isinstance(event.validation_result, dict):
        validation_status = event.validation_result.get("status")
    template = _approval_card_template(event)
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "政策事件审批",
            },
            "template": template,
        },
        "elements": [
            {
                "tag": "markdown",
                "content": (
                    f"**事件摘要**\n{summary}\n\n"
                    f"国家/地区：{countries}｜事件类型：{policy_type}｜影响评级：{impact_rating}\n"
                    f"校验状态：{validation_status or 'unknown'}"
                ),
            },
            {
                "tag": "markdown",
                "content": _approval_source_markdown(
                    source_title, source_link, source_published_at
                ),
            },
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "通过"},
                        "type": "primary",
                        "value": _approval_action_value(
                            approval_task,
                            event,
                            status_value=ApprovalStatus.APPROVED.value,
                            decision="approved",
                        ),
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "拒绝"},
                        "type": "danger",
                        "value": _approval_action_value(
                            approval_task,
                            event,
                            status_value=ApprovalStatus.REJECTED.value,
                            decision="rejected",
                        ),
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "需要复核"},
                        "type": "default",
                        "value": _approval_action_value(
                            approval_task,
                            event,
                            status_value=ApprovalStatus.REJECTED.value,
                            decision="review_needed",
                        ),
                    },
                ],
            },
        ],
    }


def _deliver_lark_card(
    *,
    targets: list[str],
    card: dict[str, Any],
) -> tuple[str, list[str], list[dict[str, str | None]]]:
    resolved_targets = approval_delivery_targets(targets)
    delivered_targets = deliver_lark_card_to_targets(
        card=card,
        targets=resolved_targets,
        client=LarkClient(),
    )
    receive_id_type = _approval_card_receive_id_type(targets)
    response_refs = [
        str(item.get("message_id") or item.get("target_id") or "")
        for item in delivered_targets
        if str(item.get("message_id") or item.get("target_id") or "").strip()
    ]
    return receive_id_type, response_refs, delivered_targets


def _deliver_lark_card_approval(
    session: Session,
    approval_task: ApprovalTask,
    event: PolicyEvent,
    notification: Notification | None,
    *,
    targets: list[str],
) -> tuple[str, list[str], list[dict[str, str | None]]]:
    source_title, source_link, source_published_at = _approval_primary_source_reference(
        session,
        event,
    )
    card = _build_lark_card_approval_card(
        approval_task,
        event,
        notification,
        source_title=source_title,
        source_link=source_link,
        source_published_at=source_published_at,
        allow_llm=True,
    )
    return _deliver_lark_card(targets=targets, card=card)


def _merge_approval_card_delivery_payload(
    current_payload: dict[str, Any] | None,
    *,
    receive_id_type: str,
    target_ids: list[str],
    response_refs: list[str],
    delivered_targets: list[dict[str, str | None]] | None = None,
    sent_at: datetime,
) -> dict[str, Any]:
    payload = dict(current_payload or {}) if isinstance(current_payload, dict) else {}
    existing_card_payload = payload.get("approval_card")
    card_payload = dict(existing_card_payload) if isinstance(existing_card_payload, dict) else {}
    try:
        previous_send_count = max(0, int(card_payload.get("send_count", 0) or 0))
    except (TypeError, ValueError):
        previous_send_count = 0
    sent_at_value = sent_at.isoformat()
    payload["approval_card"] = {
        **card_payload,
        "delivery_mode": "lark_card",
        "receive_id_type": receive_id_type,
        "target_ids": list(target_ids),
        "target_receivers": [
            {
                "target_id": str(item.get("target_id") or ""),
                "receive_id_type": str(item.get("receive_id_type") or ""),
                "message_id": str(item.get("message_id") or ""),
            }
            for item in list(delivered_targets or [])
            if str(item.get("target_id") or "").strip()
        ],
        "response_refs": list(response_refs),
        "sent_at": str(card_payload.get("sent_at") or sent_at_value),
        "last_sent_at": sent_at_value,
        "send_count": previous_send_count + 1,
    }
    return payload


def _build_approval_record(
    approval_task: ApprovalTask,
    *,
    event_summary_zh: str | None,
    impact_rating,
    event_current_state,
) -> ApprovalRecord:
    return ApprovalRecord(
        approval_task_id=approval_task.id,
        event_id=approval_task.event_id,
        notification_id=approval_task.notification_id,
        lark_approval_code=approval_task.lark_approval_code,
        approval_mode=_resolve_approval_mode(approval_task),
        requested_to=list(approval_task.requested_to or []),
        status=approval_task.status,
        event_summary_zh=event_summary_zh,
        impact_rating=_event_value(impact_rating),
        event_current_state=_event_value(event_current_state),
        approved_by=approval_task.approved_by,
        approved_at=approval_task.approved_at,
        rejected_by=approval_task.rejected_by,
        rejected_at=approval_task.rejected_at,
        response_payload=dict(approval_task.response_payload or {}),
        created_at=approval_task.created_at,
        updated_at=approval_task.updated_at,
    )


def _apply_approval_filters(
    stmt,
    *,
    window_start: datetime | None = None,
    as_of: datetime | None = None,
    event_id: UUID | None = None,
    notification_id: UUID | None = None,
    status: ApprovalStatus | str | None = None,
    impact_rating: str | None = None,
    current_state: str | None = None,
    approval_mode: str | None = None,
    requested_to: str | None = None,
    operator: str | None = None,
):
    if window_start is not None and as_of is not None:
        stmt = stmt.where(ApprovalTask.updated_at >= window_start).where(
            ApprovalTask.updated_at <= as_of
        )
    if event_id is not None:
        stmt = stmt.where(ApprovalTask.event_id == event_id)
    if notification_id is not None:
        stmt = stmt.where(ApprovalTask.notification_id == notification_id)
    if status is not None:
        stmt = stmt.where(ApprovalTask.status == status)
    if impact_rating is not None:
        stmt = stmt.where(PolicyEvent.impact_rating == impact_rating)
    if current_state is not None:
        stmt = stmt.where(PolicyEvent.current_state == current_state)
    if approval_mode is not None:
        stmt = stmt.where(_approval_mode_expr() == approval_mode)
    if requested_to is not None:
        stmt = stmt.where(ApprovalTask.requested_to.contains([requested_to]))
    if operator is not None:
        stmt = stmt.where(
            sa.or_(
                ApprovalTask.approved_by == operator,
                ApprovalTask.rejected_by == operator,
            )
        )
    return stmt


def list_approval_records(
    session: Session,
    *,
    limit: int = 20,
    offset: int = 0,
    event_id: UUID | None = None,
    notification_id: UUID | None = None,
    status: ApprovalStatus | str | None = None,
    impact_rating: str | None = None,
    current_state: str | None = None,
    approval_mode: str | None = None,
    requested_to: str | None = None,
    operator: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
) -> list[ApprovalRecord]:
    sort_columns = {
        "created_at": ApprovalTask.created_at,
        "updated_at": ApprovalTask.updated_at,
        "approved_at": ApprovalTask.approved_at,
        "rejected_at": ApprovalTask.rejected_at,
        "summary_zh": sa.func.lower(PolicyEvent.summary_zh),
    }
    sort_column = sort_columns.get(sort_by, ApprovalTask.created_at)
    order_clause = (
        sa.nulls_last(sort_column.asc())
        if sort_order == "asc"
        else sa.nulls_last(sort_column.desc())
    )
    stmt = (
        sa.select(
            ApprovalTask,
            PolicyEvent.summary_zh,
            PolicyEvent.impact_rating,
            PolicyEvent.current_state,
        )
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id)
        .order_by(order_clause, ApprovalTask.created_at.desc())
        .offset(max(0, offset))
        .limit(max(1, limit))
    )
    stmt = _apply_approval_filters(
        stmt,
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    rows = session.execute(stmt).all()
    return [
        _build_approval_record(
            approval_task,
            event_summary_zh=event_summary_zh,
            impact_rating=row_impact_rating,
            event_current_state=row_current_state,
        )
        for approval_task, event_summary_zh, row_impact_rating, row_current_state in rows
    ]


def count_approval_records(
    session: Session,
    *,
    event_id: UUID | None = None,
    notification_id: UUID | None = None,
    status: ApprovalStatus | str | None = None,
    impact_rating: str | None = None,
    current_state: str | None = None,
    approval_mode: str | None = None,
    requested_to: str | None = None,
    operator: str | None = None,
) -> int:
    stmt = _apply_approval_filters(
        sa.select(sa.func.count(ApprovalTask.id))
        .select_from(ApprovalTask)
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id),
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    row = session.execute(stmt).one()
    return int(row[0] or 0)


def get_approval_history_summary(
    session: Session,
    *,
    lookback_hours: int = 24,
    top_n: int = 10,
    as_of: datetime | None = None,
    event_id: UUID | None = None,
    notification_id: UUID | None = None,
    status: ApprovalStatus | str | None = None,
    impact_rating: str | None = None,
    current_state: str | None = None,
    approval_mode: str | None = None,
    requested_to: str | None = None,
    operator: str | None = None,
) -> ApprovalHistorySummary:
    as_of = as_of or datetime.now(UTC)
    window_start = as_of - timedelta(hours=max(1, lookback_hours))
    top_n = max(1, top_n)

    total_stmt = _apply_approval_filters(
        sa.select(
            sa.func.count(ApprovalTask.id),
            sa.func.sum(sa.case((ApprovalTask.status == ApprovalStatus.PENDING, 1), else_=0)),
            sa.func.sum(sa.case((ApprovalTask.status == ApprovalStatus.APPROVED, 1), else_=0)),
            sa.func.sum(sa.case((ApprovalTask.status == ApprovalStatus.REJECTED, 1), else_=0)),
            sa.func.sum(sa.case((ApprovalTask.status == ApprovalStatus.EXPIRED, 1), else_=0)),
            sa.func.sum(sa.case((ApprovalTask.status == ApprovalStatus.CANCELLED, 1), else_=0)),
            sa.func.count(sa.distinct(ApprovalTask.event_id)),
        )
        .select_from(ApprovalTask)
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id),
        window_start=window_start,
        as_of=as_of,
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    total_row = session.execute(total_stmt).one()

    status_stmt = _apply_approval_filters(
        sa.select(ApprovalTask.status, sa.func.count(ApprovalTask.id))
        .select_from(ApprovalTask)
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id)
        .group_by(ApprovalTask.status),
        window_start=window_start,
        as_of=as_of,
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    status_rows = session.execute(status_stmt).all()

    approval_mode_expr = _approval_mode_expr()
    mode_stmt = _apply_approval_filters(
        sa.select(approval_mode_expr.label("approval_mode"), sa.func.count(ApprovalTask.id))
        .select_from(ApprovalTask)
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id)
        .group_by(approval_mode_expr),
        window_start=window_start,
        as_of=as_of,
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    mode_rows = session.execute(mode_stmt).all()

    impact_stmt = _apply_approval_filters(
        sa.select(PolicyEvent.impact_rating, sa.func.count(ApprovalTask.id))
        .select_from(ApprovalTask)
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id)
        .group_by(PolicyEvent.impact_rating),
        window_start=window_start,
        as_of=as_of,
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    impact_rows = session.execute(impact_stmt).all()

    operator_stmt = _apply_approval_filters(
        sa.select(_approval_operator_expr().label("operator"), sa.func.count(ApprovalTask.id))
        .select_from(ApprovalTask)
        .join(PolicyEvent, PolicyEvent.id == ApprovalTask.event_id)
        .where(_approval_operator_expr().is_not(None))
        .group_by(_approval_operator_expr()),
        window_start=window_start,
        as_of=as_of,
        event_id=event_id,
        notification_id=notification_id,
        status=status,
        impact_rating=impact_rating,
        current_state=current_state,
        approval_mode=approval_mode,
        requested_to=requested_to,
        operator=operator,
    )
    operator_rows = session.execute(operator_stmt).all()

    by_status = sorted(
        (
            ApprovalStatusSummary(
                status=_event_value(row_status) or "unknown",
                count=int(count or 0),
            )
            for row_status, count in status_rows
        ),
        key=lambda item: (-item.count, item.status),
    )[:top_n]
    by_approval_mode = sorted(
        (
            ApprovalModeSummary(
                approval_mode=str(row_approval_mode),
                count=int(count or 0),
            )
            for row_approval_mode, count in mode_rows
        ),
        key=lambda item: (-item.count, item.approval_mode),
    )[:top_n]
    by_impact_rating = sorted(
        (
            ApprovalImpactSummary(
                impact_rating=_event_value(row_impact_rating) or "unknown",
                count=int(count or 0),
            )
            for row_impact_rating, count in impact_rows
        ),
        key=lambda item: (-item.count, item.impact_rating),
    )[:top_n]
    by_operator = sorted(
        (
            ApprovalOperatorSummary(
                operator=str(row_operator),
                count=int(count or 0),
            )
            for row_operator, count in operator_rows
        ),
        key=lambda item: (-item.count, item.operator),
    )[:top_n]

    return ApprovalHistorySummary(
        lookback_hours=max(1, lookback_hours),
        window_start=window_start,
        as_of=as_of,
        approval_summary=ApprovalSummary(
            total_count=int(total_row[0] or 0),
            pending_count=int(total_row[1] or 0),
            approved_count=int(total_row[2] or 0),
            rejected_count=int(total_row[3] or 0),
            expired_count=int(total_row[4] or 0),
            cancelled_count=int(total_row[5] or 0),
            unique_event_count=int(total_row[6] or 0),
        ),
        by_status=by_status,
        by_approval_mode=by_approval_mode,
        by_impact_rating=by_impact_rating,
        by_operator=by_operator,
    )


def _deliver_approval_expire_notice(
    session: Session,
    approval_task: ApprovalTask,
    *,
    event: PolicyEvent | None,
    expire_at: datetime,
    expire_after_hours: int,
) -> tuple[str, list[str], list[str]]:
    target_ids = _approval_targets(approval_task, event=event)
    approval_task.requested_to = list(target_ids)
    if not _approval_has_lark_config() or event is None:
        return (
            "mock",
            target_ids,
            [f"mock-expired-{approval_task.id}-{index + 1}" for index, _ in enumerate(target_ids)],
        )
    notification = (
        session.get(Notification, approval_task.notification_id)
        if approval_task.notification_id is not None
        else None
    )
    source_title, source_link, source_published_at = _approval_primary_source_reference(
        session, event
    )
    card = _build_lark_card_approval_expired_card(
        approval_task,
        event,
        notification,
        expired_at=expire_at,
        expire_after_hours=expire_after_hours,
        source_title=source_title,
        source_link=source_link,
        source_published_at=source_published_at,
    )
    _, response_refs, _delivered_targets = _deliver_lark_card(targets=target_ids, card=card)
    return "lark_card", target_ids, response_refs


def process_pending_approval_tasks(
    session: Session,
    *,
    as_of: datetime | None = None,
    limit: int | None = None,
) -> ApprovalOpsProcessResult:
    effective_as_of = as_of or datetime.now(UTC)
    expire_after_hours = _approval_expire_after_hours()
    reminder_after_hours = _approval_reminder_after_hours()
    reminder_interval_hours = _approval_reminder_interval_hours()
    approval_tasks = list_pending_approval_tasks_for_ops(
        session,
        as_of=effective_as_of,
        limit=limit,
    )

    processed_count = 0
    expired_count = 0
    reminded_count = 0
    failed_count = 0
    skipped_count = 0

    for approval_task in approval_tasks:
        if _coerce_approval_status(approval_task.status) != ApprovalStatus.PENDING:
            skipped_count += 1
            continue

        expire_at = _approval_expire_at(
            approval_task,
            expire_after_hours=expire_after_hours,
        )
        event = session.get(PolicyEvent, approval_task.event_id)
        if effective_as_of >= expire_at:
            _mark_approval_expired(
                session,
                approval_task,
                as_of=effective_as_of,
                expire_after_hours=expire_after_hours,
            )
            try:
                delivery_mode, target_ids, response_refs = _deliver_approval_expire_notice(
                    session,
                    approval_task,
                    event=event,
                    expire_at=expire_at,
                    expire_after_hours=expire_after_hours,
                )
            except Exception as exc:
                logger.warning(
                    "approval.expire_notice_delivery_failed",
                    approval_task_id=str(approval_task.id),
                    event_id=str(approval_task.event_id),
                    error=str(exc),
                )
                approval_task.response_payload = _merge_approval_ops_payload(
                    approval_task.response_payload,
                    ops_updates={
                        "last_expire_notice_failed_at": effective_as_of.isoformat(),
                        "last_expire_notice_error": str(exc),
                    },
                )
            else:
                _record_approval_expire_notice(
                    approval_task,
                    as_of=effective_as_of,
                    delivery_mode=delivery_mode,
                    target_ids=target_ids,
                    response_refs=response_refs,
                )
            session.commit()
            processed_count += 1
            expired_count += 1
            continue

        if not _approval_reminder_due(
            approval_task,
            as_of=effective_as_of,
            expire_after_hours=expire_after_hours,
            reminder_after_hours=reminder_after_hours,
            reminder_interval_hours=reminder_interval_hours,
        ):
            skipped_count += 1
            continue

        reminder_count = _approval_reminder_count(approval_task) + 1
        try:
            delivery_mode, target_ids, response_refs = _deliver_approval_reminder(
                session,
                approval_task,
                event=event,
                reminder_count=reminder_count,
                expire_at=expire_at,
            )
        except Exception as exc:
            if hasattr(session, "rollback"):
                session.rollback()
            logger.warning(
                "approval.reminder_delivery_failed",
                approval_task_id=str(approval_task.id),
                event_id=str(approval_task.event_id),
                error=str(exc),
            )
            failed_count += 1
            continue

        _record_approval_reminder(
            session,
            approval_task,
            as_of=effective_as_of,
            reminder_count=reminder_count,
            reminder_after_hours=reminder_after_hours,
            reminder_interval_hours=reminder_interval_hours,
            expire_at=expire_at,
            delivery_mode=delivery_mode,
            target_ids=target_ids,
            response_refs=response_refs,
        )
        session.commit()
        processed_count += 1
        reminded_count += 1

    return ApprovalOpsProcessResult(
        scanned_count=len(approval_tasks),
        processed_count=processed_count,
        expired_count=expired_count,
        reminded_count=reminded_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
        as_of=effective_as_of,
    )


def _extract_lark_verification_token(payload: dict[str, Any]) -> str | None:
    header = payload.get("header")
    if isinstance(header, dict) and header.get("token") is not None:
        return str(header.get("token"))
    if payload.get("token") is not None:
        return str(payload.get("token"))
    return None


def _is_lark_url_verification(payload: dict[str, Any]) -> bool:
    return str(payload.get("type") or "") == "url_verification" and isinstance(
        payload.get("challenge"), str
    )


def _load_callback_json(raw_body: bytes) -> dict[str, Any]:
    import json

    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approval callback body must be valid JSON",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approval callback body must be a JSON object",
        )
    return payload


def try_parse_manual_approval_callback(raw_body: bytes) -> ApprovalCallback | None:
    payload = _load_callback_json(raw_body)
    if any(key in payload for key in ("event", "encrypt", "challenge", "header")):
        return None
    if "status" not in payload or "operator" not in payload:
        return None
    try:
        return ApprovalCallback.model_validate(payload)
    except Exception:
        return None


def _verify_lark_callback_token(payload: dict[str, Any]) -> None:
    configured_token = getattr(get_settings(), "lark_verification_token", None)
    if not configured_token:
        return
    if _extract_lark_verification_token(payload) != configured_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Lark verification token",
        )


def parse_lark_approval_callback_envelope(
    *,
    raw_body: bytes,
    headers: dict[str, str],
) -> ApprovalCallbackEnvelope:
    from policy_insight.integrations.lark import decrypt_event_payload, verify_event_signature

    payload = _load_callback_json(raw_body)
    encrypt_key = getattr(get_settings(), "lark_encrypt_key", None)

    if isinstance(payload.get("encrypt"), str):
        if not encrypt_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Lark encrypt key is not configured",
            )
        payload = decrypt_event_payload(payload["encrypt"], encrypt_key=encrypt_key)

    if _is_lark_url_verification(payload):
        _verify_lark_callback_token(payload)
        return ApprovalCallbackEnvelope(
            payload=payload,
            is_url_verification=True,
            challenge=str(payload["challenge"]),
        )

    if encrypt_key:
        timestamp = headers.get("x-lark-request-timestamp")
        nonce = headers.get("x-lark-request-nonce")
        signature = headers.get("x-lark-signature")
        if not timestamp or not nonce or not signature:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Lark signature headers",
            )
        if not verify_event_signature(
            timestamp=timestamp,
            nonce=nonce,
            encrypt_key=encrypt_key,
            body=raw_body,
            signature=signature,
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Lark callback signature",
            )

    _verify_lark_callback_token(payload)
    return ApprovalCallbackEnvelope(payload=payload)


def _map_lark_approval_status(value: str | None) -> ApprovalStatus | None:
    mapping = {
        "PENDING": ApprovalStatus.PENDING,
        "APPROVED": ApprovalStatus.APPROVED,
        "REJECTED": ApprovalStatus.REJECTED,
        "EXPIRED": ApprovalStatus.EXPIRED,
        "CANCELED": ApprovalStatus.CANCELLED,
        "DELETED": ApprovalStatus.CANCELLED,
        "REVERTED": ApprovalStatus.CANCELLED,
    }
    return mapping.get(str(value or "").upper())


def _merge_callback_payload(
    current_payload: dict[str, Any] | None,
    *,
    payload: dict[str, Any],
    callback_source: str,
) -> dict[str, Any]:
    return {
        **(current_payload or {}),
        "callback_source": callback_source,
        "lark_event": payload,
        "received_at": datetime.now(UTC).isoformat(),
    }


def sync_lark_approval_callback(
    session: Session,
    approval_task_id: UUID,
    *,
    payload: dict[str, Any],
) -> ApprovalTask:
    approval_task = get_approval_task(session, approval_task_id)
    event = payload.get("event")
    if not isinstance(event, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lark callback event payload is missing",
        )
    if str(event.get("type") or "") != LARK_APPROVAL_EVENT_TYPE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported Lark approval callback event type",
        )

    callback_uuid = event.get("uuid")
    if callback_uuid is not None and str(callback_uuid) != str(approval_task.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval callback task ID mismatch",
        )

    callback_instance_code = event.get("instance_code")
    if (
        approval_task.lark_approval_code is not None
        and callback_instance_code is not None
        and str(callback_instance_code) != str(approval_task.lark_approval_code)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval callback instance code mismatch",
        )

    mapped_status = _map_lark_approval_status(
        event.get("status") if event.get("status") is not None else None
    )
    if mapped_status is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported Lark approval status",
        )

    current_status = _coerce_approval_status(approval_task.status)
    if current_status == mapped_status:
        approval_task.response_payload = _merge_callback_payload(
            approval_task.response_payload,
            payload=payload,
            callback_source=LARK_CALLBACK_OPERATOR,
        )
        approval_task.updated_at = datetime.now(UTC)
        session.add(approval_task)
        session.commit()
        return approval_task

    if mapped_status in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
        return apply_approval_callback(
            session,
            approval_task_id,
            ApprovalCallback(
                status=mapped_status,
                operator=LARK_CALLBACK_OPERATOR,
                response_payload={"lark_event": payload},
            ),
        )

    approval_task.status = mapped_status
    approval_task.response_payload = _merge_callback_payload(
        approval_task.response_payload,
        payload=payload,
        callback_source=LARK_CALLBACK_OPERATOR,
    )
    approval_task.updated_at = datetime.now(UTC)
    session.add(approval_task)
    session.flush()
    enqueue_outbox_event(
        session,
        aggregate_type="approval_task",
        aggregate_id=approval_task.id,
        event_name=APPROVAL_DECIDED,
        payload={
            "approval_task_id": str(approval_task.id),
            "event_id": str(approval_task.event_id),
            "status": mapped_status.value,
            "operator": LARK_CALLBACK_OPERATOR,
        },
        idempotency_key=f"approval:{approval_task.id}:{APPROVAL_DECIDED}:{mapped_status.value}",
    )
    enqueue_bitable_sync_request(
        session,
        event_id=approval_task.event_id,
        trigger_event_name=APPROVAL_DECIDED,
        trigger_idempotency_suffix=f"{approval_task.id}:{mapped_status.value}",
        payload={
            "approval_task_id": str(approval_task.id),
            "status": mapped_status.value,
        },
    )
    session.commit()
    return approval_task


def _extract_lark_event_type(payload: dict[str, Any]) -> str:
    header = payload.get("header")
    if isinstance(header, dict) and header.get("event_type") is not None:
        return str(header.get("event_type"))
    event = payload.get("event")
    if isinstance(event, dict) and event.get("type") is not None:
        return str(event.get("type"))
    return str(payload.get("type") or "")


def _card_action_payload(payload: dict[str, Any]) -> dict[str, Any]:
    event = payload.get("event")
    if isinstance(event, dict):
        action = event.get("action")
        if isinstance(action, dict):
            return dict(action.get("value") or {}) if isinstance(action.get("value"), dict) else {}
    action = payload.get("action")
    if isinstance(action, dict):
        return dict(action.get("value") or {}) if isinstance(action.get("value"), dict) else {}
    return {}


def is_lark_approval_card_action(payload: dict[str, Any]) -> bool:
    event_type = _extract_lark_event_type(payload)
    if event_type and event_type not in {LARK_CARD_ACTION_EVENT_TYPE, "card_callback"}:
        return False
    action_value = _card_action_payload(payload)
    return action_value.get("action") == LARK_CARD_APPROVAL_ACTION


def _card_action_operator(payload: dict[str, Any]) -> str:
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


def _card_action_context(payload: dict[str, Any]) -> dict[str, Any]:
    event = payload.get("event")
    if isinstance(event, dict) and isinstance(event.get("context"), dict):
        return dict(event.get("context") or {})
    return {}


def _record_approval_card_action_audit(
    session: Session,
    *,
    approval_task: ApprovalTask,
    operator: str,
    result_status: str,
    action_value: dict[str, Any],
    payload: dict[str, Any],
    outcome_status: str,
    decision: str | None = None,
    approval_status: str | None = None,
    processed_by: str | None = None,
    duplicate: bool = False,
) -> None:
    context = _card_action_context(payload)
    payload_snapshot = {
        "event_type": _extract_lark_event_type(payload),
        "approval_task_id": str(approval_task.id),
        "event_id": str(approval_task.event_id),
        "operator": operator,
        "action_value": dict(action_value or {}),
        "context": context,
        "raw_payload": payload,
    }
    result_summary = {
        "outcome_status": outcome_status,
        "approval_status": approval_status,
        "decision": decision,
        "processed_by": processed_by,
        "duplicate": duplicate,
        "open_message_id": context.get("open_message_id"),
        "open_chat_id": context.get("open_chat_id"),
    }
    record_manual_operation(
        session,
        operation_type="approvals.card_action",
        operator_id=operator or LARK_CARD_CALLBACK_OPERATOR,
        auth_mode="lark_card_callback",
        resource_type="approval_task",
        resource_id=approval_task.id,
        result_status=result_status,
        payload_snapshot=payload_snapshot,
        result_summary=result_summary,
    )


def _commit_approval_card_action_audit(
    session: Session,
    *,
    approval_task: ApprovalTask,
    operator: str,
    result_status: str,
    action_value: dict[str, Any],
    payload: dict[str, Any],
    outcome_status: str,
    decision: str | None = None,
    approval_status: str | None = None,
    processed_by: str | None = None,
    duplicate: bool = False,
) -> None:
    context = _card_action_context(payload)
    try:
        _record_approval_card_action_audit(
            session,
            approval_task=approval_task,
            operator=operator,
            result_status=result_status,
            action_value=action_value,
            payload=payload,
            outcome_status=outcome_status,
            decision=decision,
            approval_status=approval_status,
            processed_by=processed_by,
            duplicate=duplicate,
        )
        session.commit()
    except Exception as exc:  # pragma: no cover
        session.rollback()
        logger.exception(
            "approval.card_action.audit_failed",
            approval_task_id=str(approval_task.id),
            event_id=str(approval_task.event_id),
            operator=operator,
            outcome_status=outcome_status,
            result_status=result_status,
            duplicate=duplicate,
            open_message_id=context.get("open_message_id"),
            error=str(exc),
        )
        return
    logger.info(
        "approval.card_action.audit_recorded",
        approval_task_id=str(approval_task.id),
        event_id=str(approval_task.event_id),
        operator=operator,
        outcome_status=outcome_status,
        result_status=result_status,
        approval_status=approval_status,
        decision=decision,
        processed_by=processed_by,
        duplicate=duplicate,
        open_message_id=context.get("open_message_id"),
    )


def _record_approval_callback_audit(
    session: Session,
    *,
    approval_task: ApprovalTask,
    payload: ApprovalCallback,
    audit_payload_snapshot: dict[str, Any],
    audit_result_status: str | None,
    approval_status: str,
) -> None:
    response_payload = (
        dict(payload.response_payload or {}) if isinstance(payload.response_payload, dict) else {}
    )
    card_action = (
        dict(response_payload.get("card_action") or {})
        if isinstance(response_payload.get("card_action"), dict)
        else {}
    )
    context = (
        dict(card_action.get("context") or {})
        if isinstance(card_action.get("context"), dict)
        else {}
    )
    decision = card_action.get("decision")
    audit_kwargs = {
        "operation_type": "approvals.card_action",
        "operator_id": payload.operator or LARK_CARD_CALLBACK_OPERATOR,
        "auth_mode": "lark_card_callback",
        "resource_type": "approval_task",
        "resource_id": approval_task.id,
        "result_status": audit_result_status or "succeeded",
        "payload_snapshot": audit_payload_snapshot,
        "result_summary": {
            "outcome_status": "approval_decided",
            "approval_status": approval_status,
            "decision": decision,
            "processed_by": payload.operator,
            "duplicate": False,
            "open_message_id": context.get("open_message_id"),
            "open_chat_id": context.get("open_chat_id"),
        },
    }
    begin_nested = getattr(session, "begin_nested", None)
    try:
        if callable(begin_nested):
            with begin_nested():
                record_manual_operation(session, **audit_kwargs)
        else:
            record_manual_operation(session, **audit_kwargs)
    except Exception as exc:  # pragma: no cover
        logger.exception(
            "approval.card_action.audit_failed",
            approval_task_id=str(approval_task.id),
            event_id=str(approval_task.event_id),
            operator=payload.operator,
            outcome_status="approval_decided",
            result_status=audit_kwargs["result_status"],
            duplicate=False,
            open_message_id=context.get("open_message_id"),
            error=str(exc),
        )
        return
    logger.info(
        "approval.card_action.audit_recorded",
        approval_task_id=str(approval_task.id),
        event_id=str(approval_task.event_id),
        operator=payload.operator,
        outcome_status="approval_decided",
        result_status=audit_kwargs["result_status"],
        approval_status=approval_status,
        decision=decision,
        processed_by=payload.operator,
        duplicate=False,
        open_message_id=context.get("open_message_id"),
    )


def _coerce_card_action_status(value: object) -> ApprovalStatus:
    try:
        mapped = ApprovalStatus(str(value))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported approval card action status",
        ) from exc
    if mapped not in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approval card action status must be approved or rejected",
        )
    return mapped


def apply_lark_approval_card_action(
    session: Session,
    *,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if not is_lark_approval_card_action(payload):
        logger.info(
            "approval.card_action.ignored",
            event_type=_extract_lark_event_type(payload),
            reason="unsupported_card_action",
        )
        record_approval_card_action(
            outcome_status="ignored",
            decision="unsupported_card_action",
        )
        return {"status": "ignored", "reason": "unsupported_card_action"}

    action_value = _card_action_payload(payload)
    approval_task_id = action_value.get("approval_task_id")
    logger.info(
        "approval.card_action.received",
        event_type=_extract_lark_event_type(payload),
        approval_task_id=str(approval_task_id) if approval_task_id is not None else None,
        event_id=str(action_value.get("event_id"))
        if action_value.get("event_id") is not None
        else None,
        decision=str(action_value.get("decision") or ""),
        requested_status=str(action_value.get("status") or ""),
        operator=_card_action_operator(payload),
        context=_card_action_context(payload),
    )
    if approval_task_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approval card action is missing approval_task_id",
        )
    try:
        task_uuid = UUID(str(approval_task_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approval card action has invalid approval_task_id",
        ) from exc

    approval_task = get_approval_task(session, task_uuid)
    action_event_id = action_value.get("event_id")
    if action_event_id is not None and str(action_event_id) != str(approval_task.event_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval card action event ID mismatch",
        )

    event = session.get(PolicyEvent, approval_task.event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    notification = (
        session.get(Notification, approval_task.notification_id)
        if approval_task.notification_id is not None
        else None
    )
    operator = _card_action_operator(payload)
    current_status = _coerce_approval_status(approval_task.status)
    if current_status in TERMINAL_APPROVAL_STATUSES:
        existing_decision = _extract_existing_card_decision(approval_task)
        source_title, source_link, source_published_at = _approval_primary_source_reference(
            session,
            event,
        )
        processed_at = (
            approval_task.approved_at or approval_task.rejected_at or approval_task.updated_at
        )
        outcome_status = (
            "approval_expired"
            if current_status == ApprovalStatus.EXPIRED
            else "approval_already_decided"
        )
        result_card = _build_lark_card_approval_result_card(
            approval_task,
            event,
            notification,
            decision=existing_decision,
            operator=(approval_task.approved_by or approval_task.rejected_by or operator),
            processed_at=processed_at,
            source_title=source_title,
            source_link=source_link,
            source_published_at=source_published_at,
            duplicate=True,
            allow_llm=False,
        )
        if current_status == ApprovalStatus.EXPIRED:
            expired_at = (
                _parse_iso_datetime(
                    _approval_ops_metadata(approval_task.response_payload).get("expired_at")
                )
                or processed_at
            )
            result_card = _build_lark_card_approval_expired_card(
                approval_task,
                event,
                notification,
                expired_at=expired_at,
                expire_after_hours=_approval_expire_after_hours(),
                source_title=source_title,
                source_link=source_link,
                source_published_at=source_published_at,
                allow_llm=False,
            )
        logger.info(
            "approval.card_action.terminal",
            approval_task_id=str(approval_task.id),
            event_id=str(approval_task.event_id),
            current_status=_event_value(approval_task.status),
            outcome_status=outcome_status,
            existing_decision=existing_decision,
            operator=operator,
            processed_by=approval_task.approved_by or approval_task.rejected_by,
        )
        _commit_approval_card_action_audit(
            session,
            approval_task=approval_task,
            operator=operator,
            result_status="duplicate",
            action_value=action_value,
            payload=payload,
            outcome_status=outcome_status,
            decision=existing_decision,
            approval_status=_event_value(approval_task.status),
            processed_by=approval_task.approved_by or approval_task.rejected_by,
            duplicate=True,
        )
        record_approval_card_action(
            outcome_status=outcome_status,
            decision=existing_decision,
        )
        return {
            "status": outcome_status,
            "approval_task_id": str(approval_task.id),
            "event_id": str(approval_task.event_id),
            "approval_status": _event_value(approval_task.status),
            "decision": existing_decision,
            "operator": operator,
            "processed_by": approval_task.approved_by or approval_task.rejected_by,
            "processed_at": (
                processed_at.isoformat() if isinstance(processed_at, datetime) else None
            ),
            "result_card": result_card,
        }

    mapped_status = _coerce_card_action_status(action_value.get("status"))
    decision = str(action_value.get("decision") or mapped_status.value)
    comment = "需要复核" if decision == "review_needed" else None
    if decision == "rejected" and comment is None:
        comment = "卡片审批拒绝"
    if decision == "approved":
        comment = "卡片审批通过"

    audit_payload_snapshot = {
        "event_type": _extract_lark_event_type(payload),
        "approval_task_id": str(approval_task.id),
        "event_id": str(approval_task.event_id),
        "operator": operator,
        "action_value": dict(action_value or {}),
        "context": _card_action_context(payload),
        "raw_payload": payload,
    }
    updated = apply_approval_callback(
        session,
        task_uuid,
        ApprovalCallback(
            status=mapped_status,
            operator=operator,
            comment=comment,
            response_payload={
                "card_action": {
                    "decision": decision,
                    "value": action_value,
                    "context": _card_action_context(payload),
                    "event_type": _extract_lark_event_type(payload),
                }
            },
        ),
        audit_payload_snapshot=audit_payload_snapshot,
        audit_result_status="succeeded",
    )
    processed_at = updated.approved_at or updated.rejected_at or updated.updated_at
    source_title, source_link, source_published_at = _approval_primary_source_reference(
        session, event
    )
    outcome = {
        "status": "approval_decided",
        "approval_task_id": str(updated.id),
        "event_id": str(updated.event_id),
        "approval_status": _event_value(updated.status),
        "decision": decision,
        "operator": operator,
        "processed_by": updated.approved_by or updated.rejected_by,
        "processed_at": processed_at.isoformat() if isinstance(processed_at, datetime) else None,
        "result_card": _build_lark_card_approval_result_card(
            updated,
            event,
            notification,
            decision=decision,
            operator=(updated.approved_by or updated.rejected_by or operator),
            processed_at=processed_at,
            source_title=source_title,
            source_link=source_link,
            source_published_at=source_published_at,
            allow_llm=False,
        ),
    }
    logger.info(
        "approval.card_action.decided",
        approval_task_id=str(updated.id),
        event_id=str(updated.event_id),
        approval_status=_event_value(updated.status),
        decision=decision,
        operator=operator,
        processed_by=updated.approved_by or updated.rejected_by,
        processed_at=outcome["processed_at"],
    )
    record_approval_card_action(
        outcome_status="approval_decided",
        decision=decision,
    )
    return outcome


def build_lark_approval_card_action_response(outcome: dict[str, Any]) -> dict[str, Any]:
    status_value = str(outcome.get("status") or "")
    response: dict[str, Any] = {}
    result_card = outcome.get("result_card")
    if isinstance(result_card, dict):
        response["card"] = {"type": "raw", "data": result_card}
    if status_value == "approval_decided":
        decision = str(outcome.get("decision") or "")
        if decision == "approved":
            content = "审批已通过，卡片已锁定"
        elif decision == "review_needed":
            content = "已标记为需要复核，卡片已锁定"
        else:
            content = "审批已拒绝，卡片已锁定"
        response["toast"] = {"type": "success", "content": content}
        return response
    if status_value == "approval_expired":
        response["toast"] = {
            "type": "warning",
            "content": "审批已过期，请重新发起审批",
        }
        return response
    if status_value == "approval_already_decided":
        decision_label = _approval_decision_label(
            str(outcome.get("decision") or ""),
            str(outcome.get("approval_status") or ""),
        )
        processed_by = str(outcome.get("processed_by") or "其他审批人")
        response["toast"] = {
            "type": "warning",
            "content": f"该审批已处理：{decision_label}（处理人：{processed_by}）",
        }
        return response
    fallback_response = {"toast": {"type": "warning", "content": "未处理该卡片操作"}}
    logger.warning(
        "approval.card_action.response_fallback",
        status=status_value,
        outcome=outcome,
    )
    return fallback_response


def request_event_approval(
    session: Session,
    event_id: UUID,
    *,
    requested_to: list[str] | None = None,
    notification_id: UUID | None = None,
) -> ApprovalRequestResult:
    event = session.get(PolicyEvent, event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    if not approval_required_for_event(event):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Approval is only required for disputed or review-needed events",
        )
    if (
        hasattr(event.current_state, "value")
        and event.current_state.value not in {EventState.NOTIFIED.value, EventState.CONFIRMED.value}
    ) or (
        not hasattr(event.current_state, "value")
        and str(event.current_state) not in {EventState.NOTIFIED.value, EventState.CONFIRMED.value}
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval can only be requested after notification",
        )

    latest_approval = get_latest_approval_for_event(session, event.id)
    if (
        latest_approval is not None
        and _coerce_approval_status(latest_approval.status) not in TERMINAL_APPROVAL_STATUSES
    ):
        latest_status = _coerce_approval_status(latest_approval.status)
        return ApprovalRequestResult(
            approval_task_id=str(latest_approval.id),
            event_id=str(event.id),
            notification_id=str(latest_approval.notification_id)
            if latest_approval.notification_id is not None
            else None,
            status=(
                latest_status.value if latest_status is not None else str(latest_approval.status)
            ),
            approval_mode="existing",
            target_count=len(latest_approval.requested_to or []),
            created=False,
        )

    notification = None
    if notification_id is not None:
        notification = session.get(Notification, notification_id)
    elif latest_approval is not None and latest_approval.notification_id is not None:
        notification = session.get(Notification, latest_approval.notification_id)
    else:
        notification = session.scalar(
            sa.select(Notification)
            .where(Notification.event_id == event.id)
            .order_by(Notification.created_at.desc())
            .limit(1)
        )

    configured_targets = _configured_approval_targets(event)
    targets = [
        str(target).strip()
        for target in (requested_to or configured_targets)
        if isinstance(target, str) and str(target).strip()
    ]
    if not targets:
        targets = ["compliance-manager"]

    now = datetime.now(UTC)
    approval_task = ApprovalTask(
        id=uuid4(),
        event_id=event.id,
        notification_id=notification.id if notification is not None else None,
        requested_to=targets,
        status=ApprovalStatus.PENDING,
        response_payload={"request": _build_approval_payload(event, notification)},
        created_at=now,
        updated_at=now,
    )
    session.add(approval_task)
    session.flush()

    approval_mode = "mock"
    card_delivery_failed = False
    settings = get_settings()
    has_lark_credentials = bool(
        getattr(settings, "lark_app_id", None) and getattr(settings, "lark_app_secret", None)
    )
    card_enabled = _approval_lark_card_enabled()
    if has_lark_credentials and card_enabled:
        try:
            receive_id_type, response_refs, delivered_targets = _deliver_lark_card_approval(
                session,
                approval_task,
                event,
                notification,
                targets=targets,
            )
            approval_task.lark_approval_code = _build_lark_card_approval_code(approval_task)
            approval_task.response_payload = _merge_approval_card_delivery_payload(
                approval_task.response_payload,
                receive_id_type=receive_id_type,
                target_ids=targets,
                response_refs=response_refs,
                delivered_targets=delivered_targets,
                sent_at=now,
            )
            approval_mode = "lark_card"
        except LarkAPIError as exc:
            logger.warning(
                "approval.lark_card_request_failed",
                event_id=str(event.id),
                approval_task_id=str(approval_task.id),
                error=str(exc),
                category=exc.category,
                code=exc.code,
                status_code=exc.status_code,
            )
            card_delivery_failed = True
        except Exception as exc:  # pragma: no cover
            logger.warning(
                "approval.lark_card_request_failed",
                event_id=str(event.id),
                approval_task_id=str(approval_task.id),
                error=str(exc),
            )
            card_delivery_failed = True
        else:
            card_delivery_failed = False

    if card_delivery_failed:
        approval_mode = "pending_delivery"
        approval_task.response_payload = _merge_approval_ops_payload(
            approval_task.response_payload,
            ops_updates={
                "delivery_state": "pending_delivery",
                "last_delivery_error": "lark_card_request_failed",
                "pending_delivery_since": now.isoformat(),
            },
        )

    if approval_mode == "mock":
        lark_payload, missing_lark_fields = _build_lark_approval_request(
            approval_task,
            event,
            notification,
            targets=targets,
        )
        if has_lark_credentials and lark_payload is not None:
            try:
                response = LarkClient().create_approval(lark_payload)
                if isinstance(response, dict):
                    approval_task.lark_approval_code = (
                        response.get("approval_code")
                        or response.get("instance_code")
                        or response.get("approval_id")
                    )
                approval_mode = "lark"
            except LarkAPIError as exc:
                logger.warning(
                    "approval.lark_request_failed",
                    event_id=str(event.id),
                    approval_task_id=str(approval_task.id),
                    error=str(exc),
                    category=exc.category,
                    code=exc.code,
                    status_code=exc.status_code,
                )
            except Exception as exc:  # pragma: no cover
                logger.warning(
                    "approval.lark_request_failed",
                    event_id=str(event.id),
                    approval_task_id=str(approval_task.id),
                    error=str(exc),
                )
        elif has_lark_credentials and missing_lark_fields:
            logger.info(
                "approval.lark_config_incomplete_fallback",
                event_id=str(event.id),
                approval_task_id=str(approval_task.id),
                missing_fields=missing_lark_fields,
            )

    if approval_mode == "pending_delivery":
        approval_task.lark_approval_code = None
    elif approval_task.lark_approval_code is None:
        approval_task.lark_approval_code = _build_lark_approval_code(approval_task)

    session.add(approval_task)
    session.flush()

    enqueue_outbox_event(
        session,
        aggregate_type="approval_task",
        aggregate_id=approval_task.id,
        event_name=APPROVAL_REQUESTED,
        payload={
            "approval_task_id": str(approval_task.id),
            "event_id": str(event.id),
            "notification_id": str(notification.id) if notification is not None else None,
            "requested_to": targets,
            "approval_mode": approval_mode,
        },
        idempotency_key=f"approval:{approval_task.id}:{APPROVAL_REQUESTED}",
    )
    session.commit()

    return ApprovalRequestResult(
        approval_task_id=str(approval_task.id),
        event_id=str(event.id),
        notification_id=str(notification.id) if notification is not None else None,
        status=ApprovalStatus.PENDING.value,
        approval_mode=approval_mode,
        target_count=len(targets),
        created=True,
    )


def redeliver_lark_card_approval(
    session: Session,
    approval_task_id: UUID,
    *,
    requested_to: list[str] | None = None,
) -> ApprovalTask:
    approval_task = get_approval_task(session, approval_task_id)
    current_status = _coerce_approval_status(approval_task.status)
    if current_status in TERMINAL_APPROVAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval task is already completed",
        )
    if not _approval_has_lark_config():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lark app credentials are not configured",
        )
    if not _approval_lark_card_enabled():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lark card approval is disabled",
        )

    event = session.get(PolicyEvent, approval_task.event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    notification = (
        session.get(Notification, approval_task.notification_id)
        if approval_task.notification_id is not None
        else None
    )
    existing_targets = _approval_targets(approval_task, event=event)
    targets = [
        str(target).strip()
        for target in (requested_to or existing_targets)
        if isinstance(target, str) and str(target).strip()
    ]
    if not targets:
        targets = ["compliance-manager"]

    try:
        receive_id_type, response_refs, delivered_targets = _deliver_lark_card_approval(
            session,
            approval_task,
            event,
            notification,
            targets=targets,
        )
    except LarkAPIError as exc:
        logger.warning(
            "approval.lark_card_redelivery_failed",
            event_id=str(event.id),
            approval_task_id=str(approval_task.id),
            error=str(exc),
            category=exc.category,
            code=exc.code,
            status_code=exc.status_code,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send Lark approval card",
        ) from exc

    now = datetime.now(UTC)
    approval_task.requested_to = targets
    approval_task.lark_approval_code = _build_lark_card_approval_code(approval_task)
    approval_task.updated_at = now
    approval_task.response_payload = _merge_approval_card_delivery_payload(
        approval_task.response_payload,
        receive_id_type=receive_id_type,
        target_ids=targets,
        response_refs=response_refs,
        delivered_targets=delivered_targets,
        sent_at=now,
    )
    session.add(approval_task)
    session.flush()
    session.commit()
    return approval_task


def apply_approval_callback(
    session: Session,
    approval_task_id: UUID,
    payload: ApprovalCallback,
    *,
    audit_payload_snapshot: dict[str, Any] | None = None,
    audit_result_status: str | None = None,
) -> ApprovalTask:
    started_at = time.perf_counter()
    checkpoints: dict[str, int] = {}

    def _mark(step: str) -> None:
        checkpoints[step] = int((time.perf_counter() - started_at) * 1000)

    approval_task = get_approval_task(session, approval_task_id)
    _mark("task_loaded")
    current_status = _coerce_approval_status(approval_task.status)
    if current_status in TERMINAL_APPROVAL_STATUSES:
        logger.info(
            "approval.callback.latency",
            approval_task_id=str(approval_task.id),
            event_id=str(approval_task.event_id),
            final_status=_event_value(approval_task.status),
            early_return="terminal",
            checkpoints=checkpoints,
            total_ms=int((time.perf_counter() - started_at) * 1000),
        )
        return approval_task

    event = session.get(PolicyEvent, approval_task.event_id)
    _mark("event_loaded")
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    new_status = payload.status
    if new_status not in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Callback status must be approved or rejected",
        )

    now = datetime.now(UTC)
    approval_task.status = new_status
    existing_response_payload = (
        dict(approval_task.response_payload or {})
        if isinstance(approval_task.response_payload, dict)
        else {}
    )
    approval_task.response_payload = {
        **existing_response_payload,
        **(payload.response_payload or {}),
        "operator": payload.operator,
        "comment": payload.comment,
        "updated_at": now.isoformat(),
    }
    approval_task.updated_at = now
    _mark("task_mutated")

    if new_status == ApprovalStatus.APPROVED:
        approval_task.approved_by = payload.operator
        approval_task.approved_at = now
        approval_task.rejected_by = None
        approval_task.rejected_at = None

        previous_state = (
            event.current_state.value
            if hasattr(event.current_state, "value")
            else str(event.current_state)
        )
        event.current_state = EventState.CONFIRMED
        session.add(event)
        session.flush()
        if previous_state != EventState.CONFIRMED.value:
            record_state_transition(
                session,
                entity_type=EntityType.EVENT,
                entity_id=event.id,
                from_state=previous_state,
                to_state=EventState.CONFIRMED.value,
                triggered_by="approval_callback",
                reason="Approval granted",
                metadata={
                    "approval_task_id": str(approval_task.id),
                    "approved_by": payload.operator,
                },
            )
        _mark("state_transition_recorded")

        _mark("notification_updated")

    elif new_status == ApprovalStatus.REJECTED:
        approval_task.rejected_by = payload.operator
        approval_task.rejected_at = now
        approval_task.approved_by = None
        approval_task.approved_at = None
        _mark("status_specific_updates")

    session.add(approval_task)
    session.flush()
    _mark("task_flushed")
    enqueue_outbox_event(
        session,
        aggregate_type="approval_task",
        aggregate_id=approval_task.id,
        event_name=APPROVAL_DECIDED,
        payload={
            "approval_task_id": str(approval_task.id),
            "event_id": str(event.id),
            "status": new_status.value,
            "operator": payload.operator,
        },
        idempotency_key=f"approval:{approval_task.id}:{APPROVAL_DECIDED}:{new_status.value}",
    )
    _mark("outbox_enqueued")
    enqueue_bitable_sync_request(
        session,
        event_id=event.id,
        trigger_event_name=APPROVAL_DECIDED,
        trigger_idempotency_suffix=f"{approval_task.id}:{new_status.value}",
        payload={
            "approval_task_id": str(approval_task.id),
            "status": new_status.value,
        },
    )
    _mark("bitable_sync_enqueued")
    if audit_payload_snapshot is not None:
        _record_approval_callback_audit(
            session,
            approval_task=approval_task,
            payload=payload,
            audit_payload_snapshot=audit_payload_snapshot,
            audit_result_status=audit_result_status,
            approval_status=new_status.value,
        )
        _mark("audit_recorded")
    session.commit()
    _mark("committed")
    logger.info(
        "approval.callback.latency",
        approval_task_id=str(approval_task.id),
        event_id=str(approval_task.event_id),
        requested_status=new_status.value,
        operator=payload.operator,
        checkpoints=checkpoints,
        total_ms=int((time.perf_counter() - started_at) * 1000),
    )
    return approval_task


def maybe_request_approval_after_notification(
    session: Session,
    event: PolicyEvent,
    notification: Notification | None,
) -> ApprovalRequestResult | None:
    if not approval_required_for_event(event):
        return None
    return request_event_approval(
        session,
        event.id,
        notification_id=notification.id if notification is not None else None,
    )
