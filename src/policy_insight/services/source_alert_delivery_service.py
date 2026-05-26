from __future__ import annotations

import hmac
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import OutboxStatus
from policy_insight.domain.events import (
    SOURCE_CRAWL_ALERT_RESOLVED,
    SOURCE_CRAWL_ALERT_TRIGGERED,
)
from policy_insight.integrations.lark import LarkAPIError, LarkClient
from policy_insight.integrations.lark_delivery import (
    classify_lark_targets,
    deliver_lark_card_to_targets,
)
from policy_insight.models.ops import OutboxEvent, SourceAlertDelivery
from policy_insight.services.outbox_service import (
    list_deliverable_outbox_events,
    mark_outbox_event_delivered,
    mark_outbox_event_processing,
    mark_outbox_event_retry,
)

logger = get_logger(__name__)

SOURCE_ALERT_EVENT_NAMES = (
    SOURCE_CRAWL_ALERT_TRIGGERED,
    SOURCE_CRAWL_ALERT_RESOLVED,
)


@dataclass(slots=True)
class SourceAlertDeliveryResult:
    outbox_event_id: str
    event_name: str
    delivery_mode: str
    delivered: bool
    target_count: int
    delivered_at: str | None
    target_ids: list[str]
    response_refs: list[str]
    error_message: str | None = None
    failure_category: str | None = None
    failure_code: str | None = None
    response_status: int | None = None
    response_details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceAlertOutboxProcessResult:
    processed_count: int
    delivered_count: int
    failed_count: int
    skipped_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SourceAlertDeliveryError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        delivery_mode: str,
        failure_category: str,
        failure_code: str | None = None,
        response_status: int | None = None,
        response_details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.delivery_mode = delivery_mode
        self.failure_category = failure_category
        self.failure_code = failure_code
        self.response_status = response_status
        self.response_details = response_details or {}


def _event_action_label(event_name: str, payload: dict[str, Any]) -> str:
    notification_reason = str(payload.get("notification_reason") or "")
    if event_name == SOURCE_CRAWL_ALERT_RESOLVED or notification_reason == "resolved":
        return "resolved"
    if notification_reason == "escalated":
        return "escalated"
    return "triggered"


def _severity_template(severity: str | None) -> str:
    normalized = str(severity or "warning").lower()
    if normalized == "critical":
        return "red"
    if normalized == "warning":
        return "orange"
    return "blue"


def _severity_emoji(severity: str | None) -> str:
    normalized = str(severity or "warning").lower()
    if normalized == "critical":
        return "🚨"
    if normalized == "warning":
        return "⚠️"
    return "ℹ️"


def _build_lark_card(event_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    severity = str(payload.get("severity") or "warning").lower()
    source_name = str(payload.get("source_name") or "Unknown Source")
    action = _event_action_label(event_name, payload)
    metadata = payload.get("metadata") or {}
    title = f"{_severity_emoji(severity)} 爬虫{action}"
    subtitle = source_name
    overview = "\n".join(
        [
            "**告警摘要**",
            str(payload.get("message") or "N/A"),
        ]
    )
    facts = "\n".join(
        [
            "**关键信息**",
            f"- 告警等级：{severity.upper()}",
            f"- Alert Key：{payload.get('alert_key') or 'N/A'}",
            f"- Alert Type：{payload.get('alert_type') or 'N/A'}",
            f"- 当前状态：{payload.get('current_status') or 'N/A'}",
            f"- 连续失败：{payload.get('consecutive_failures') or 0}",
            f"- 触发时间：{payload.get('triggered_at') or 'N/A'}",
            f"- 下次重试：{payload.get('next_retry_at') or 'N/A'}",
        ]
    )
    source_block = "\n".join(
        [
            "**来源信息**",
            f"- Source Name：{source_name}",
            f"- Source ID：`{payload.get('source_id') or 'N/A'}`",
            f"- 恢复时间：{payload.get('resolved_at') or 'N/A'}",
        ]
    )
    if metadata:
        source_block = source_block + f"\n- Metadata：`{json.dumps(metadata, ensure_ascii=False)}`"
    template = _severity_template(severity)
    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": title,
            },
            "template": template,
        },
        "elements": [
            {
                "tag": "markdown",
                "text_align": "left",
                "text_size": "heading",
                "content": f"<text_tag color='{template}'>{severity.upper()}</text_tag> {subtitle}",
            },
            {
                "tag": "markdown",
                "text_align": "left",
                "content": overview,
            },
            {
                "tag": "hr",
            },
            {
                "tag": "markdown",
                "text_align": "left",
                "content": facts,
            },
            {
                "tag": "hr",
            },
            {
                "tag": "markdown",
                "text_align": "left",
                "text_size": "notation",
                "content": source_block,
            },
        ],
    }


