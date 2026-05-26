import json

import httpx
import pytest

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.lark.client import LarkAPIError, LarkClient


class DummyResponse:
    def __init__(self, payload: dict, status_code: int = 200, headers: dict | None = None) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "request failed",
                request=httpx.Request("POST", "https://open.feishu.cn"),
                response=httpx.Response(self.status_code),
            )

    def json(self) -> dict:
        return self._payload


class DummyHttpClient:
    def __init__(self, responses: list[DummyResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url: str, **kwargs):
        self.calls.append({"method": "POST", "url": url, **kwargs})
        if not self.responses:
            raise AssertionError("No more dummy responses configured")
        return self.responses.pop(0)

    def request(self, method: str, url: str, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        if not self.responses:
            raise AssertionError("No more dummy responses configured")
        return self.responses.pop(0)


def _settings() -> RuntimeSettings:
    return RuntimeSettings(
        lark_app_id="cli_runtime",
        lark_app_secret="secret_runtime",
    )


def test_send_card_fetches_token_then_posts_interactive_message() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                },
                headers={"x-tt-logid": "token-request-1"},
            ),
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "data": {"message_id": "om_xxx"},
                },
                headers={"x-request-id": "message-request-1"},
            ),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)
    payload = client.send_card("chat-1", {"header": {"title": "hello"}}, receive_id_type="chat_id")

    assert payload == {
        "message_id": "om_xxx",
        "request_id": "message-request-1",
        "status_code": 200,
        "message": "ok",
    }
    assert len(dummy_client.calls) == 2
    assert dummy_client.calls[0]["url"].endswith("/auth/v3/tenant_access_token/internal")
    assert dummy_client.calls[0]["json"] == {
        "app_id": "cli_runtime",
        "app_secret": "secret_runtime",
    }
    assert dummy_client.calls[1]["url"].endswith("/im/v1/messages")
    assert dummy_client.calls[1]["params"] == {"receive_id_type": "chat_id"}
    assert dummy_client.calls[1]["headers"]["Authorization"] == "Bearer tenant-token-1"
    assert dummy_client.calls[1]["json"] == {
        "receive_id": "chat-1",
        "msg_type": "interactive",
        "content": json.dumps({"header": {"title": "hello"}}, ensure_ascii=False),
    }


def test_token_is_reused_on_consecutive_sends() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse({"code": 0, "msg": "ok", "data": {"message_id": "om_1"}}),
            DummyResponse({"code": 0, "msg": "ok", "data": {"message_id": "om_2"}}),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)

    first = client.send_card("chat-1", {"header": {"title": "hello"}}, receive_id_type="chat_id")
    second = client.send_card("chat-2", {"header": {"title": "world"}}, receive_id_type="chat_id")

    assert first["message_id"] == "om_1"
    assert second["message_id"] == "om_2"
    assert len(dummy_client.calls) == 3
    assert dummy_client.calls[0]["url"].endswith("/auth/v3/tenant_access_token/internal")
    assert dummy_client.calls[1]["url"].endswith("/im/v1/messages")
    assert dummy_client.calls[2]["url"].endswith("/im/v1/messages")


def test_business_error_raises_typed_exception() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse(
                {"code": 230035, "msg": "Send Message Permission deny."},
                headers={"x-request-id": "message-request-err"},
            ),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)

    with pytest.raises(LarkAPIError) as exc_info:
        client.send_card("chat-1", {"header": {"title": "hello"}}, receive_id_type="chat_id")

    assert "Send Message Permission deny." in str(exc_info.value)
    assert exc_info.value.code == "230035"
    assert exc_info.value.request_id == "message-request-err"


def test_send_text_posts_text_with_caller_provided_receive_id_type() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse(
                {"code": 0, "msg": "ok", "data": {"message_id": "om_text_1"}},
                headers={"x-request-id": "message-request-text"},
            ),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)
    payload = client.send_text("ou_123", "hello world", receive_id_type="open_id")

    assert payload == {
        "message_id": "om_text_1",
        "request_id": "message-request-text",
        "status_code": 200,
        "message": "ok",
    }
    assert dummy_client.calls[1]["params"] == {"receive_id_type": "open_id"}
    assert dummy_client.calls[1]["json"] == {
        "receive_id": "ou_123",
        "msg_type": "text",
        "content": json.dumps({"text": "hello world"}, ensure_ascii=False),
    }


def test_http_error_response_raises_typed_exception_with_request_metadata() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse(
                {"code": 99991663, "msg": "rate limited"},
                status_code=429,
                headers={"x-request-id": "message-request-429"},
            ),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)

    with pytest.raises(LarkAPIError) as exc_info:
        client.send_text("ou_123", "hello world", receive_id_type="open_id")

    assert "rate limited" in str(exc_info.value)
    assert exc_info.value.code == "99991663"
    assert exc_info.value.status_code == 429
    assert exc_info.value.request_id == "message-request-429"
    assert exc_info.value.payload == {"code": 99991663, "msg": "rate limited"}


def test_lark_client_uses_configured_domain_for_api_calls() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse({"code": 0, "msg": "ok", "data": {"message_id": "om_1"}}),
        ]
    )

    client = LarkClient(
        settings=RuntimeSettings(
            lark_app_id="cli_runtime",
            lark_app_secret="secret_runtime",
            lark_domain="https://open.larksuite.com",
        ),
        http_client=dummy_client,
    )
    client.send_text("ou_123", "hello world", receive_id_type="open_id")

    assert dummy_client.calls[0]["url"].startswith(
        "https://open.larksuite.com/open-apis/auth/v3/tenant_access_token/internal"
    )
    assert dummy_client.calls[1]["url"].startswith(
        "https://open.larksuite.com/open-apis/im/v1/messages"
    )


def test_batch_delete_bitable_records_posts_string_record_ids() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse({"code": 0, "msg": "ok", "data": {"records": []}}),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)
    payload = client.batch_delete_bitable_records(
        app_token="bit_app_123",
        table_id="tbl_123",
        record_ids=["rec_1", "rec_2"],
    )

    assert payload["status_code"] == 200
    assert dummy_client.calls[1]["method"] == "POST"
    assert dummy_client.calls[1]["url"].endswith(
        "/bitable/v1/apps/bit_app_123/tables/tbl_123/records/batch_delete"
    )
    assert dummy_client.calls[1]["json"] == {"records": ["rec_1", "rec_2"]}


def test_delete_bitable_field_uses_delete_endpoint() -> None:
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "code": 0,
                    "msg": "ok",
                    "tenant_access_token": "tenant-token-1",
                    "expire": 7200,
                }
            ),
            DummyResponse({"code": 0, "msg": "ok", "data": {}}),
        ]
    )

    client = LarkClient(settings=_settings(), http_client=dummy_client)
    payload = client.delete_bitable_field(
        app_token="bit_app_123",
        table_id="tbl_123",
        field_id="fld_123",
    )

    assert payload["status_code"] == 200
    assert dummy_client.calls[1]["method"] == "DELETE"
    assert dummy_client.calls[1]["url"].endswith(
        "/bitable/v1/apps/bit_app_123/tables/tbl_123/fields/fld_123"
    )
