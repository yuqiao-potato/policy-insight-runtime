from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.callbacks import (
    parse_callback_envelope,
)
from policy_runtime.infrastructure.lark.client import LarkClient
from policy_runtime.infrastructure.lark.ingress import message_dedup_store
from policy_runtime.infrastructure.lark.ingress import is_message_event
from policy_runtime.infrastructure.lark.ingress_service import (
    process_lark_event_payload,
)
from policy_runtime.runtime.control_plane.service import run_query
from policy_runtime.runtime.notifications.receipt import (
    apply_lark_notification_receipt_action,
    build_lark_notification_receipt_action_response,
)


router = APIRouter(prefix="/lark", tags=["lark"])


@router.post("/events")
async def receive_lark_event(request: Request) -> dict[str, Any]:
    settings = RuntimeSettings.from_env()
    if not settings.lark_verification_token.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="lark verification token not configured",
        )
    raw_body = await request.body()
    envelope = parse_callback_envelope(
        raw_body=raw_body,
        headers=dict(request.headers),
        settings=settings,
    )
    if envelope.is_url_verification:
        return {"challenge": envelope.challenge}
    if is_message_event(envelope.payload):
        return {
            "accepted": True,
            "ignored": True,
            "reason": "http_message_ingress_disabled",
        }

    return process_lark_event_payload(
        envelope.payload,
        settings=settings,
        run_query_fn=run_query,
        lark_client_factory=LarkClient,
        dedup_store=message_dedup_store,
        apply_receipt_action_fn=apply_lark_notification_receipt_action,
        build_receipt_response_fn=build_lark_notification_receipt_action_response,
    )