def _retry_available_at(attempt_count: int, *, as_of: datetime) -> datetime:
    base_seconds = 30
    max_seconds = 30 * 60
    delay_seconds = min(base_seconds * (2 ** max(0, attempt_count - 1)), max_seconds)
    return as_of + timedelta(seconds=delay_seconds)


def _has_lark_config() -> bool:
    settings = get_settings()
    return bool(
        getattr(settings, "lark_app_id", None) and getattr(settings, "lark_app_secret", None)
    )


def _alert_lark_targets() -> list[str]:
    settings = get_settings()
    crawl_targets = list(getattr(settings, "crawl_alert_lark_targets", []) or [])
    if crawl_targets:
        return crawl_targets
    if not bool(getattr(settings, "crawl_alert_fallback_to_notification_targets", False)):
        return []
    high_targets = list(getattr(settings, "notification_high_targets", []) or [])
    if high_targets:
        return high_targets
    default_targets = list(getattr(settings, "notification_default_targets", []) or [])
    return default_targets


def _alert_webhook_urls() -> list[str]:
    settings = get_settings()
    return [
        url
        for url in list(getattr(settings, "crawl_alert_webhook_urls", []) or [])
        if str(url).strip()
    ]


def _alert_webhook_secret() -> str | None:
    return getattr(get_settings(), "crawl_alert_webhook_secret", None)


def _alert_webhook_timeout_seconds() -> float:
    return float(getattr(get_settings(), "crawl_alert_webhook_timeout_seconds", 10.0) or 10.0)


def _alert_lark_receive_id_type() -> str:
    configured = str(
        getattr(get_settings(), "crawl_alert_lark_receive_id_type", "user_id") or "user_id"
    )
    targets = classify_lark_targets(
        _alert_lark_targets(),
        default_receive_id_type=configured,
    )
    if targets:
        types = {item.receive_id_type for item in targets}
        if len(types) == 1:
            return targets[0].receive_id_type
        return "mixed"
    return configured


def _delivery_mode_hint() -> str:
    if _alert_webhook_urls():
        return "webhook"
    if _has_lark_config() and _alert_lark_targets():
        return "lark"
    return "mock"


def _parse_iso_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _source_alert_source_id(outbox_event: OutboxEvent, payload: dict[str, Any]) -> UUID:
    value = payload.get("source_id")
    if value is not None:
        try:
            return UUID(str(value))
        except (TypeError, ValueError):
            pass
    return outbox_event.aggregate_id


def _source_alert_triggered_at(payload: dict[str, Any], *, attempted_at: datetime) -> datetime:
    return _parse_iso_datetime(payload.get("triggered_at")) or attempted_at


def _record_delivery_attempt(
    session: Session,
    outbox_event: OutboxEvent,
    *,
    payload: dict[str, Any],
    attempted_at: datetime,
    delivery_mode: str,
    delivered: bool,
    target_count: int,
    target_ids: list[str],
    response_refs: list[str],
    delivered_at: datetime | None,
    error_message: str | None = None,
    failure_category: str | None = None,
    failure_code: str | None = None,
    response_status: int | None = None,
    response_details: dict[str, Any] | None = None,
) -> SourceAlertDelivery:
    delivery = SourceAlertDelivery(
        outbox_event_id=outbox_event.id,
        source_id=_source_alert_source_id(outbox_event, payload),
        alert_key=str(payload.get("alert_key") or "unknown"),
        event_name=outbox_event.event_name,
        triggered_at=_source_alert_triggered_at(payload, attempted_at=attempted_at),
        notification_reason=(
            str(payload.get("notification_reason"))
            if payload.get("notification_reason") is not None
            else None
        ),
        delivery_mode=delivery_mode,
        delivered=delivered,
        attempt_no=max(1, int(outbox_event.attempt_count or 1)),
        target_count=max(0, target_count),
        target_ids=list(target_ids),
        response_refs=list(response_refs),
        failure_category=failure_category,
        failure_code=failure_code,
        response_status=response_status,
        response_details=dict(response_details or {}),
        payload_snapshot=dict(payload),
        error_message=error_message[:1000] if error_message else None,
        attempted_at=attempted_at,
        delivered_at=delivered_at,
    )
    session.add(delivery)
    return delivery


