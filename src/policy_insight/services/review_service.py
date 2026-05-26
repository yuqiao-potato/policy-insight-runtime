from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.domain.enums import (
    CountryCode,
    EntityType,
    EventState,
    FeedbackType,
    ImpactRating,
)
from policy_insight.domain.events import POLICY_EVENT_REVIEW_DECIDED
from policy_insight.models.event import PolicyEvent
from policy_insight.models.ops import UserFeedback
from policy_insight.schemas.review import (
    ReviewDecisionAction,
    ReviewDecisionCreate,
    ReviewDecisionRead,
    ReviewEventDetailRead,
    ReviewEventListItem,
)
from policy_insight.schemas.state_transition import StateTransitionRead
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.event_service import get_event, list_event_transitions
from policy_insight.services.manual_audit_service import record_manual_operation
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.state_transition_service import record_state_transition

REVIEW_QUEUE_STATES = {
    EventState.VALIDATION_FAILED.value,
    EventState.NEEDS_REANALYSIS.value,
    EventState.ERROR.value,
}


@dataclass(slots=True)
class ReviewReasonSummary:
    reason: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReviewStateSummary:
    current_state: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReviewValidationStatusSummary:
    validation_status: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReviewCountrySummary:
    country: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReviewImpactSummary:
    impact_rating: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReviewStaleBucketSummary:
    bucket: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ReviewQueueSummary:
    total_count: int
    knowledge_conflict_count: int
    by_reason: list[ReviewReasonSummary]
    by_state: list[ReviewStateSummary]
    by_validation_status: list[ReviewValidationStatusSummary]
    by_country: list[ReviewCountrySummary]
    by_impact_rating: list[ReviewImpactSummary]
    stale_buckets: list[ReviewStaleBucketSummary]

    def to_dict(self) -> dict[str, object]:
        return {
            "total_count": self.total_count,
            "knowledge_conflict_count": self.knowledge_conflict_count,
            "by_reason": [item.to_dict() for item in self.by_reason],
            "by_state": [item.to_dict() for item in self.by_state],
            "by_validation_status": [item.to_dict() for item in self.by_validation_status],
            "by_country": [item.to_dict() for item in self.by_country],
            "by_impact_rating": [item.to_dict() for item in self.by_impact_rating],
            "stale_buckets": [item.to_dict() for item in self.stale_buckets],
        }


@dataclass(slots=True)
class ReviewWorkbench:
    summary: ReviewQueueSummary
    priority_items: list[ReviewEventListItem]
    stale_items: list[ReviewEventListItem]
    risk_items: list[ReviewEventListItem]
    generated_at: datetime

    def to_dict(self) -> dict[str, object]:
        return {
            "summary": self.summary.to_dict(),
            "priority_items": [item.model_dump(mode="json") for item in self.priority_items],
            "stale_items": [item.model_dump(mode="json") for item in self.stale_items],
            "risk_items": [item.model_dump(mode="json") for item in self.risk_items],
            "generated_at": self.generated_at,
        }


