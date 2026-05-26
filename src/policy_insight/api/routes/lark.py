from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request

from policy_insight.db.session import SessionLocal
from policy_insight.services.approval_service import (
    is_lark_approval_card_action,
)
from policy_insight.services.lark_qa_service import (
    parse_lark_event_envelope,
    process_lark_event_payload,
    process_lark_event_payload_safe,
)
from policy_insight.services.notification_service import (
    apply_lark_notification_receipt_action,
    build_lark_notification_receipt_action_response,
    is_lark_notification_receipt_action,
)

router = APIRouter(prefix="/lark")


@router.post("/events")
async def handle_lark_events(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, object]:
    raw_body = await request.body()
    envelope = parse_lark_event_envelope(
        raw_body=raw_body,
        headers=dict(request.headers),
    )
    if envelope.is_url_verification and envelope.challenge is not None:
        return {"challenge": envelope.challenge}
    if is_lark_notification_receipt_action(envelope.payload):
        session = SessionLocal()
        try:
            outcome = apply_lark_notification_receipt_action(session, payload=envelope.payload)
        finally:
            session.close()
        return build_lark_notification_receipt_action_response(outcome)
    if is_lark_approval_card_action(envelope.payload):
        return process_lark_event_payload(envelope.payload)
    background_tasks.add_task(process_lark_event_payload_safe, envelope.payload)
    return {"code": 0, "message": "ok"}