def _webhook_signature_headers(body: dict[str, Any], *, idempotency_key: str) -> dict[str, str]:
    headers = {"X-Policy-Insight-Idempotency-Key": idempotency_key}
    secret = _alert_webhook_secret()
    if not secret:
        return headers

    timestamp = str(int(datetime.now(UTC).timestamp()))
    canonical_body = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    signature = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.{canonical_body}".encode(),
        sha256,
    ).hexdigest()
    headers.update(
        {
            "X-Policy-Insight-Timestamp": timestamp,
            "X-Policy-Insight-Signature": signature,
            "X-Policy-Insight-Signature-Alg": "hmac-sha256",
        }
    )
    return headers


def _response_request_id(response: httpx.Response, payload: dict[str, Any]) -> str | None:
    return (
        response.headers.get("x-request-id")
        or response.headers.get("x-amzn-requestid")
        or response.headers.get("x-correlation-id")
        or (str(payload.get("request_id")) if payload.get("request_id") is not None else None)
        or (str(payload.get("trace_id")) if payload.get("trace_id") is not None else None)
    )


def _coerce_json_payload(response: httpx.Response) -> dict[str, Any] | None:
    content_type = response.headers.get("content-type", "").lower()
    if "json" not in content_type:
        try:
            payload = response.json()
        except ValueError:
            return None
    else:
        try:
            payload = response.json()
        except ValueError:
            return None
    return payload if isinstance(payload, dict) else None


