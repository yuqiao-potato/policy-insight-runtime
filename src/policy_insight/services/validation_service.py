from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from policy_insight.domain.enums import (
    EntityType,
    EventState,
    ImpactRating,
    ProcessingTier,
    SourceTier,
)
from policy_insight.domain.events import POLICY_EVENT_VALIDATED
from policy_insight.models.event import PolicyEvent
from policy_insight.services.bitable_sync_request_service import enqueue_bitable_sync_request
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.state_transition_service import record_state_transition

VALIDATION_READY_STATES = {EventState.VALIDATING.value}
RATING_DOWNGRADE_MAP = {
    ImpactRating.CRITICAL: ImpactRating.HIGH,
    ImpactRating.HIGH: ImpactRating.MEDIUM,
    ImpactRating.MEDIUM: ImpactRating.LOW,
    ImpactRating.LOW: ImpactRating.LOW,
}
REQUIRED_FIELDS = (
    "countries",
    "policy_type",
    "summary_zh",
    "impact_rating",
    "rating_reason",
    "processing_tier",
)


@dataclass(slots=True)
class ValidationDecision:
    validation_status: str
    checks: dict[str, Any]
    warnings: list[str]
    errors: list[str]
    final_rating: ImpactRating | None
    original_rating: ImpactRating | None
    downgraded: bool


@dataclass(slots=True)
class ValidateEventResult:
    event_id: str
    state: str
    validation_status: str | None
    impact_rating: str | None
    original_rating: str | None
    downgraded: bool
    warning_count: int
    error_count: int
    status: str


def _coerce_source_tier(value: SourceTier | str | None) -> SourceTier | None:
    if value is None:
        return None
    if isinstance(value, SourceTier):
        return value
    try:
        return SourceTier(value)
    except ValueError:
        return None


def _coerce_impact_rating(value: ImpactRating | str | None) -> ImpactRating | None:
    if value is None:
        return None
    if isinstance(value, ImpactRating):
        return value
    try:
        return ImpactRating(value)
    except ValueError:
        return None


def _decimal_to_float(value: Decimal | float | int | None) -> float | None:
    if value is None:
        return None
    return float(value)


def _build_required_field_check(event: PolicyEvent) -> dict[str, Any]:
    missing: list[str] = []
    if not list(event.countries or []):
        missing.append("countries")
    if event.policy_type is None:
        missing.append("policy_type")
    if not (event.summary_zh or "").strip():
        missing.append("summary_zh")
    if event.impact_rating is None:
        missing.append("impact_rating")
    if not (event.rating_reason or "").strip():
        missing.append("rating_reason")
    if event.processing_tier != ProcessingTier.TIER1:
        missing.append("processing_tier")

    return {
        "passed": not missing,
        "missing": missing,
        "required": list(REQUIRED_FIELDS),
    }


def _build_summary_length_check(event: PolicyEvent) -> dict[str, Any]:
    summary_zh_length = len((event.summary_zh or "").strip())
    summary_en_length = len((event.summary_en or "").strip())
    passed = summary_zh_length >= 20
    warnings: list[str] = []
    if summary_zh_length > 500:
        warnings.append("summary_zh_too_long")
    if summary_en_length > 700:
        warnings.append("summary_en_too_long")
    return {
        "passed": passed,
        "summary_zh_length": summary_zh_length,
        "summary_en_length": summary_en_length,
        "warnings": warnings,
    }


def _build_effective_date_check(event: PolicyEvent) -> dict[str, Any]:
    effective_date = event.effective_date
    reference_dt = event.first_seen_at or event.created_at
    issues: list[str] = []
    warnings: list[str] = []
    passed = True

    if effective_date is not None and reference_dt is not None:
        reference_date = reference_dt.date()
        if effective_date < reference_date - timedelta(days=3650):
            issues.append("effective_date_too_old")
            passed = False
        elif effective_date < reference_date - timedelta(days=365):
            warnings.append("effective_date_far_before_first_seen")

        if effective_date > reference_date + timedelta(days=3650):
            issues.append("effective_date_too_far_in_future")
            passed = False
        elif effective_date > reference_date + timedelta(days=730):
            warnings.append("effective_date_far_in_future")

    return {
        "passed": passed,
        "value": effective_date.isoformat() if effective_date is not None else None,
        "issues": issues,
        "warnings": warnings,
    }


