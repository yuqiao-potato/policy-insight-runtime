import json

import pytest
from fastapi import HTTPException

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.callbacks import (
    build_event_signature,
    parse_callback_envelope,
    verify_event_signature,
)


def test_build_event_signature_round_trip() -> None:
    body = b'{"header":{"event_type":"card.action.trigger"}}'
    signature = build_event_signature(
        timestamp="1715745600",
        nonce="nonce-1",
        encrypt_key="encrypt-key",
        body=body,
    )

    assert verify_event_signature(
        timestamp="1715745600",
        nonce="nonce-1",
        encrypt_key="encrypt-key",
        body=body,
        signature=signature,
    )
    assert not verify_event_signature(
        timestamp="1715745600",
        nonce="nonce-1",
        encrypt_key="encrypt-key",
        body=body,
        signature="bad-signature",
    )


def test_parse_callback_envelope_rejects_invalid_signature() -> None:
    body = json.dumps(
        {
            "header": {
                "event_type": "card.action.trigger",
                "token": "verification-token",
            },
            "event": {
                "action": {
                    "value": {
                        "action": "policy_insight_notification_receipt",
                        "notification_id": "11111111-1111-1111-1111-111111111111",
                    }
                }
            },
        }
    ).encode("utf-8")

    with pytest.raises(HTTPException) as exc_info:
        parse_callback_envelope(
            raw_body=body,
            headers={
                "x-lark-request-timestamp": "1715745600",
                "x-lark-request-nonce": "nonce-1",
                "x-lark-signature": "bad-signature",
            },
            settings=RuntimeSettings(lark_encrypt_key="encrypt-key"),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "invalid callback signature"


def test_parse_callback_envelope_uses_decrypted_payload(monkeypatch) -> None:
    from policy_runtime.infrastructure.lark import callbacks as callback_module

    captured: dict[str, str] = {}

    def fake_decrypt_event_payload(encrypt: str, *, encrypt_key: str) -> dict:
        captured["encrypt"] = encrypt
        captured["encrypt_key"] = encrypt_key
        return {
            "header": {
                "event_type": "card.action.trigger",
                "token": "verification-token",
            },
            "event": {
                "action": {
                    "value": {
                        "action": "policy_insight_notification_receipt",
                        "notification_id": "11111111-1111-1111-1111-111111111111",
                    }
                }
            },
        }

    monkeypatch.setattr(
        callback_module,
        "decrypt_event_payload",
        fake_decrypt_event_payload,
    )

    body = json.dumps({"encrypt": "ciphertext"}).encode("utf-8")
    signature = build_event_signature(
        timestamp="1715745600",
        nonce="nonce-1",
        encrypt_key="encrypt-key",
        body=body,
    )

    envelope = parse_callback_envelope(
        raw_body=body,
        headers={
            "x-lark-request-timestamp": "1715745600",
            "x-lark-request-nonce": "nonce-1",
            "x-lark-signature": signature,
        },
        settings=RuntimeSettings(lark_encrypt_key="encrypt-key"),
    )

    assert envelope.payload["event"]["action"]["value"]["action"] == (
        "policy_insight_notification_receipt"
    )
    assert captured == {"encrypt": "ciphertext", "encrypt_key": "encrypt-key"}
