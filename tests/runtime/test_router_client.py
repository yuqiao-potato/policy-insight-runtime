from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from policy_runtime.infrastructure.llm import router_client as router_client_module


class DummyResponse:
    def __init__(
        self,
        payload: dict | None = None,
        status_code: int = 200,
        *,
        text: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._payload = payload
        self._text = text
        self.headers = headers or {}
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "request failed",
                request=httpx.Request("POST", "https://example.com"),
                response=httpx.Response(self.status_code),
            )

    def json(self) -> dict:
        if self._text is not None:
            return json.loads(self._text)
        if self._payload is None:
            raise json.JSONDecodeError("Expecting value", "", 0)
        return self._payload

    @property
    def text(self) -> str:
        if self._text is not None:
            return self._text
        return json.dumps(self._payload or {})


class DummyHttpClient:
    def __init__(self, responses: list[DummyResponse]) -> None:
        self.responses = responses
        self.calls: list[dict] = []
        self.closed = False

    def post(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if not self.responses:
            raise AssertionError("No more dummy responses configured")
        return self.responses.pop(0)

    def close(self) -> None:
        self.closed = True


def _missing_env_file_path() -> str:
    return str(Path(__file__).resolve().parents[2] / ".env.test-missing")


def _clear_runtime_env(monkeypatch) -> None:
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", _missing_env_file_path())
    for name in (
        "PI_RUNTIME_ENV_FILE",
        "PI_LLM_PROVIDER",
        "PI_LLM_API_KEY",
        "PI_LLM_BASE_URL",
        "PI_LLM_MODEL",
        "PI_LLM_FALLBACK_ENABLED",
        "PI_LLM_FALLBACK_PROVIDER",
        "PI_LLM_FALLBACK_API_KEY",
        "PI_LLM_FALLBACK_BASE_URL",
        "PI_LLM_FALLBACK_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PI_RUNTIME_ENV_FILE", _missing_env_file_path())


def test_complete_router_prompt_posts_chat_completion_and_parses_json(monkeypatch):
    _clear_runtime_env(monkeypatch)
    monkeypatch.setenv("PI_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("PI_LLM_MODEL", "router-model")
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"decision_type":"inventory_qa","resolved_domain":"inventory",'
                                    '"answer_mode":"none","boundary_candidate":"allow",'
                                    '"data_surface":"source_inventory","focus_terms":["肯尼亚","监管机构"],'
                                    '"country_scope":["KE"],"time_scope":"none",'
                                    '"reason_short":"inventory query","confidence":0.93}'
                                )
                            }
                        }
                    ]
                }
            )
        ]
    )
    monkeypatch.setattr(router_client_module.httpx, "Client", lambda timeout: dummy_client)

    result = router_client_module.complete_router_prompt("query=肯尼亚有哪些监管机构")

    assert result["decision_type"] == "inventory_qa"
    assert result["country_scope"] == ["KE"]
    assert dummy_client.calls[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert dummy_client.calls[0]["json"]["model"] == "router-model"
    assert dummy_client.calls[0]["json"]["response_format"] == {"type": "json_object"}
    assert dummy_client.calls[0]["json"]["messages"][1]["content"] == "query=肯尼亚有哪些监管机构"
    assert dummy_client.closed is True


def test_complete_router_prompt_supports_markdown_wrapped_json(monkeypatch):
    _clear_runtime_env(monkeypatch)
    monkeypatch.setenv("PI_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("PI_LLM_BASE_URL", "https://router-llm.example.com/v1")
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    "```json\n"
                                    '{"decision_type":"capability_intro","resolved_domain":"capability_intro",'
                                    '"answer_mode":"none","boundary_candidate":"allow",'
                                    '"data_surface":"capability_catalog","focus_terms":[],"country_scope":[],'
                                    '"time_scope":"none","reason_short":"capability question","confidence":0.81}'
                                    "\n```"
                                )
                            }
                        }
                    ]
                }
            )
        ]
    )
    monkeypatch.setattr(router_client_module.httpx, "Client", lambda timeout: dummy_client)

    result = router_client_module.complete_router_prompt("query=你能做什么")

    assert result["decision_type"] == "capability_intro"
    assert dummy_client.calls[0]["url"] == "https://router-llm.example.com/v1/chat/completions"


