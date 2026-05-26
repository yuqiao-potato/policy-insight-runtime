from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from policy_runtime.infrastructure.config import RuntimeSettings


class LarkAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        request_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.request_id = request_id
        self.payload = payload or {}


class LarkClient:
    def __init__(
        self,
        *,
        settings: RuntimeSettings | None = None,
        http_client: Any | None = None,
    ) -> None:
        self._settings = settings or RuntimeSettings.from_env()
        self._client = http_client or httpx.Client(timeout=10.0)
        runtime_domain = str(self._settings.lark_domain or "").strip() or "https://open.feishu.cn"
        self._base_url = f"{runtime_domain.rstrip('/')}/open-apis"
        self._tenant_access_token: str | None = None
        self._tenant_access_token_expires_at: datetime | None = None

    def _request_id_from_response(
        self,
        response: Any,
        payload: dict[str, Any],
    ) -> str | None:
        return (
            response.headers.get("x-request-id")
            or response.headers.get("x-tt-logid")
            or payload.get("request_id")
            or payload.get("log_id")
        )

    def _json_payload(self, response: Any) -> dict[str, Any]:
        payload = response.json()
        if isinstance(payload, dict):
            return payload
        return {}

    def _raise_for_error_response(self, response: Any, default_message: str) -> None:
        payload = self._json_payload(response)
        request_id = self._request_id_from_response(response, payload)
        message = payload.get("msg")
        if not isinstance(message, str) or not message.strip():
            message = default_message
        raise LarkAPIError(
            message,
            code=str(payload.get("code")) if payload.get("code") is not None else None,
            status_code=getattr(response, "status_code", None),
            request_id=request_id,
            payload=payload,
        )

    def _token_is_stale(self) -> bool:
        if self._tenant_access_token is None or self._tenant_access_token_expires_at is None:
            return True
        return datetime.now(UTC) >= self._tenant_access_token_expires_at - timedelta(minutes=5)

    def _request_tenant_access_token(self) -> str:
        response = self._client.post(
            f"{self._base_url}/auth/v3/tenant_access_token/internal",
            json={
                "app_id": self._settings.lark_app_id,
                "app_secret": self._settings.lark_app_secret,
            },
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        if getattr(response, "status_code", 200) >= 400:
            self._raise_for_error_response(
                response,
                "Failed to get tenant access token: http error",
            )
        payload = self._json_payload(response)
        request_id = self._request_id_from_response(response, payload)
        if payload.get("code") != 0:
            raise LarkAPIError(
                f"Failed to get tenant access token: {payload.get('msg', 'unknown error')}",
                code=str(payload.get("code")),
                status_code=response.status_code,
                request_id=request_id,
                payload=payload,
            )

        token = payload.get("tenant_access_token")
        if not token:
            raise LarkAPIError(
                "Failed to get tenant access token: token missing from response",
                status_code=response.status_code,
                request_id=request_id,
                payload=payload,
            )

        expire_seconds = max(1, int(payload.get("expire", 7200)))
        self._tenant_access_token = str(token)
        self._tenant_access_token_expires_at = datetime.now(UTC) + timedelta(
            seconds=expire_seconds
        )
        return self._tenant_access_token

    def _tenant_token(self) -> str:
        if self._token_is_stale():
            return self._request_tenant_access_token()
        return self._tenant_access_token

    def _authorized_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._tenant_token()}",
            "Content-Type": "application/json; charset=utf-8",
        }

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = self._client.request(
            method,
            f"{self._base_url}{path}",
            headers=kwargs.pop("headers", self._authorized_headers()),
            **kwargs,
        )
        if getattr(response, "status_code", 200) >= 400:
            self._raise_for_error_response(response, f"Failed Lark request: {method} {path}")
        payload = self._json_payload(response)
        request_id = self._request_id_from_response(response, payload)
        if payload.get("code") != 0:
            raise LarkAPIError(
                f"Failed Lark request: {payload.get('msg', 'unknown error')}",
                code=str(payload.get('code')) if payload.get("code") is not None else None,
                status_code=response.status_code,
                request_id=request_id,
                payload=payload,
            )
        data = payload.get("data") or {}
        if not isinstance(data, dict):
            data = {"data": data}
        if request_id is not None:
            data["request_id"] = request_id
        data["status_code"] = response.status_code
        return data

    def _post_message(
        self,
        *,
        receive_id: str,
        msg_type: str,
        content: dict[str, Any],
        receive_id_type: str,
    ) -> dict[str, Any]:
        response = self._client.post(
            f"{self._base_url}/im/v1/messages",
            params={"receive_id_type": receive_id_type},
            json={
                "receive_id": receive_id,
                "msg_type": msg_type,
                "content": json.dumps(content, ensure_ascii=False),
            },
            headers={
                "Authorization": f"Bearer {self._tenant_token()}",
                "Content-Type": "application/json; charset=utf-8",
            },
        )
        if getattr(response, "status_code", 200) >= 400:
            self._raise_for_error_response(response, "Failed to send Lark message: http error")
        payload = self._json_payload(response)
        request_id = self._request_id_from_response(response, payload)
        if payload.get("code") != 0:
            raise LarkAPIError(
                f"Failed to send Lark message: {payload.get('msg', 'unknown error')}",
                code=str(payload.get("code")),
                status_code=response.status_code,
                request_id=request_id,
                payload=payload,
            )

        data = payload.get("data") or {}
        result = {
            "message_id": data.get("message_id"),
            "status_code": response.status_code,
            "message": payload.get("msg"),
        }
        if request_id is not None:
            result["request_id"] = request_id
        return result

    def send_text(
        self,
        receive_id: str,
        text: str,
        receive_id_type: str = "chat_id",
    ) -> dict[str, Any]:
        return self._post_message(
            receive_id=receive_id,
            msg_type="text",
            content={"text": text},
            receive_id_type=receive_id_type,
        )

    def send_card(
        self,
        receive_id: str,
        card: dict[str, Any],
        receive_id_type: str = "chat_id",
    ) -> dict[str, Any]:
        return self._post_message(
            receive_id=receive_id,
            msg_type="interactive",
            content=card,
            receive_id_type=receive_id_type,
        )

    def list_bitable_tables(
        self,
        *,
        app_token: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if page_token:
            params["page_token"] = page_token
        return self._request(
            "GET",
            f"/bitable/v1/apps/{app_token}/tables",
            params=params,
        )

    def create_bitable_table(
        self,
        *,
        app_token: str,
        name: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables",
            json={"table": {"name": name}},
        )

    def list_bitable_fields(
        self,
        *,
        app_token: str,
        table_id: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if page_token:
            params["page_token"] = page_token
        return self._request(
            "GET",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
            params=params,
        )

    def create_bitable_field(
        self,
        *,
        app_token: str,
        table_id: str,
        field_name: str,
        field_type: int,
        property: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"field_name": field_name, "type": int(field_type)}
        if property:
            payload["property"] = dict(property)
        return self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
            json=payload,
        )

    def delete_bitable_field(
        self,
        *,
        app_token: str,
        table_id: str,
        field_id: str,
    ) -> dict[str, Any]:
        return self._request(
            "DELETE",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields/{field_id}",
        )

    def search_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        filter_payload: dict[str, Any] | None = None,
        page_size: int = 20,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if filter_payload:
            payload["filter"] = dict(filter_payload)
        return self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/search",
            json=payload,
        )

    def list_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        page_size: int = 200,
        page_token: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if page_token:
            params["page_token"] = page_token
        return self._request(
            "GET",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
            params=params,
        )

    def create_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
            json={"fields": dict(fields)},
        )

    def update_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
            json={"fields": dict(fields)},
        )

    def delete_bitable_record(
        self,
        *,
        app_token: str,
        table_id: str,
        record_id: str,
    ) -> dict[str, Any]:
        return self._request(
            "DELETE",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
        )

    def batch_delete_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        record_ids: list[str],
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_delete",
            json={"records": [str(record_id) for record_id in list(record_ids)]},
        )

    def batch_create_bitable_records(
        self,
        *,
        app_token: str,
        table_id: str,
        records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload_records = [{"fields": dict(record)} for record in list(records)]
        return self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create",
            json={"records": payload_records},
        )

    def add_drive_member(
        self,
        *,
        token: str,
        type_: str,
        member_id: str,
        member_type: str = "openid",
        perm: str = "full_access",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/drive/v1/permissions/{token}/members",
            params={"type": type_},
            json={
                "member_id": member_id,
                "member_type": member_type,
                "perm": perm,
            },
        )