def _build_numeric_value_check(event: PolicyEvent) -> dict[str, Any]:
    detected_values = []
    if isinstance(event.key_values, dict):
        detected_values = event.key_values.get("detected_values", [])

    issues: list[dict[str, Any]] = []
    for item in detected_values:
        if not isinstance(item, dict) or item.get("type") != "percentage":
            continue
        raw_value = str(item.get("value", "")).replace("%", "").strip()
        try:
            percentage = float(raw_value)
        except ValueError:
            issues.append({"type": "percentage_parse_error", "value": item.get("value")})
            continue
        if percentage < 0 or percentage > 100:
            issues.append(
                {
                    "type": "percentage_out_of_range",
                    "value": item.get("value"),
                }
            )

    return {
        "passed": not issues,
        "issues": issues,
    }


def _build_source_discrepancy_check(event: PolicyEvent) -> dict[str, Any]:
    discrepancies = []
    if isinstance(event.source_discrepancies, list):
        discrepancies = event.source_discrepancies

    return {
        "passed": not discrepancies,
        "count": len(discrepancies),
        "fields": [
            item.get("field")
            for item in discrepancies
            if isinstance(item, dict) and item.get("field")
        ],
    }


def _build_authority_check(event: PolicyEvent) -> dict[str, Any]:
    highest_source_tier = _coerce_source_tier(event.highest_source_tier)
    original_rating = _coerce_impact_rating(event.original_rating)
    if original_rating is None:
        original_rating = _coerce_impact_rating(event.impact_rating)

    final_rating = original_rating
    downgraded = False
    if original_rating in {ImpactRating.HIGH, ImpactRating.CRITICAL} and highest_source_tier in {
        SourceTier.T3,
        SourceTier.T4,
    }:
        final_rating = RATING_DOWNGRADE_MAP[original_rating]
        downgraded = final_rating != original_rating

    return {
        "passed": True,
        "highest_source_tier": (
            highest_source_tier.value if highest_source_tier is not None else None
        ),
        "source_count": int(event.source_count or 0),
        "confidence_score": _decimal_to_float(event.confidence_score),
        "downgraded": downgraded,
        "from_rating": original_rating.value if original_rating is not None else None,
        "to_rating": final_rating.value if final_rating is not None else None,
    }


def _build_validation_decision(event: PolicyEvent) -> ValidationDecision:
    checks = {
        "required_fields": _build_required_field_check(event),
        "summary_length": _build_summary_length_check(event),
        "effective_date": _build_effective_date_check(event),
        "numeric_values": _build_numeric_value_check(event),
        "source_discrepancies": _build_source_discrepancy_check(event),
        "authority_review": _build_authority_check(event),
    }

    warnings: list[str] = []
    errors: list[str] = []

    if not checks["required_fields"]["passed"]:
        errors.append("missing_required_fields")
    if not checks["summary_length"]["passed"]:
        errors.append("summary_too_short")
    if not checks["effective_date"]["passed"]:
        errors.extend(checks["effective_date"]["issues"])
    if not checks["numeric_values"]["passed"]:
        warnings.append("numeric_value_anomaly")

    warnings.extend(checks["summary_length"]["warnings"])
    warnings.extend(checks["effective_date"]["warnings"])

    if not checks["source_discrepancies"]["passed"]:
        warnings.append("source_discrepancies_detected")
    if checks["authority_review"]["downgraded"]:
        warnings.append("authority_rating_downgrade")
    if checks["authority_review"]["source_count"] <= 1 and checks["authority_review"][
        "to_rating"
    ] in {ImpactRating.HIGH.value, ImpactRating.CRITICAL.value}:
        warnings.append("single_source_high_impact")

    validation_status = "failed"
    if not errors:
        validation_status = "passed_with_warnings" if warnings else "passed"

    return ValidationDecision(
        validation_status=validation_status,
        checks=checks,
        warnings=sorted(set(warnings)),
        errors=sorted(set(errors)),
        final_rating=_coerce_impact_rating(checks["authority_review"]["to_rating"]),
        original_rating=_coerce_impact_rating(checks["authority_review"]["from_rating"]),
        downgraded=bool(checks["authority_review"]["downgraded"]),
    )


