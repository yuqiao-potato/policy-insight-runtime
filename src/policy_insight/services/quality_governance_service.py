from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.domain.enums import EventState, ImpactRating, NotificationType
from policy_insight.models.event import PolicyEvent
from policy_insight.services.notification_service import (
    _receipt_target_ids,
    _resolve_group_targets,
    _resolve_targets,
)
from policy_insight.services.review_service import get_review_workbench


@dataclass(slots=True)
class NotificationSeverityPolicy:
    impact_rating: str
    delivery_mode: str
    group_target_count: int
    configured_user_target_count: int
    receipt_required: bool
    receipt_target_count: int
    group_targets: list[str] = field(default_factory=list)
    configured_user_targets: list[str] = field(default_factory=list)
    receipt_targets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class NotificationPolicySnapshot:
    ready_for_strong_notification: bool
    receipt_required_ratings: list[str]
    stale_first_ingest_suppress_days: int
    escalation_conflict_topics: list[str]
    severity_policies: list[NotificationSeverityPolicy] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready_for_strong_notification": self.ready_for_strong_notification,
            "receipt_required_ratings": list(self.receipt_required_ratings),
            "stale_first_ingest_suppress_days": self.stale_first_ingest_suppress_days,
            "escalation_conflict_topics": list(self.escalation_conflict_topics),
            "severity_policies": [item.to_dict() for item in self.severity_policies],
        }


@dataclass(slots=True)
class QualityGovernanceIssue:
    key: str
    severity: str
    count: int
    summary: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class QualityGovernanceSnapshot:
    as_of: datetime
    active_event_count: int
    review_queue_total: int
    review_over_72h_count: int
    needs_reanalysis_count: int
    knowledge_conflict_count: int
    degraded_processing_count: int
    single_source_high_impact_count: int
    historical_suppressed_count: int
    recent_soft_deleted_count: int
    issue_counts: dict[str, int]
    notification_policy: NotificationPolicySnapshot
    issues: list[QualityGovernanceIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.astimezone(UTC).isoformat(),
            "active_event_count": self.active_event_count,
            "review_queue_total": self.review_queue_total,
            "review_over_72h_count": self.review_over_72h_count,
            "needs_reanalysis_count": self.needs_reanalysis_count,
            "knowledge_conflict_count": self.knowledge_conflict_count,
            "degraded_processing_count": self.degraded_processing_count,
            "single_source_high_impact_count": self.single_source_high_impact_count,
            "historical_suppressed_count": self.historical_suppressed_count,
            "recent_soft_deleted_count": self.recent_soft_deleted_count,
            "issue_counts": dict(self.issue_counts),
            "notification_policy": self.notification_policy.to_dict(),
            "issues": [item.to_dict() for item in self.issues],
        }


