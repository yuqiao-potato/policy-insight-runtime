from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.client import LarkAPIError


@dataclass(slots=True)
class LarkCallbackEnvelope:
    payload: dict[str, Any]
    is_url_verification: bool = False
    challenge: str | None = None


def _load_callback_json(raw_body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="lark callback body must be valid json",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="lark callback body must be a json object",
        )
    return payload


def _extract_verification_token(payload: dict[str, Any]) -> str | None:
    header = payload.get("header")
    if isinstance(header, dict):
        token = header.get("token")
        if isinstance(token, str) and token.strip():
            return token.strip()
    token = payload.get("token")
    if isinstance(token, str) and token.strip():
        return token.strip()
    return None


def _is_url_verification(payload: dict[str, Any]) -> bool:
    return payload.get("type") == "url_verification" and isinstance(payload.get("challenge"), str)


def _normalize_signature_headers(headers: dict[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in headers.items():
        normalized[str(key).lower()] = value
    return normalized


def build_event_signature(
    *,
    timestamp: str,
    nonce: str,
    encrypt_key: str,
    body: bytes,
) -> str:
    digest = hashlib.sha256()
    digest.update(f"{timestamp}{nonce}{encrypt_key}".encode("utf-8"))
    digest.update(body)
    return digest.hexdigest()


def verify_event_signature(
    *,
    timestamp: str,
    nonce: str,
    encrypt_key: str,
    body: bytes,
    signature: str,
) -> bool:
    expected = build_event_signature(
        timestamp=timestamp,
        nonce=nonce,
        encrypt_key=encrypt_key,
        body=body,
    )
    return hmac.compare_digest(expected, str(signature or "").lower())


def _strip_pkcs7_padding(data: bytes) -> bytes:
    if not data:
        raise LarkAPIError("lark encrypted payload is empty")
    pad_size = data[-1]
    if pad_size < 1 or pad_size > 16 or data[-pad_size:] != bytes([pad_size]) * pad_size:
        raise LarkAPIError("lark encrypted payload has invalid padding")
    return data[:-pad_size]


def decrypt_event_payload(encrypt: str, *, encrypt_key: str) -> dict[str, Any]:
    try:
        encrypted_bytes = base64.b64decode(encrypt)
    except Exception as exc:  # pragma: no cover
        raise LarkAPIError("failed to decode lark encrypted payload") from exc
    if len(encrypted_bytes) <= 16:
        raise LarkAPIError("lark encrypted payload is too short")

    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as exc:  # pragma: no cover
        raise LarkAPIError("cryptography dependency is required for lark payload decryption") from exc

    iv = encrypted_bytes[:16]
    ciphertext = encrypted_bytes[16:]
    if len(ciphertext) % 16 != 0:
        raise LarkAPIError("lark encrypted payload has invalid block size")

    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    unpadded = _strip_pkcs7_padding(plaintext)
    try:
        decoded = unpadded.decode("utf-8")
        decoder = json.JSONDecoder()
        payload, _ = decoder.raw_decode(decoded)
    except Exception as exc:  # pragma: no cover
        raise LarkAPIError("failed to parse decrypted lark payload") from exc
    if not isinstance(payload, dict):
        raise LarkAPIError("decrypted lark payload must be a json object")
    return payload


def _verify_callback_token(payload: dict[str, Any], settings: RuntimeSettings) -> None:
    expected_token = settings.lark_verification_token.strip()
    if not expected_token:
        return
    if _extract_verification_token(payload) != expected_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid verification token",
        )


def parse_callback_envelope(
    *,
    raw_body: bytes,
    headers: dict[str, str],
    settings: RuntimeSettings,
) -> LarkCallbackEnvelope:
    payload = _load_callback_json(raw_body)
    encrypt_key = settings.lark_encrypt_key.strip()
    headers = _normalize_signature_headers(headers)

    if _is_url_verification(payload):
        _verify_callback_token(payload, settings)
        return LarkCallbackEnvelope(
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
                detail="missing lark signature headers",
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
                detail="invalid callback signature",
            )

    if isinstance(payload.get("encrypt"), str):
        if not encrypt_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="lark encrypt key not configured",
            )
        try:
            payload = decrypt_event_payload(str(payload["encrypt"]), encrypt_key=encrypt_key)
        except LarkAPIError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    _verify_callback_token(payload, settings)
    return LarkCallbackEnvelope(payload=payload)