def _build_validation_payload(
    event: PolicyEvent,
    decision: ValidationDecision,
) -> dict[str, Any]:
    existing_tier1: dict[str, Any] = {}
    if isinstance(event.validation_result, dict):
        tier1_payload = event.validation_result.get("tier1")
        if isinstance(tier1_payload, dict):
            existing_tier1 = tier1_payload

    return {
        "status": decision.validation_status,
        "validator": "heuristic_v1",
        "validated_at": datetime.now(UTC).isoformat(),
        "final_rating": (
            decision.final_rating.value if decision.final_rating is not None else None
        ),
        "original_rating": (
            decision.original_rating.value if decision.original_rating is not None else None
        ),
        "warnings": decision.warnings,
        "errors": decision.errors,
        "checks": decision.checks,
        "tier1": existing_tier1,
    }


def validate_event_record(session: Session, event_id: UUID) -> ValidateEventResult:
    event = session.get(PolicyEvent, event_id)
    if event is None:
        raise ValueError(f"Policy event not found: {event_id}")

    current_state = (
        event.current_state.value
        if hasattr(event.current_state, "value")
        else str(event.current_state)
    )
    if current_state not in VALIDATION_READY_STATES:
        return ValidateEventResult(
            event_id=str(event.id),
            state=current_state,
            validation_status=(
                event.validation_result.get("status")
                if isinstance(event.validation_result, dict)
                else None
            ),
            impact_rating=(
                event.impact_rating.value
                if hasattr(event.impact_rating, "value")
                else (str(event.impact_rating) if event.impact_rating is not None else None)
            ),
            original_rating=(
                event.original_rating.value
                if hasattr(event.original_rating, "value")
                else (str(event.original_rating) if event.original_rating is not None else None)
            ),
            downgraded=False,
            warning_count=0,
            error_count=0,
            status="skipped",
        )

    decision = _build_validation_decision(event)
    event.original_rating = decision.original_rating
    event.impact_rating = decision.final_rating
    event.validation_result = _build_validation_payload(event, decision)

    next_state = (
        EventState.VALIDATED
        if decision.validation_status in {"passed", "passed_with_warnings"}
        else EventState.VALIDATION_FAILED
    )
    event.current_state = next_state
    session.add(event)
    session.flush()

    record_state_transition(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
        from_state=EventState.VALIDATING.value,
        to_state=next_state.value,
        triggered_by="validation_worker",
        reason="Heuristic validation completed",
        metadata={
            "validation_status": decision.validation_status,
            "warning_count": len(decision.warnings),
            "error_count": len(decision.errors),
            "downgraded": decision.downgraded,
            "impact_rating": (
                decision.final_rating.value if decision.final_rating is not None else None
            ),
        },
    )

    if next_state == EventState.VALIDATED:
        enqueue_outbox_event(
            session,
            aggregate_type="policy_event",
            aggregate_id=event.id,
            event_name=POLICY_EVENT_VALIDATED,
            payload={
                "event_id": str(event.id),
                "validation_status": decision.validation_status,
                "impact_rating": (
                    decision.final_rating.value if decision.final_rating is not None else None
                ),
                "original_rating": (
                    decision.original_rating.value if decision.original_rating is not None else None
                ),
                "warnings": decision.warnings,
                "errors": decision.errors,
            },
            idempotency_key=(
                f"policy_event:{event.id}:{POLICY_EVENT_VALIDATED}:{event.revision_no}"
            ),
        )
        enqueue_bitable_sync_request(
            session,
            event_id=event.id,
            trigger_event_name=POLICY_EVENT_VALIDATED,
            trigger_idempotency_suffix=str(event.revision_no),
            payload={"validation_status": decision.validation_status},
        )

    session.commit()
    return ValidateEventResult(
        event_id=str(event.id),
        state=next_state.value,
        validation_status=decision.validation_status,
        impact_rating=(decision.final_rating.value if decision.final_rating is not None else None),
        original_rating=(
            decision.original_rating.value if decision.original_rating is not None else None
        ),
        downgraded=decision.downgraded,
        warning_count=len(decision.warnings),
        error_count=len(decision.errors),
        status="validated" if next_state == EventState.VALIDATED else "failed",
    )