def _normalize_webhook_business_error(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    code = payload.get("error_code")
    if code is None:
        code = payload.get("code")
    if code is None:
        code = payload.get("status")
    if code is None:
        return None, None
    message = payload.get("message") or payload.get("msg") or payload.get("error")
    return str(code), str(message) if message is not None else None


def _parse_webhook_receipt(
    response: httpx.Response,
    *,
    target_id: str,
) -> tuple[str, dict[str, Any]]:
    payload = _coerce_json_payload(response) or {}
    success_value = payload.get("success", payload.get("ok"))
    code_value = payload.get("code", payload.get("error_code"))
    status_value = payload.get("status")

    if (
        success_value is False
        or (code_value is not None and str(code_value) not in {"0", "200"})
        or (
            isinstance(status_value, str) and status_value.lower() in {"error", "failed", "failure"}
        )
    ):
        failure_code, failure_message = _normalize_webhook_business_error(payload)
        raise SourceAlertDeliveryError(
            failure_message or "Webhook endpoint returned a business error",
            delivery_mode="webhook",
            failure_category="remote_business_error",
            failure_code=failure_code,
            response_status=response.status_code,
            response_details={
                "target_id": target_id,
                "request_id": _response_request_id(response, payload),
                "payload": payload,
            },
        )

    response_ref = (
        _response_request_id(response, payload)
        or (str(payload.get("delivery_id")) if payload.get("delivery_id") is not None else None)
        or (str(payload.get("message_id")) if payload.get("message_id") is not None else None)
        or (str(payload.get("id")) if payload.get("id") is not None else None)
        or target_id
    )
    return response_ref, {
        "target_id": target_id,
        "status_code": response.status_code,
        "request_id": _response_request_id(response, payload),
        "payload": payload,
    }


def _classify_http_exception(
    exc: Exception,
    *,
    delivery_mode: str,
) -> SourceAlertDeliveryError:
    if isinstance(exc, SourceAlertDeliveryError):
        return exc
    if isinstance(exc, LarkAPIError):
        category_map = {
            "business_error": "remote_business_error",
            "http_error": "remote_http_error",
            "timeout_error": "timeout_error",
            "network_error": "network_error",
            "invalid_response": "invalid_response",
        }
        return SourceAlertDeliveryError(
            str(exc),
            delivery_mode=delivery_mode,
            failure_category=category_map.get(exc.category, exc.category),
            failure_code=exc.code,
            response_status=exc.status_code,
            response_details=exc.payload,
        )
    if isinstance(exc, httpx.TimeoutException):
        return SourceAlertDeliveryError(
            str(exc) or "Request timed out",
            delivery_mode=delivery_mode,
            failure_category="timeout_error",
        )
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        response_payload = _coerce_json_payload(response) if response is not None else None
        return SourceAlertDeliveryError(
            str(exc),
            delivery_mode=delivery_mode,
            failure_category="remote_http_error",
            failure_code=(f"http_{response.status_code}" if response is not None else "http_error"),
            response_status=response.status_code if response is not None else None,
            response_details=response_payload,
        )
    if isinstance(exc, httpx.HTTPError):
        return SourceAlertDeliveryError(
            str(exc) or "Request failed",
            delivery_mode=delivery_mode,
            failure_category="network_error",
        )
    return SourceAlertDeliveryError(
        str(exc),
        delivery_mode=delivery_mode,
        failure_category="unexpected_error",
    )


def _deliver_via_webhooks(
    outbox_event: OutboxEvent,
    payload: dict[str, Any],
) -> SourceAlertDeliveryResult:
    webhook_urls = _alert_webhook_urls()
    response_refs: list[str] = []
    receipt_targets: list[dict[str, Any]] = []
    with httpx.Client(timeout=_alert_webhook_timeout_seconds()) as client:
        for url in webhook_urls:
            request_body = {
                "event_name": outbox_event.event_name,
                "outbox_event_id": str(outbox_event.id),
                "idempotency_key": outbox_event.idempotency_key,
                "payload": payload,
            }
            try:
                response = client.post(
                    url,
                    json=request_body,
                    headers=_webhook_signature_headers(
                        request_body,
                        idempotency_key=outbox_event.idempotency_key,
                    ),
                )
                response.raise_for_status()
                response_ref, receipt_target = _parse_webhook_receipt(response, target_id=str(url))
            except Exception as exc:
                raise _classify_http_exception(exc, delivery_mode="webhook") from exc
            response_refs.append(str(response_ref))
            receipt_targets.append(receipt_target)
    delivered_at = datetime.now(UTC)
    return SourceAlertDeliveryResult(
        outbox_event_id=str(outbox_event.id),
        event_name=outbox_event.event_name,
        delivery_mode="webhook",
        delivered=True,
        target_count=len(webhook_urls),
        delivered_at=delivered_at.isoformat(),
        target_ids=webhook_urls,
        response_refs=response_refs,
        response_status=(
            200 if len(receipt_targets) != 1 else int(receipt_targets[0]["status_code"])
        ),
        response_details={"targets": receipt_targets},
    )


def _deliver_via_lark(
    outbox_event: OutboxEvent,
    payload: dict[str, Any],
) -> SourceAlertDeliveryResult:
    target_ids = _alert_lark_targets()
    client = LarkClient()
    card = _build_lark_card(outbox_event.event_name, payload)
    try:
        delivered_targets = deliver_lark_card_to_targets(
            card=card,
            targets=classify_lark_targets(
                target_ids,
                default_receive_id_type=str(
                    getattr(get_settings(), "crawl_alert_lark_receive_id_type", "user_id")
                    or "user_id"
                ),
            ),
            client=client,
        )
    except Exception as exc:
        raise _classify_http_exception(exc, delivery_mode="lark") from exc
    response_refs = [
        str(item.get("message_id") or item.get("target_id") or "")
        for item in delivered_targets
        if str(item.get("message_id") or item.get("target_id") or "").strip()
    ]
    receipt_targets: list[dict[str, Any]] = [
        {
            "target_id": str(item.get("target_id") or ""),
            "message_id": str(item.get("message_id") or item.get("target_id") or ""),
            "request_id": item.get("request_id"),
            "status_code": item.get("status_code"),
        }
        for item in delivered_targets
    ]
    delivered_at = datetime.now(UTC)
    return SourceAlertDeliveryResult(
        outbox_event_id=str(outbox_event.id),
        event_name=outbox_event.event_name,
        delivery_mode="lark",
        delivered=True,
        target_count=len(target_ids),
        delivered_at=delivered_at.isoformat(),
        target_ids=target_ids,
        response_refs=response_refs,
        response_status=(
            int(receipt_targets[0]["status_code"])
            if len(receipt_targets) == 1 and receipt_targets[0].get("status_code") is not None
            else 200
        ),
        response_details={"targets": receipt_targets},
    )


def deliver_source_alert_outbox_event(outbox_event: OutboxEvent) -> SourceAlertDeliveryResult:
    if outbox_event.event_name not in SOURCE_ALERT_EVENT_NAMES:
        raise ValueError(f"Unsupported source alert event: {outbox_event.event_name}")

    payload = dict(outbox_event.payload or {})
    webhook_urls = _alert_webhook_urls()
    if webhook_urls:
        return _deliver_via_webhooks(outbox_event, payload)
    lark_targets = _alert_lark_targets()
    if _has_lark_config() and lark_targets:
        return _deliver_via_lark(outbox_event, payload)
    if _has_lark_config() and not lark_targets:
        logger.info(
            "source_alert.delivery.mock_no_targets",
            outbox_event_id=str(outbox_event.id),
            event_name=outbox_event.event_name,
        )

    delivered_at = datetime.now(UTC)
    logger.info(
        "source_alert.delivery.mock",
        outbox_event_id=str(outbox_event.id),
        event_name=outbox_event.event_name,
    )
    return SourceAlertDeliveryResult(
        outbox_event_id=str(outbox_event.id),
        event_name=outbox_event.event_name,
        delivery_mode="mock",
        delivered=True,
        target_count=0,
        delivered_at=delivered_at.isoformat(),
        target_ids=[],
        response_refs=[f"mock:{outbox_event.id}"],
        response_status=200,
        response_details={"targets": [{"target_id": "mock", "status_code": 200}]},
    )


def process_source_alert_outbox_batch(
    session: Session,
    *,
    limit: int | None = None,
    as_of: datetime | None = None,
) -> SourceAlertOutboxProcessResult:
    settings = get_settings()
    as_of = as_of or datetime.now(UTC)
    limit = limit or settings.crawl_alert_outbox_batch_size
    events = list_deliverable_outbox_events(
        session,
        event_names=SOURCE_ALERT_EVENT_NAMES,
        limit=limit,
        as_of=as_of,
    )

    processed_count = 0
    delivered_count = 0
    failed_count = 0
    skipped_count = 0

    for outbox_event in events:
        if outbox_event.status == OutboxStatus.DELIVERED:
            skipped_count += 1
            continue
        processed_count += 1
        processing_time = datetime.now(UTC)
        mark_outbox_event_processing(session, outbox_event, processed_at=processing_time)
        session.commit()
        try:
            result = deliver_source_alert_outbox_event(outbox_event)
        except Exception as exc:
            failed_at = datetime.now(UTC)
            failed_count += 1
            classified_error = _classify_http_exception(
                exc,
                delivery_mode=(
                    exc.delivery_mode
                    if isinstance(exc, SourceAlertDeliveryError)
                    else _delivery_mode_hint()
                ),
            )
            _record_delivery_attempt(
                session,
                outbox_event,
                payload=dict(outbox_event.payload or {}),
                attempted_at=failed_at,
                delivery_mode=classified_error.delivery_mode,
                delivered=False,
                target_count=0,
                target_ids=[],
                response_refs=[],
                delivered_at=None,
                error_message=str(classified_error),
                failure_category=classified_error.failure_category,
                failure_code=classified_error.failure_code,
                response_status=classified_error.response_status,
                response_details=classified_error.response_details,
            )
            available_at = _retry_available_at(
                int(outbox_event.attempt_count or 1),
                as_of=failed_at,
            )
            mark_outbox_event_retry(
                session,
                outbox_event,
                error_message=str(classified_error),
                available_at=available_at,
                failed_at=failed_at,
            )
            session.commit()
            logger.warning(
                "source_alert.delivery.failed",
                outbox_event_id=str(outbox_event.id),
                event_name=outbox_event.event_name,
                source_id=str(
                    _source_alert_source_id(outbox_event, dict(outbox_event.payload or {}))
                ),
                alert_key=str((outbox_event.payload or {}).get("alert_key") or "unknown"),
                notification_reason=str(
                    (outbox_event.payload or {}).get("notification_reason") or ""
                ),
                error=str(classified_error),
                failure_category=classified_error.failure_category,
                failure_code=classified_error.failure_code,
                response_status=classified_error.response_status,
                response_details=classified_error.response_details,
            )
            continue

        delivered_count += 1
        payload = dict(outbox_event.payload or {})
        delivery_record = _record_delivery_attempt(
            session,
            outbox_event,
            payload=payload,
            attempted_at=datetime.now(UTC),
            delivery_mode=result.delivery_mode,
            delivered=result.delivered,
            target_count=result.target_count,
            target_ids=result.target_ids,
            response_refs=result.response_refs,
            delivered_at=_parse_iso_datetime(result.delivered_at),
            error_message=result.error_message,
            failure_category=result.failure_category,
            failure_code=result.failure_code,
            response_status=result.response_status,
            response_details=result.response_details,
        )
        payload["delivery"] = result.to_dict()
        payload["delivery"]["delivery_record_id"] = str(delivery_record.id)
        outbox_event.payload = payload
        mark_outbox_event_delivered(session, outbox_event, delivered_at=datetime.now(UTC))
        session.commit()
        logger.info(
            "source_alert.delivery.delivered",
            outbox_event_id=str(outbox_event.id),
            event_name=outbox_event.event_name,
            source_id=str(_source_alert_source_id(outbox_event, payload)),
            alert_key=str(payload.get("alert_key") or "unknown"),
            notification_reason=str(payload.get("notification_reason") or ""),
            delivery_mode=result.delivery_mode,
            target_ids=result.target_ids,
            response_refs=result.response_refs,
            response_status=result.response_status,
        )

    return SourceAlertOutboxProcessResult(
        processed_count=processed_count,
        delivered_count=delivered_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
    )
