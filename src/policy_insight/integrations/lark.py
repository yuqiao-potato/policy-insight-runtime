from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger

logger = get_logger(__name__)


class LarkAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        category: str,
        code: str | None = None,
        status_code: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.category = category
        self.code = code
        self.status_code = status_code
        self.payload = payload or {}


@dataclass(slots=True)
class LarkRuntimeStatus:
    app_credentials_ready: bool
    app_id_configured: bool
    app_secret_configured: bool
    bot_token_configured: bool
    verification_token_configured: bool
    encrypt_key_configured: bool
    bitable_app_token_configured: bool
    bitable_table_id_configured: bool
    approval_code_configured: bool
    approval_user_id_configured: bool
    approval_open_id_configured: bool
    approval_approver_node_id_configured: bool
    approval_form_widget_ids_configured: bool
    approval_approver_id_type: str
    notification_ready: bool
    approval_ready: bool
    approval_routing_ready: bool
    callback_verification_ready: bool
    callback_signature_ready: bool
    bitable_ready: bool
    missing_for_notification: list[str]
    missing_for_approval: list[str]
    missing_for_approval_routing: list[str]
    missing_for_callback: list[str]
    missing_for_bitable: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_credentials_ready": self.app_credentials_ready,
            "app_id_configured": self.app_id_configured,
            "app_secret_configured": self.app_secret_configured,
            "bot_token_configured": self.bot_token_configured,
            "verification_token_configured": self.verification_token_configured,
            "encrypt_key_configured": self.encrypt_key_configured,
            "bitable_app_token_configured": self.bitable_app_token_configured,
            "bitable_table_id_configured": self.bitable_table_id_configured,
            "approval_code_configured": self.approval_code_configured,
            "approval_user_id_configured": self.approval_user_id_configured,
            "approval_open_id_configured": self.approval_open_id_configured,
            "approval_approver_node_id_configured": self.approval_approver_node_id_configured,
            "approval_form_widget_ids_configured": self.approval_form_widget_ids_configured,
            "approval_approver_id_type": self.approval_approver_id_type,
            "notification_ready": self.notification_ready,
            "approval_ready": self.approval_ready,
            "approval_routing_ready": self.approval_routing_ready,
            "callback_verification_ready": self.callback_verification_ready,
            "callback_signature_ready": self.callback_signature_ready,
            "bitable_ready": self.bitable_ready,
            "missing_for_notification": list(self.missing_for_notification),
            "missing_for_approval": list(self.missing_for_approval),
            "missing_for_approval_routing": list(self.missing_for_approval_routing),
            "missing_for_callback": list(self.missing_for_callback),
            "missing_for_bitable": list(self.missing_for_bitable),
        }