def _state_value(value: EventState | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _impact_value(value: ImpactRating | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _validation_payload(event: PolicyEvent) -> dict[str, Any]:
    if isinstance(event.validation_result, dict):
        return dict(event.validation_result)
    return {}


def _validation_warnings(event: PolicyEvent) -> list[str]:
    warnings = _validation_payload(event).get("warnings")
    if not isinstance(warnings, list):
        return []
    return [str(item).strip() for item in warnings if str(item).strip()]


def _has_review_reason(event: PolicyEvent, reason: str) -> bool:
    review_reasons = _validation_payload(event).get("review_reasons")
    if not isinstance(review_reasons, list):
        return False
    return reason in {str(item).strip() for item in review_reasons if str(item).strip()}


def _list_policy_events(session: Session) -> list[PolicyEvent]:
    stmt = sa.select(PolicyEvent).order_by(
        PolicyEvent.updated_at.desc(),
        PolicyEvent.created_at.desc(),
    )
    return list(session.scalars(stmt).all())


def _event_for_rating(rating: ImpactRating) -> PolicyEvent:
    return PolicyEvent(
        countries=[],
        impact_rating=rating,
    )


def _notification_delivery_mode(
    *,
    group_target_count: int,
    receipt_required: bool,
    receipt_target_count: int,
) -> str:
    if group_target_count > 0 and receipt_required and receipt_target_count > 0:
        return "group_and_dm_receipt"
    if group_target_count > 0 and receipt_required:
        return "group_only_receipt_gap"
    if group_target_count > 0:
        return "group_only"
    if receipt_required and receipt_target_count > 0:
        return "dm_receipt_only"
    if receipt_required:
        return "unconfigured_receipt_gap"
    return "unconfigured"


def _build_notification_policy_snapshot() -> NotificationPolicySnapshot:
    settings = get_settings()
    receipt_required_ratings = [
        str(item).strip().lower()
        for item in list(getattr(settings, "notification_receipt_required_ratings", []) or [])
        if str(item).strip()
    ]

    severity_policies: list[NotificationSeverityPolicy] = []
    ready_for_strong_notification = True
    for rating in (
        ImpactRating.LOW,
        ImpactRating.MEDIUM,
        ImpactRating.HIGH,
        ImpactRating.CRITICAL,
    ):
        event = _event_for_rating(rating)
        configured_targets = _resolve_targets(event, NotificationType.NEW)
        configured_user_targets = [
            target_id for target_id in configured_targets if not str(target_id).startswith("oc_")
        ]
        group_targets = _resolve_group_targets(event, NotificationType.NEW)
        receipt_targets = _receipt_target_ids(event, NotificationType.NEW)
        receipt_required = rating.value.lower() in receipt_required_ratings
        if receipt_required and not receipt_targets:
            ready_for_strong_notification = False
        if rating == ImpactRating.CRITICAL and not group_targets:
            ready_for_strong_notification = False
        severity_policies.append(
            NotificationSeverityPolicy(
                impact_rating=rating.value,
                delivery_mode=_notification_delivery_mode(
                    group_target_count=len(group_targets),
                    receipt_required=receipt_required,
                    receipt_target_count=len(receipt_targets),
                ),
                group_target_count=len(group_targets),
                configured_user_target_count=len(configured_user_targets),
                receipt_required=receipt_required,
                receipt_target_count=len(receipt_targets),
                group_targets=list(group_targets),
                configured_user_targets=configured_user_targets,
                receipt_targets=list(receipt_targets),
            )
        )

    return NotificationPolicySnapshot(
        ready_for_strong_notification=ready_for_strong_notification,
        receipt_required_ratings=receipt_required_ratings,
        stale_first_ingest_suppress_days=max(
            1,
            int(getattr(settings, "notification_stale_first_ingest_suppress_days", 30) or 30),
        ),
        escalation_conflict_topics=["*.tax_rate", "*.effective_date"],
        severity_policies=severity_policies,
    )


def _issue_counts(issues: list[QualityGovernanceIssue]) -> dict[str, int]:
    counts = {"info": 0, "warning": 0, "error": 0}
    for item in issues:
        if item.severity not in counts:
            counts[item.severity] = 0
        counts[item.severity] += 1
    return counts


def build_quality_governance_snapshot(
    session: Session,
    *,
    soft_delete_lookback_days: int = 7,
) -> QualityGovernanceSnapshot:
    as_of = datetime.now(UTC)
    events = _list_policy_events(session)
    active_events = [event for event in events if event.deleted_at is None]

    review_workbench = get_review_workbench(session, limit=5, as_of=as_of)
    review_over_72h_count = 0
    for bucket in review_workbench.summary.stale_buckets:
        if bucket.bucket == "over_72h":
            review_over_72h_count = int(bucket.count)
            break

    knowledge_conflict_count = sum(1 for event in active_events if bool(event.knowledge_conflict))
    degraded_processing_count = sum(1 for event in active_events if bool(event.degraded_processing))
    single_source_high_impact_count = sum(
        1 for event in active_events if "single_source_high_impact" in _validation_warnings(event)
    )
    historical_suppressed_count = sum(
        1
        for event in active_events
        if _has_review_reason(event, "historical_first_ingest_notification_suppressed")
        or _has_review_reason(event, "historical_cross_year_notification_suppressed")
    )
    needs_reanalysis_count = sum(
        1
        for event in active_events
        if _state_value(event.current_state) == EventState.NEEDS_REANALYSIS.value
    )

    soft_delete_cutoff = as_of - timedelta(days=max(1, soft_delete_lookback_days))
    recent_soft_deleted_count = sum(
        1
        for event in events
        if event.deleted_at is not None
        and (
            event.deleted_at.astimezone(UTC)
            if event.deleted_at.tzinfo is not None
            else event.deleted_at.replace(tzinfo=UTC)
        )
        >= soft_delete_cutoff
    )

    notification_policy = _build_notification_policy_snapshot()
    issues: list[QualityGovernanceIssue] = []

    if review_over_72h_count:
        issues.append(
            QualityGovernanceIssue(
                key="review_backlog_over_72h",
                severity="warning",
                count=review_over_72h_count,
                summary="复核队列存在超过72小时未处理积压。",
                details={"review_queue_total": review_workbench.summary.total_count},
            )
        )
    if knowledge_conflict_count:
        issues.append(
            QualityGovernanceIssue(
                key="knowledge_conflicts_open",
                severity="warning",
                count=knowledge_conflict_count,
                summary="仍有知识库冲突事件待人工确认。",
            )
        )
    if degraded_processing_count:
        issues.append(
            QualityGovernanceIssue(
                key="degraded_processing_open",
                severity="warning",
                count=degraded_processing_count,
                summary="存在降级处理事件，建议补官方原文或重新分析。",
            )
        )
    if single_source_high_impact_count:
        issues.append(
            QualityGovernanceIssue(
                key="single_source_high_impact_open",
                severity="warning",
                count=single_source_high_impact_count,
                summary="存在高影响单源事件，建议人工二次确认。",
            )
        )
    if historical_suppressed_count:
        issues.append(
            QualityGovernanceIssue(
                key="historical_first_ingest_pending_review",
                severity="info",
                count=historical_suppressed_count,
                summary="存在被抑制的历史首次入库事件，待人工复核是否需要补发。",
            )
        )
    if recent_soft_deleted_count:
        issues.append(
            QualityGovernanceIssue(
                key="recent_soft_deleted_events",
                severity="info",
                count=recent_soft_deleted_count,
                summary="近期开启了历史脏数据清理，存在软删除记录。",
                details={"lookback_days": max(1, soft_delete_lookback_days)},
            )
        )

    for policy in notification_policy.severity_policies:
        if (
            policy.impact_rating in notification_policy.receipt_required_ratings
            and not policy.receipt_target_count
        ):
            issues.append(
                QualityGovernanceIssue(
                    key=f"receipt_targets_missing_for_{policy.impact_rating}",
                    severity="error",
                    count=1,
                    summary=f"{policy.impact_rating} 等级要求回执，但未配置可回执私聊目标。",
                    details={"delivery_mode": policy.delivery_mode},
                )
            )
        if policy.impact_rating == ImpactRating.CRITICAL.value and not policy.group_target_count:
            issues.append(
                QualityGovernanceIssue(
                    key="critical_group_targets_missing",
                    severity="error",
                    count=1,
                    summary="严重等级通知未配置群目标，无法满足群内强提醒。",
                )
            )
        if (
            policy.impact_rating in {ImpactRating.LOW.value, ImpactRating.MEDIUM.value}
            and not policy.group_target_count
        ):
            issues.append(
                QualityGovernanceIssue(
                    key=f"group_targets_missing_for_{policy.impact_rating}",
                    severity="warning",
                    count=1,
                    summary=f"{policy.impact_rating} 等级简报未配置群目标。",
                )
            )

    return QualityGovernanceSnapshot(
        as_of=as_of,
        active_event_count=len(active_events),
        review_queue_total=review_workbench.summary.total_count,
        review_over_72h_count=review_over_72h_count,
        needs_reanalysis_count=needs_reanalysis_count,
        knowledge_conflict_count=knowledge_conflict_count,
        degraded_processing_count=degraded_processing_count,
        single_source_high_impact_count=single_source_high_impact_count,
        historical_suppressed_count=historical_suppressed_count,
        recent_soft_deleted_count=recent_soft_deleted_count,
        issue_counts=_issue_counts(issues),
        notification_policy=notification_policy,
        issues=issues,
    )


__all__ = ["build_quality_governance_snapshot"]