def _state_value(value: EventState | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _impact_value(value: ImpactRating | str | None) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _validation_payload(event: PolicyEvent) -> dict:
    if isinstance(event.validation_result, dict):
        return dict(event.validation_result)
    return {}


def _validation_status(event: PolicyEvent) -> str | None:
    value = _validation_payload(event).get("status")
    return str(value).strip() if value is not None and str(value).strip() else None


def _country_values(event: PolicyEvent) -> list[str]:
    return [
        item.value if hasattr(item, "value") else str(item)
        for item in event.countries or []
        if item is not None
    ]


def _queue_age_hours(event: PolicyEvent, *, as_of: datetime) -> float:
    queued_since = event.updated_at or event.created_at or as_of
    age_seconds = max((as_of - queued_since).total_seconds(), 0.0)
    return round(age_seconds / 3600, 1)


def _queue_age_bucket(queue_age_hours: float) -> str:
    if queue_age_hours >= 72:
        return "over_72h"
    if queue_age_hours >= 24:
        return "24h_to_72h"
    return "under_24h"


def _validation_warnings(event: PolicyEvent) -> list[str]:
    warnings = _validation_payload(event).get("warnings")
    if not isinstance(warnings, list):
        return []
    return [str(item).strip() for item in warnings if str(item).strip()]


def _risk_flags(event: PolicyEvent) -> list[str]:
    flags: list[str] = []
    if bool(event.knowledge_conflict):
        flags.append("knowledge_conflict")
    if bool(event.degraded_processing):
        flags.append("degraded_processing")
    if "single_source_high_impact" in _validation_warnings(event):
        flags.append("single_source_high_impact")
    review_reasons = _review_reasons(event, [])
    if "historical_first_ingest_notification_suppressed" in review_reasons:
        flags.append("historical_first_ingest_notification_suppressed")
    if "historical_cross_year_notification_suppressed" in review_reasons:
        flags.append("historical_cross_year_notification_suppressed")
    return flags


def _priority_score(
    event: PolicyEvent,
    *,
    review_reasons: list[str],
    queue_age_hours: float,
) -> int:
    score = 0
    if "knowledge_conflict_detected" in review_reasons:
        score += 100
    if bool(event.knowledge_conflict):
        score += 30
    if bool(event.degraded_processing):
        score += 30
    if "single_source_high_impact" in _validation_warnings(event):
        score += 35
    if (
        "historical_first_ingest_notification_suppressed" in review_reasons
        or "historical_cross_year_notification_suppressed" in review_reasons
    ):
        score += 10
    if EventState.ERROR.value == _state_value(event.current_state):
        score += 10
    score += _impact_rank(event.impact_rating) * 10
    if queue_age_hours >= 72:
        score += 25
    elif queue_age_hours >= 24:
        score += 15
    elif queue_age_hours > 0:
        score += 5
    score += min(int(event.source_count or 0), 10)
    return score


def _review_reasons(event: PolicyEvent, feedback_rows: list[UserFeedback]) -> list[str]:
    reasons: list[str] = []
    current_state = _state_value(event.current_state)
    validation_status = _validation_status(event)
    validation_payload = _validation_payload(event)

    if current_state == EventState.VALIDATION_FAILED.value:
        reasons.append("state_validation_failed")
    elif current_state == EventState.NEEDS_REANALYSIS.value:
        reasons.append("state_needs_reanalysis")
    elif current_state == EventState.ERROR.value:
        reasons.append("state_error")

    if validation_status == "failed":
        reasons.append("validation_status_failed")

    if any(row.feedback_type == FeedbackType.MERGE_ERROR for row in feedback_rows):
        reasons.append("feedback_merge_error")
    if bool(event.knowledge_conflict):
        reasons.append("knowledge_conflict_detected")

    supplemental_reasons = validation_payload.get("review_reasons")
    if isinstance(supplemental_reasons, list):
        for item in supplemental_reasons:
            reason = str(item or "").strip()
            if reason and reason not in reasons:
                reasons.append(reason)

    return reasons


def _latest_feedback_type(feedback_rows: list[UserFeedback]) -> FeedbackType | None:
    if not feedback_rows:
        return None
    value = feedback_rows[0].feedback_type
    return value if isinstance(value, FeedbackType) else FeedbackType(str(value))


def _list_review_candidate_events(session: Session) -> list[PolicyEvent]:
    stmt = (
        sa.select(PolicyEvent)
        .where(PolicyEvent.deleted_at.is_(None))
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def _feedback_map(session: Session, event_ids: list[UUID]) -> dict[str, list[UserFeedback]]:
    if not event_ids:
        return {}
    stmt = (
        sa.select(UserFeedback)
        .where(UserFeedback.event_id.in_(event_ids))
        .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
    )
    grouped: dict[str, list[UserFeedback]] = defaultdict(list)
    for row in session.scalars(stmt).all():
        grouped[str(row.event_id)].append(row)
    return dict(grouped)


def _build_review_event_item(
    event: PolicyEvent,
    *,
    feedback_rows: list[UserFeedback],
    as_of: datetime,
) -> ReviewEventListItem | None:
    review_reasons = _review_reasons(event, feedback_rows)
    if not review_reasons:
        return None
    queue_age_hours = _queue_age_hours(event, as_of=as_of)
    risk_flags = _risk_flags(event)
    return ReviewEventListItem(
        id=event.id,
        current_state=event.current_state,
        validation_status=_validation_status(event),
        countries=list(event.countries or []),
        impact_rating=event.impact_rating,
        policy_type=event.policy_type,
        summary_zh=event.summary_zh,
        source_count=int(event.source_count or 0),
        review_reasons=review_reasons,
        latest_feedback_type=_latest_feedback_type(feedback_rows),
        priority_score=_priority_score(
            event,
            review_reasons=review_reasons,
            queue_age_hours=queue_age_hours,
        ),
        queue_age_hours=queue_age_hours,
        queue_age_bucket=_queue_age_bucket(queue_age_hours),
        risk_flags=risk_flags,
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


def _collect_review_event_items(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    validation_status: str | None = None,
    knowledge_conflict: bool | None = None,
    as_of: datetime | None = None,
) -> list[ReviewEventListItem]:
    now = as_of or datetime.now(UTC)
    events = _list_review_candidate_events(session)
    feedback_rows = _feedback_map(session, [event.id for event in events])

    items: list[ReviewEventListItem] = []
    for event in events:
        if not _event_matches_filters(
            event,
            state=state,
            country=country,
            impact_rating=impact_rating,
            validation_status=validation_status,
            knowledge_conflict=knowledge_conflict,
        ):
            continue
        item = _build_review_event_item(
            event,
            feedback_rows=feedback_rows.get(str(event.id), []),
            as_of=now,
        )
        if item is not None:
            items.append(item)
    return items


def _impact_rank(value: ImpactRating | str | None) -> int:
    normalized = _impact_value(value)
    if normalized == ImpactRating.CRITICAL.value:
        return 4
    if normalized == ImpactRating.HIGH.value:
        return 3
    if normalized == ImpactRating.MEDIUM.value:
        return 2
    if normalized == ImpactRating.LOW.value:
        return 1
    return 0


def _event_matches_filters(
    event: PolicyEvent,
    *,
    state: EventState | None,
    country: CountryCode | None,
    impact_rating: ImpactRating | None,
    validation_status: str | None,
    knowledge_conflict: bool | None,
) -> bool:
    if state is not None and _state_value(event.current_state) != state.value:
        return False
    if country is not None:
        values = [
            item.value if hasattr(item, "value") else str(item) for item in event.countries or []
        ]
        if country.value not in values:
            return False
    if impact_rating is not None and _impact_value(event.impact_rating) != impact_rating.value:
        return False
    if validation_status is not None and _validation_status(event) != validation_status:
        return False
    if knowledge_conflict is not None and bool(event.knowledge_conflict) != knowledge_conflict:
        return False
    return True


def _get_event_or_404(session: Session, event_id: UUID) -> PolicyEvent:
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    return event


def list_review_events(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    validation_status: str | None = None,
    knowledge_conflict: bool | None = None,
    limit: int = 20,
    offset: int = 0,
    as_of: datetime | None = None,
) -> list[ReviewEventListItem]:
    items = _collect_review_event_items(
        session,
        state=state,
        country=country,
        impact_rating=impact_rating,
        validation_status=validation_status,
        knowledge_conflict=knowledge_conflict,
        as_of=as_of,
    )
    return items[offset : offset + limit]


def get_review_queue_summary(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    validation_status: str | None = None,
    knowledge_conflict: bool | None = None,
    as_of: datetime | None = None,
) -> ReviewQueueSummary:
    reason_counter: Counter[str] = Counter()
    state_counter: Counter[str] = Counter()
    validation_counter: Counter[str] = Counter()
    country_counter: Counter[str] = Counter()
    impact_counter: Counter[str] = Counter()
    stale_counter: Counter[str] = Counter()
    knowledge_conflict_count = 0

    items = _collect_review_event_items(
        session,
        state=state,
        country=country,
        impact_rating=impact_rating,
        validation_status=validation_status,
        knowledge_conflict=knowledge_conflict,
        as_of=as_of,
    )

    for item in items:
        if "knowledge_conflict_detected" in item.review_reasons:
            knowledge_conflict_count += 1
        reason_counter.update(item.review_reasons)
        state_counter[item.current_state.value] += 1
        validation_counter[item.validation_status or "unknown"] += 1
        impact_counter[_impact_value(item.impact_rating) or "unknown"] += 1
        stale_counter[item.queue_age_bucket] += 1
        for country_value in item.countries:
            normalized_country = (
                country_value.value if hasattr(country_value, "value") else str(country_value)
            )
            country_counter[normalized_country] += 1

    return ReviewQueueSummary(
        total_count=len(items),
        knowledge_conflict_count=knowledge_conflict_count,
        by_reason=[
            ReviewReasonSummary(reason=reason, count=count)
            for reason, count in sorted(
                reason_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_state=[
            ReviewStateSummary(current_state=current_state, count=count)
            for current_state, count in sorted(
                state_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_validation_status=[
            ReviewValidationStatusSummary(validation_status=status_value, count=count)
            for status_value, count in sorted(
                validation_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_country=[
            ReviewCountrySummary(country=country_value, count=count)
            for country_value, count in sorted(
                country_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        by_impact_rating=[
            ReviewImpactSummary(impact_rating=impact_value, count=count)
            for impact_value, count in sorted(
                impact_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
        stale_buckets=[
            ReviewStaleBucketSummary(bucket=bucket, count=count)
            for bucket, count in sorted(
                stale_counter.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ],
    )


def get_review_workbench(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    validation_status: str | None = None,
    knowledge_conflict: bool | None = None,
    limit: int = 5,
    as_of: datetime | None = None,
) -> ReviewWorkbench:
    now = as_of or datetime.now(UTC)
    items = _collect_review_event_items(
        session,
        state=state,
        country=country,
        impact_rating=impact_rating,
        validation_status=validation_status,
        knowledge_conflict=knowledge_conflict,
        as_of=now,
    )
    summary = get_review_queue_summary(
        session,
        state=state,
        country=country,
        impact_rating=impact_rating,
        validation_status=validation_status,
        knowledge_conflict=knowledge_conflict,
        as_of=now,
    )

    priority_items = sorted(
        items,
        key=lambda item: (
            -item.priority_score,
            -item.queue_age_hours,
            -item.source_count,
            item.updated_at,
        ),
    )[:limit]
    stale_items = sorted(
        items,
        key=lambda item: (
            -item.queue_age_hours,
            -_impact_rank(item.impact_rating),
            item.updated_at,
        ),
    )[:limit]
    risk_items = sorted(
        [item for item in items if item.risk_flags],
        key=lambda item: (
            -item.priority_score,
            -len(item.risk_flags),
            -item.queue_age_hours,
            item.updated_at,
        ),
    )[:limit]

    return ReviewWorkbench(
        summary=summary,
        priority_items=priority_items,
        stale_items=stale_items,
        risk_items=risk_items,
        generated_at=now,
    )


def get_review_event_detail(session: Session, event_id: UUID) -> ReviewEventDetailRead:
    event = _get_event_or_404(session, event_id)
    detail = get_event(session, event_id)
    feedback_rows = _feedback_map(session, [event.id]).get(str(event.id), [])
    return ReviewEventDetailRead(
        event=detail,
        transitions=[
            StateTransitionRead.model_validate(item)
            for item in list_event_transitions(session, event_id)
        ],
        review_reasons=_review_reasons(event, feedback_rows),
        latest_feedback_type=_latest_feedback_type(feedback_rows),
        validation_status=_validation_status(event),
    )


def apply_review_decision(
    session: Session,
    event_id: UUID,
    payload: ReviewDecisionCreate,
    *,
    auth_mode: str = "open",
) -> ReviewDecisionRead:
    event = _get_event_or_404(session, event_id)
    previous_state = _state_value(event.current_state)
    now = datetime.now(UTC)
    validation_result = _validation_payload(event)
    review_entry = {
        "action": payload.action.value,
        "operator": payload.operator,
        "comment": payload.comment,
        "metadata": dict(payload.metadata),
        "applied_at": now.isoformat(),
        "from_state": previous_state,
    }
    review_history = validation_result.get("review_history", [])
    if not isinstance(review_history, list):
        review_history = []

    if payload.action == ReviewDecisionAction.CONFIRM:
        next_state = EventState.CONFIRMED
        derived_feedback_type = FeedbackType.REVIEW_CONFIRMED
        if validation_result.get("status") == "failed":
            validation_result["status"] = "manually_confirmed"
    elif payload.action == ReviewDecisionAction.REJECT:
        next_state = EventState.VALIDATION_FAILED
        derived_feedback_type = FeedbackType.REVIEW_REJECTED
        validation_result["status"] = "failed"
        errors = validation_result.get("errors", [])
        if not isinstance(errors, list):
            errors = []
        if "manual_review_rejected" not in errors:
            errors.append("manual_review_rejected")
        validation_result["errors"] = errors
    else:
        next_state = EventState.NEEDS_REANALYSIS
        derived_feedback_type = FeedbackType.REVIEW_REANALYSIS_REQUESTED

    review_entry["to_state"] = next_state.value
    review_history.append(review_entry)
    validation_result["review_history"] = review_history[-20:]
    validation_result["latest_review"] = review_entry
    validation_result["review_status"] = payload.action.value

    event.current_state = next_state
    event.validation_result = validation_result
    event.updated_at = now
    session.add(event)
    session.add(
        UserFeedback(
            event_id=event.id,
            feedback_type=derived_feedback_type,
            feedback_by=payload.operator,
            notes=payload.comment,
            feedback_source="manual_review",
            feedback_channel="review_queue",
            feedback_priority="human_verified",
            review_status=payload.action.value,
            reviewed_at=now,
            supersedes_ai=True,
            metadata_={
                "from_state": previous_state,
                "to_state": next_state.value,
                "review_metadata": dict(payload.metadata),
            },
        )
    )
    session.flush()

    record_state_transition(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        from_state=previous_state,
        to_state=next_state.value,
        triggered_by=payload.operator,
        reason=payload.comment or "Manual review decision applied",
        metadata={
            "review_action": payload.action.value,
            "metadata": dict(payload.metadata),
        },
    )
    enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event.id,
        event_name=POLICY_EVENT_REVIEW_DECIDED,
        payload={
            "event_id": str(event.id),
            "action": payload.action.value,
            "operator": payload.operator,
            "comment": payload.comment,
            "from_state": previous_state,
            "to_state": next_state.value,
        },
        idempotency_key=(
            "policy_event:"
            f"{event.id}:{POLICY_EVENT_REVIEW_DECIDED}:{next_state.value}:"
            f"{int(event.revision_no or 1)}:{len(validation_result['review_history'])}"
        ),
    )
    enqueue_bitable_sync_request(
        session,
        event_id=event.id,
        trigger_event_name=POLICY_EVENT_REVIEW_DECIDED,
        trigger_idempotency_suffix=(
            f"{next_state.value}:{int(event.revision_no or 1)}:"
            f"{len(validation_result['review_history'])}"
        ),
        payload={
            "review_action": payload.action.value,
            "to_state": next_state.value,
        },
    )
    record_manual_operation(
        session,
        operation_type="review.decision",
        operator_id=payload.operator,
        auth_mode=auth_mode,
        resource_type="policy_event",
        resource_id=event.id,
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary={
            "event_id": str(event.id),
            "from_state": previous_state,
            "to_state": next_state.value,
            "validation_status": _validation_status(event),
            "review_status": str(validation_result.get("review_status") or ""),
        },
    )
    session.commit()
    return ReviewDecisionRead(
        event_id=event.id,
        action=payload.action,
        from_state=previous_state,
        to_state=next_state,
        operator=payload.operator,
        comment=payload.comment,
        applied_at=now,
        validation_status=_validation_status(event),
        review_status=str(validation_result.get("review_status") or ""),
    )