def test_complete_router_prompt_retries_empty_stream_before_succeeding(monkeypatch):
    _clear_runtime_env(monkeypatch)
    monkeypatch.setenv("PI_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("PI_LLM_MODEL", "router-model")
    dummy_client = DummyHttpClient(
        [
            DummyResponse(
                text=(
                    'data: {"id":"","object":"chat.completion.chunk","created":0,"model":"gpt-5.4",'
                    '"system_fingerprint":"","choices":[],"usage":{"prompt_tokens":1271,'
                    '"completion_tokens":0,"total_tokens":1271}}\\n\\n'
                    "data: [DONE]\\n\\n"
                ),
                headers={"content-type": "text/event-stream"},
            ),
            DummyResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"decision_type":"inventory_qa","resolved_domain":"inventory",'
                                    '"answer_mode":"none","boundary_candidate":"allow",'
                                    '"data_surface":"source_inventory","focus_terms":["尼日利亚"],'
                                    '"country_scope":["NG"],"time_scope":"none",'
                                    '"reason_short":"inventory query","confidence":0.93}'
                                )
                            }
                        }
                    ]
                }
            ),
        ]
    )
    monkeypatch.setattr(router_client_module.httpx, "Client", lambda timeout: dummy_client)

    result = router_client_module.complete_router_prompt("query=尼日利亚的新闻源有哪些")

    assert result["decision_type"] == "inventory_qa"
    assert len(dummy_client.calls) == 2
    assert dummy_client.calls[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert dummy_client.calls[1]["url"] == "https://api.openai.com/v1/chat/completions"
    assert dummy_client.closed is True


def test_complete_router_prompt_uses_fallback_provider_when_primary_fails(monkeypatch):
    _clear_runtime_env(monkeypatch)
    monkeypatch.setenv("PI_LLM_API_KEY", "sk-primary")
    monkeypatch.setenv("PI_LLM_MODEL", "primary-router")
    monkeypatch.setenv("PI_LLM_FALLBACK_PROVIDER", "openai")
    monkeypatch.setenv("PI_LLM_FALLBACK_API_KEY", "sk-fallback")
    monkeypatch.setenv("PI_LLM_FALLBACK_BASE_URL", "https://backup-router.example.com/v1")
    monkeypatch.setenv("PI_LLM_FALLBACK_MODEL", "fallback-router")
    dummy_client = DummyHttpClient(
        [
            DummyResponse({}, status_code=503),
            DummyResponse({}, status_code=503),
            DummyResponse({}, status_code=503),
            DummyResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"decision_type":"evidence_answer","resolved_domain":"policy_event",'
                                    '"answer_mode":"briefing","boundary_candidate":"allow",'
                                    '"data_surface":"policy_events","focus_terms":["坦桑尼亚"],'
                                    '"country_scope":["TZ"],"time_scope":"recent",'
                                    '"reason_short":"recent evidence answer","confidence":0.9}'
                                )
                            }
                        }
                    ]
                }
            ),
        ]
    )
    monkeypatch.setattr(router_client_module.httpx, "Client", lambda timeout: dummy_client)

    result = router_client_module.complete_router_prompt("query=坦桑尼亚最近有什么动态")

    assert result["decision_type"] == "evidence_answer"
    assert len(dummy_client.calls) == 4
    assert dummy_client.calls[0]["json"]["model"] == "primary-router"
    assert dummy_client.calls[3]["url"] == "https://backup-router.example.com/v1/chat/completions"
    assert dummy_client.calls[3]["json"]["model"] == "fallback-router"


def test_complete_router_prompt_raises_not_implemented_without_llm_config(monkeypatch):
    _clear_runtime_env(monkeypatch)

    with pytest.raises(NotImplementedError):
        router_client_module.complete_router_prompt("query=你能做什么")