class LarkClient:
    def __init__(self) -> None:
        settings = get_settings()
        self.app_id = settings.lark_app_id
        self.app_secret = settings.lark_app_secret
        self.bot_token = settings.lark_bot_token
        domain = str(
            getattr(settings, "lark_domain", "https://open.feishu.cn") or "https://open.feishu.cn"
        ).rstrip("/")
        self.base_url = f"{domain}/open-apis"
        self._client = httpx.Client(timeout=getattr(settings, "lark_http_timeout_seconds", 10.0))
        self._tenant_access_token: str | None = None
        self._tenant_access_token_expire_at: datetime | None = None

    def _response_request_id(self, response: httpx.Response, payload: dict[str, Any]) -> str | None:
        return (
            response.headers.get("x-request-id")
            or response.headers.get("x-tt-logid")
            or payload.get("request_id")
            or payload.get("log_id")
        )

    def _should_refresh_token(self) -> bool:
        if not self._tenant_access_token or self._tenant_access_token_expire_at is None:
            return True
        # Refresh a bit early to avoid edge expiry during downstream API calls.
        return datetime.now(UTC) >= self._tenant_access_token_expire_at - timedelta(minutes=5)

    def _request_tenant_access_token(self) -> dict[str, Any]:
        try:
            response = self._client.post(
                f"{self.base_url}/auth/v3/tenant_access_token/internal",
                json={
                    "app_id": self.app_id,
                    "app_secret": self.app_secret,
                },
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to get tenant access token: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to get tenant access token: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to get tenant access token: network error",
                category="network_error",
            ) from exc

        payload = response.json()
        if not isinstance(payload, dict):
            raise LarkAPIError(
                "Tenant access token response must be a JSON object",
                category="invalid_response",
                status_code=response.status_code,
            )
        request_id = self._response_request_id(response, payload)
        if payload.get("code") != 0:
            raise LarkAPIError(
                f"Failed to get tenant access token: {payload.get('msg', 'unknown error')}",
                category="business_error",
                code=str(payload.get("code")),
                status_code=response.status_code,
                payload=payload,
            )
        token = payload.get("tenant_access_token")
        expire_seconds = max(1, int(payload.get("expire", 7200)))
        if not token:
            raise LarkAPIError(
                "Tenant access token missing from Feishu response",
                category="invalid_response",
                status_code=response.status_code,
                payload=payload,
            )
        result = {
            "tenant_access_token": token,
            "expire_seconds": expire_seconds,
            "status_code": response.status_code,
        }
        if request_id is not None:
            result["request_id"] = request_id
        if payload.get("msg") is not None:
            result["message"] = payload.get("msg")
        return result

    def _get_tenant_access_token(self) -> str:
        if self._should_refresh_token():
            token_payload = self._request_tenant_access_token()
            self._tenant_access_token = str(token_payload["tenant_access_token"])
            self._tenant_access_token_expire_at = datetime.now(UTC) + timedelta(
                seconds=int(token_payload["expire_seconds"])
            )
        return self._tenant_access_token

    def health_probe(self) -> dict[str, Any]:
        token_payload = self._request_tenant_access_token()
        expire_seconds = int(token_payload["expire_seconds"])
        self._tenant_access_token = str(token_payload["tenant_access_token"])
        self._tenant_access_token_expire_at = datetime.now(UTC) + timedelta(seconds=expire_seconds)
        return {
            "token_present": bool(self._tenant_access_token),
            "expire_seconds": expire_seconds,
            "expires_at": self._tenant_access_token_expire_at,
            "request_id": token_payload.get("request_id"),
            "status_code": token_payload.get("status_code"),
            "message": token_payload.get("message"),
        }

    def _authorized_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._get_tenant_access_token()}",
            "Content-Type": "application/json; charset=utf-8",
        }

    def send_card(
        self,
        *,
        receive_id: str,
        card: dict[str, Any],
        receive_id_type: str = "user_id",
    ) -> dict[str, Any]:
        logger.info("lark.send_card.called", receive_id=receive_id)
        try:
            response = self._client.post(
                f"{self.base_url}/im/v1/messages",
                params={"receive_id_type": receive_id_type},
                json={
                    "receive_id": receive_id,
                    "msg_type": "interactive",
                    "content": json.dumps(card, ensure_ascii=False),
                },
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to send Feishu card: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to send Feishu card: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to send Feishu card: network error",
                category="network_error",
            ) from exc
        payload = response.json()
        request_id = self._response_request_id(response, payload)
        if payload.get("code") != 0:
            raise LarkAPIError(
                f"Failed to send Feishu card: {payload.get('msg', 'unknown error')}",
                category="business_error",
                code=str(payload.get("code")),
                status_code=response.status_code,
                payload=payload,
            )
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def create_approval(self, payload: dict[str, Any]) -> dict[str, Any]:
        logger.info("lark.create_approval.called")
        request_payload = dict(payload)
        form = request_payload.get("form")
        if form is not None and not isinstance(form, str):
            request_payload["form"] = json.dumps(form, ensure_ascii=False, separators=(",", ":"))
        try:
            response = self._client.post(
                f"{self.base_url}/approval/v4/instances",
                json=request_payload,
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to create Feishu approval: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to create Feishu approval: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to create Feishu approval: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                f"Failed to create Feishu approval: {response_payload.get('msg', 'unknown error')}",
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def create_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        logger.info("lark.create_bitable_record.called", app_token=app_token, table_id=table_id)
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/records",
                json={"fields": dict(fields)},
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable record: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable record: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable record: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to create Feishu bitable record: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def list_bitable_fields(
        self,
        *,
        app_token: str,
        table_id: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        logger.info(
            "lark.list_bitable_fields.called",
            app_token=app_token,
            table_id=table_id,
        )
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if page_token:
            params["page_token"] = page_token
        try:
            response = self._client.get(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
                params=params,
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable fields: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable fields: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable fields: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to list Feishu bitable fields: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def search_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        filter_payload: dict[str, Any] | None = None,
        page_size: int = 20,
    ) -> dict[str, Any]:
        logger.info(
            "lark.search_bitable_records.called",
            app_token=app_token,
            table_id=table_id,
        )
        payload: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if filter_payload:
            payload["filter"] = dict(filter_payload)
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/records/search",
                json=payload,
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to search Feishu bitable records: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to search Feishu bitable records: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to search Feishu bitable records: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to search Feishu bitable records: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def list_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        logger.info(
            "lark.list_bitable_records.called",
            app_token=app_token,
            table_id=table_id,
        )
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if page_token:
            params["page_token"] = page_token
        try:
            response = self._client.get(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/records",
                params=params,
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable records: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable records: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable records: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to list Feishu bitable records: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def create_bitable_app(
        self,
        *,
        name: str,
    ) -> dict[str, Any]:
        logger.info("lark.create_bitable_app.called", name=name)
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps",
                json={"name": name},
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable app: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable app: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable app: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to create Feishu bitable app: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def create_bitable_table(
        self,
        *,
        app_token: str,
        name: str,
    ) -> dict[str, Any]:
        logger.info("lark.create_bitable_table.called", app_token=app_token, name=name)
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables",
                json={"table": {"name": name}},
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable table: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable table: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable table: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to create Feishu bitable table: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def list_bitable_tables(
        self,
        *,
        app_token: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        logger.info("lark.list_bitable_tables.called", app_token=app_token)
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if page_token:
            params["page_token"] = page_token
        try:
            response = self._client.get(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables",
                params=params,
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable tables: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable tables: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to list Feishu bitable tables: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to list Feishu bitable tables: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def add_drive_member(
        self,
        *,
        token: str,
        type_: str,
        member_id: str,
        member_type: str = "openid",
        perm: str = "full_access",
    ) -> dict[str, Any]:
        logger.info("lark.add_drive_member.called", token=token, type_=type_, member_id=member_id)
        try:
            response = self._client.post(
                f"{self.base_url}/drive/v1/permissions/{token}/members",
                params={"type": type_},
                json={
                    "member_id": member_id,
                    "member_type": member_type,
                    "perm": perm,
                },
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to add Feishu drive member: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to add Feishu drive member: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to add Feishu drive member: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to add Feishu drive member: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def create_bitable_field(
        self,
        *,
        app_token: str,
        table_id: str,
        field_name: str,
        field_type: int,
        property: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        logger.info(
            "lark.create_bitable_field.called",
            app_token=app_token,
            table_id=table_id,
            field_name=field_name,
            field_type=field_type,
        )
        payload: dict[str, Any] = {"field_name": field_name, "type": int(field_type)}
        if property:
            payload["property"] = dict(property)
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
                json=payload,
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable field: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable field: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to create Feishu bitable field: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to create Feishu bitable field: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def update_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        logger.info(
            "lark.update_bitable_record.called",
            app_token=app_token,
            table_id=table_id,
            record_id=record_id,
        )
        try:
            response = self._client.put(
                (
                    f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}"
                    f"/records/{record_id}"
                ),
                json={"fields": dict(fields)},
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to update Feishu bitable record: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to update Feishu bitable record: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to update Feishu bitable record: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to update Feishu bitable record: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def delete_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        record_id: str,
    ) -> dict[str, Any]:
        logger.info(
            "lark.delete_bitable_record.called",
            app_token=app_token,
            table_id=table_id,
            record_id=record_id,
        )
        try:
            response = self._client.delete(
                (
                    f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}"
                    f"/records/{record_id}"
                ),
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to delete Feishu bitable record: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to delete Feishu bitable record: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to delete Feishu bitable record: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to delete Feishu bitable record: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def batch_delete_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        record_ids: list[str],
    ) -> dict[str, Any]:
        logger.info(
            "lark.batch_delete_bitable_records.called",
            app_token=app_token,
            table_id=table_id,
            record_count=len(record_ids),
        )
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_delete",
                json={"records": list(record_ids)},
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to batch delete Feishu bitable records: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to batch delete Feishu bitable records: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to batch delete Feishu bitable records: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to batch delete Feishu bitable records: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def batch_create_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        logger.info(
            "lark.batch_create_bitable_records.called",
            app_token=app_token,
            table_id=table_id,
            record_count=len(records),
        )
        payload_records = [{"fields": dict(record)} for record in list(records)]
        try:
            response = self._client.post(
                f"{self.base_url}/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create",
                json={"records": payload_records},
                headers=self._authorized_headers(),
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LarkAPIError(
                "Failed to batch create Feishu bitable records: timeout",
                category="timeout_error",
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise LarkAPIError(
                "Failed to batch create Feishu bitable records: http error",
                category="http_error",
                status_code=exc.response.status_code if exc.response is not None else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise LarkAPIError(
                "Failed to batch create Feishu bitable records: network error",
                category="network_error",
            ) from exc
        response_payload = response.json()
        request_id = self._response_request_id(response, response_payload)
        if response_payload.get("code") != 0:
            raise LarkAPIError(
                (
                    "Failed to batch create Feishu bitable records: "
                    f"{response_payload.get('msg', 'unknown error')}"
                ),
                category="business_error",
                code=str(response_payload.get("code")),
                status_code=response.status_code,
                payload=response_payload,
            )
        data = response_payload.get("data", response_payload)
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data


def _configured_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _configured_mapping(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return any(_configured_string(item) for item in value.values())


def get_lark_runtime_status() -> LarkRuntimeStatus:
    settings = get_settings()
    app_id_configured = _configured_string(getattr(settings, "lark_app_id", None))
    app_secret_configured = _configured_string(getattr(settings, "lark_app_secret", None))
    bot_token_configured = _configured_string(getattr(settings, "lark_bot_token", None))
    verification_token_configured = _configured_string(
        getattr(settings, "lark_verification_token", None)
    )
    encrypt_key_configured = _configured_string(getattr(settings, "lark_encrypt_key", None))
    bitable_app_token_configured = _configured_string(
        getattr(settings, "lark_bitable_app_token", None)
    )
    bitable_table_id_configured = _configured_string(
        getattr(settings, "lark_bitable_table_id", None)
    )
    approval_code_configured = _configured_string(
        getattr(settings, "approval_lark_approval_code", None)
    )
    approval_user_id_configured = _configured_string(
        getattr(settings, "approval_lark_user_id", None)
    )
    approval_open_id_configured = _configured_string(
        getattr(settings, "approval_lark_open_id", None)
    )
    approval_approver_node_id_configured = _configured_string(
        getattr(settings, "approval_lark_approver_node_id", None)
    )
    approval_form_widget_ids_configured = _configured_mapping(
        getattr(settings, "approval_lark_form_widget_ids", None)
    )
    approval_approver_id_type = str(
        getattr(settings, "approval_lark_approver_id_type", "user_id") or "user_id"
    )
    approval_lark_card_enabled = bool(getattr(settings, "approval_lark_card_enabled", False))
    app_credentials_ready = app_id_configured and app_secret_configured
    notification_ready = app_credentials_ready
    native_approval_ready = (
        app_credentials_ready
        and approval_code_configured
        and (approval_user_id_configured or approval_open_id_configured)
        and approval_form_widget_ids_configured
    )
    card_approval_ready = app_credentials_ready and approval_lark_card_enabled
    approval_ready = native_approval_ready or card_approval_ready
    approval_routing_ready = card_approval_ready or approval_approver_node_id_configured
    callback_verification_ready = verification_token_configured
    callback_signature_ready = verification_token_configured and encrypt_key_configured
    bitable_ready = (
        app_credentials_ready and bitable_app_token_configured and bitable_table_id_configured
    )

    missing_for_notification = []
    if not app_id_configured:
        missing_for_notification.append("lark_app_id")
    if not app_secret_configured:
        missing_for_notification.append("lark_app_secret")

    missing_for_approval = []
    if not app_id_configured:
        missing_for_approval.append("lark_app_id")
    if not app_secret_configured:
        missing_for_approval.append("lark_app_secret")
    if not approval_lark_card_enabled:
        if not approval_code_configured:
            missing_for_approval.append("approval_lark_approval_code")
        if not approval_user_id_configured and not approval_open_id_configured:
            missing_for_approval.append("approval_lark_user_id|approval_lark_open_id")
        if not approval_form_widget_ids_configured:
            missing_for_approval.append("approval_lark_form_widget_ids")

    missing_for_approval_routing = []
    if not approval_lark_card_enabled and not approval_approver_node_id_configured:
        missing_for_approval_routing.append("approval_lark_approver_node_id")

    missing_for_callback = []
    if not verification_token_configured:
        missing_for_callback.append("lark_verification_token")
    if not encrypt_key_configured:
        missing_for_callback.append("lark_encrypt_key(optional_if_plain_callback)")

    missing_for_bitable = []
    if not app_id_configured:
        missing_for_bitable.append("lark_app_id")
    if not app_secret_configured:
        missing_for_bitable.append("lark_app_secret")
    if not bitable_app_token_configured:
        missing_for_bitable.append("lark_bitable_app_token")
    if not bitable_table_id_configured:
        missing_for_bitable.append("lark_bitable_table_id")

    return LarkRuntimeStatus(
        app_credentials_ready=app_credentials_ready,
        app_id_configured=app_id_configured,
        app_secret_configured=app_secret_configured,
        bot_token_configured=bot_token_configured,
        verification_token_configured=verification_token_configured,
        encrypt_key_configured=encrypt_key_configured,
        bitable_app_token_configured=bitable_app_token_configured,
        bitable_table_id_configured=bitable_table_id_configured,
        approval_code_configured=approval_code_configured,
        approval_user_id_configured=approval_user_id_configured,
        approval_open_id_configured=approval_open_id_configured,
        approval_approver_node_id_configured=approval_approver_node_id_configured,
        approval_form_widget_ids_configured=approval_form_widget_ids_configured,
        approval_approver_id_type=approval_approver_id_type,
        notification_ready=notification_ready,
        approval_ready=approval_ready,
        approval_routing_ready=approval_routing_ready,
        callback_verification_ready=callback_verification_ready,
        callback_signature_ready=callback_signature_ready,
        bitable_ready=bitable_ready,
        missing_for_notification=missing_for_notification,
        missing_for_approval=missing_for_approval,
        missing_for_approval_routing=missing_for_approval_routing,
        missing_for_callback=missing_for_callback,
        missing_for_bitable=missing_for_bitable,
    )


def probe_lark_connection() -> dict[str, Any]:
    status = get_lark_runtime_status()
    if not status.app_credentials_ready:
        return {
            "ok": False,
            "tenant_access_token_acquired": False,
            "expire_seconds": None,
            "expires_at": None,
            "request_id": None,
            "status_code": None,
            "error": "Lark app credentials are not fully configured",
            "error_category": "config_error",
            "error_code": None,
            "response": {},
            "status": status.to_dict(),
        }

    client = LarkClient()
    try:
        response = client.health_probe()
        return {
            "ok": True,
            "tenant_access_token_acquired": bool(response.get("token_present")),
            "expire_seconds": response.get("expire_seconds"),
            "expires_at": response.get("expires_at"),
            "request_id": response.get("request_id"),
            "status_code": response.get("status_code"),
            "error": None,
            "error_category": None,
            "error_code": None,
            "response": {
                "message": response.get("message"),
            },
            "status": status.to_dict(),
        }
    except LarkAPIError as exc:
        return {
            "ok": False,
            "tenant_access_token_acquired": False,
            "expire_seconds": None,
            "expires_at": None,
            "request_id": None,
            "status_code": exc.status_code,
            "error": str(exc),
            "error_category": exc.category,
            "error_code": exc.code,
            "response": dict(exc.payload or {}),
            "status": status.to_dict(),
        }


def build_event_signature(
    *,
    timestamp: str,
    nonce: str,
    encrypt_key: str,
    body: bytes,
) -> str:
    digest = hashlib.sha256()
    digest.update(f"{timestamp}{nonce}{encrypt_key}".encode())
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
    return hmac.compare_digest(expected, signature.lower())


def _strip_pkcs7_padding(data: bytes) -> bytes:
    if not data:
        raise LarkAPIError("Feishu event payload is empty", category="invalid_response")
    pad_size = data[-1]
    if pad_size < 1 or pad_size > 16 or data[-pad_size:] != bytes([pad_size]) * pad_size:
        raise LarkAPIError(
            "Feishu event payload has invalid padding",
            category="invalid_response",
        )
    return data[:-pad_size]


def decrypt_event_payload(encrypt: str, *, encrypt_key: str) -> dict[str, Any]:
    try:
        encrypted_bytes = base64.b64decode(encrypt)
    except Exception as exc:  # pragma: no cover
        raise LarkAPIError(
            "Failed to decode Feishu encrypted event payload",
            category="invalid_response",
        ) from exc
    if len(encrypted_bytes) <= 16:
        raise LarkAPIError(
            "Feishu encrypted event payload is too short",
            category="invalid_response",
        )

    iv = encrypted_bytes[:16]
    ciphertext = encrypted_bytes[16:]
    if len(ciphertext) % 16 != 0:
        raise LarkAPIError(
            "Feishu encrypted event payload has invalid block size",
            category="invalid_response",
        )

    key = hashlib.sha256(encrypt_key.encode()).digest()
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    unpadded = _strip_pkcs7_padding(plaintext)
    try:
        payload = json.loads(unpadded.decode("utf-8"))
    except Exception as exc:  # pragma: no cover
        raise LarkAPIError(
            "Failed to parse decrypted Feishu event payload",
            category="invalid_response",
        ) from exc
    if not isinstance(payload, dict):
        raise LarkAPIError(
            "Decrypted Feishu event payload must be a JSON object",
            category="invalid_response",
        )
    return payload
