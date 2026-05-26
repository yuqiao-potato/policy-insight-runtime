from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from policy_insight.domain.events import BITABLE_SYNC_REQUESTED
from policy_insight.services.outbox_service import enqueue_outbox_event


def enqueue_bitable_sync_request(
    session: Session,
    *,
    event_id: UUID,
    trigger_event_name: str,
    trigger_idempotency_suffix: str,
    payload: dict[str, Any] | None = None,
):
    sync_payload = {
        "event_id": str(event_id),
        "trigger_event_name": trigger_event_name,
    }
    if payload:
        sync_payload.update(payload)

    return enqueue_outbox_event(
        session,
        aggregate_type="policy_event",
        aggregate_id=event_id,
        event_name=BITABLE_SYNC_REQUESTED,
        payload=sync_payload,
        idempotency_key=(
            f"policy_event:{event_id}:{BITABLE_SYNC_REQUESTED}:"
            f"{trigger_event_name}:{trigger_idempotency_suffix}"
        ),
    )


__all__ = ["enqueue_bitable_sync_request"]
