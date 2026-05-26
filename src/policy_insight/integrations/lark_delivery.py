from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from policy_insight.core.config import get_settings
from policy_insight.integrations.lark import LarkClient


@dataclass(slots=True)
class LarkDeliveryTarget:
    target_id: str
    receive_id_type: str


def classify_lark_target(
    target_id: str,
    *,
    default_receive_id_type: str = "user_id",
) -> LarkDeliveryTarget:
    normalized = str(target_id or "").strip()
    if not normalized:
        raise ValueError("Lark target_id is required")
    if normalized.startswith("oc_"):
        return LarkDeliveryTarget(target_id=normalized, receive_id_type="chat_id")
    return LarkDeliveryTarget(
        target_id=normalized,
        receive_id_type=str(default_receive_id_type or "user_id"),
    )


def classify_lark_targets(
    target_ids: list[str],
    *,
    default_receive_id_type: str = "user_id",
) -> list[LarkDeliveryTarget]:
    seen: set[tuple[str, str]] = set()
    results: list[LarkDeliveryTarget] = []
    for raw_target in target_ids:
        if not str(raw_target or "").strip():
            continue
        target = classify_lark_target(
            str(raw_target),
            default_receive_id_type=default_receive_id_type,
        )
        key = (target.receive_id_type, target.target_id)
        if key in seen:
            continue
        seen.add(key)
        results.append(target)
    return results


def notification_delivery_targets(target_ids: list[str]) -> list[LarkDeliveryTarget]:
    configured = str(
        getattr(get_settings(), "notification_lark_receive_id_type", "user_id") or "user_id"
    )
    return classify_lark_targets(
        target_ids,
        default_receive_id_type=configured,
    )


def approval_delivery_targets(target_ids: list[str]) -> list[LarkDeliveryTarget]:
    configured = str(
        getattr(get_settings(), "approval_lark_approver_id_type", "user_id") or "user_id"
    )
    return classify_lark_targets(
        target_ids,
        default_receive_id_type=configured,
    )


def deliver_lark_card_to_targets(
    *,
    card: dict[str, Any],
    targets: list[LarkDeliveryTarget],
    client: LarkClient | None = None,
) -> list[dict[str, Any]]:
    lark_client = client or LarkClient()
    delivered: list[dict[str, Any]] = []
    for target in targets:
        response = lark_client.send_card(
            receive_id=target.target_id,
            receive_id_type=target.receive_id_type,
            card=card,
        )
        message_id = response.get("message_id") or response.get("msg_id")
        if message_id is None and isinstance(response.get("data"), dict):
            message_id = response["data"].get("message_id")
        delivered.append(
            {
                "target_id": target.target_id,
                "receive_id_type": target.receive_id_type,
                "message_id": str(message_id or target.target_id),
                "request_id": response.get("request_id"),
                "status_code": response.get("status_code"),
            }
        )
    return delivered
