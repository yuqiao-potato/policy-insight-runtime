from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from policy_runtime.infrastructure.config import RuntimeSettings


_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)
_RETRYABLE_STATUS_CODES = {408, 409, 425, 429, 500, 502, 503, 504}
_ROUTER_PROVIDER_MAX_ATTEMPTS = 3


class RouterLLMUnavailableError(NotImplementedError):
    """Raised when no configured router LLM provider can return a usable result."""


@dataclass(frozen=True, slots=True)
class RouterProviderConfig:
    role: str
    provider: str
    api_key: str
    model: str
    base_url: str | None


def _provider_configs(settings: RuntimeSettings) -> list[RouterProviderConfig]:
    providers: list[RouterProviderConfig] = []
    seen: set[tuple[str, str, str, str | None]] = set()

    def _append(
        *,
        role: str,
        provider: str | None,
        api_key: str | None,
        model: str | None,
        base_url: str | None,
    ) -> None:
        normalized_provider = str(provider or "").strip().casefold()
        normalized_api_key = str(api_key or "").strip()
        normalized_model = str(model or "").strip()
        normalized_base_url = str(base_url or "").strip() or None
        if not normalized_provider or not normalized_api_key or not normalized_model:
            return
        dedupe_key = (
            normalized_provider,
            normalized_api_key,
            normalized_model,
            normalized_base_url,
        )
        if dedupe_key in seen:
            return
        seen.add(dedupe_key)
        providers.append(
            RouterProviderConfig(
                role=role,
                provider=normalized_provider,
                api_key=normalized_api_key,
                model=normalized_model,
                base_url=normalized_base_url,
            )
        )

    _append(
        role="primary",
        provider=settings.llm_provider,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        base_url=settings.llm_base_url,
    )
    if settings.llm_fallback_enabled:
        _append(
            role="fallback",
            provider=settings.llm_fallback_provider or settings.llm_provider,
            api_key=settings.llm_fallback_api_key,
            model=settings.llm_fallback_model or settings.llm_model,
            base_url=settings.llm_fallback_base_url,
        )
    return providers


def _api_base_url(provider: RouterProviderConfig) -> str:
    if provider.base_url:
        return provider.base_url.rstrip("/")
    if provider.provider == "openai":
        return "https://api.openai.com/v1"
    raise RouterLLMUnavailableError(
        f"Provider '{provider.provider}' requires PI_LLM_BASE_URL for router chat completions"
    )


def _extract_message_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RouterLLMUnavailableError("Router LLM response did not include choices")

    message = choices[0].get("message", {})
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts = [
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
        ]
        if text_parts:
            return "\n".join(part for part in text_parts if part)
    raise RouterLLMUnavailableError("Router LLM response content was not a supported text format")


def _extract_streamed_message_text(body: str) -> str:
    text_parts: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            raise RouterLLMUnavailableError("Router LLM streamed response chunk was not valid JSON") from None
        choices = payload.get("choices")
        if not isinstance(choices, list):
            continue
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            if "delta" in choice and isinstance(choice["delta"], dict):
                content = choice["delta"].get("content")
            else:
                message = choice.get("message", {})
                content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, str) and content:
                text_parts.append(content)
            elif isinstance(content, list):
                text_parts.extend(
                    str(part.get("text", ""))
                    for part in content
                    if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
                )
    merged = "".join(part for part in text_parts if part).strip()
    if merged:
        return merged
    raise RouterLLMUnavailableError("Router LLM returned an empty streamed response")


def _parse_json_content(content: str) -> dict[str, Any]:
    stripped = content.strip()
    match = _JSON_BLOCK_RE.search(stripped)
    candidate = match.group(1) if match else stripped
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(candidate[start : end + 1])
        else:
            raise RouterLLMUnavailableError("Router LLM response was not valid JSON") from None
    if not isinstance(parsed, dict):
        raise RouterLLMUnavailableError("Router LLM response JSON was not an object")
    return parsed


def _parse_response_payload(response: httpx.Response) -> dict[str, Any]:
    content_type = str(response.headers.get("content-type", "")).casefold()
    raw_text = response.text
    if content_type.startswith("text/event-stream") or raw_text.lstrip().startswith("data:"):
        return _parse_json_content(_extract_streamed_message_text(raw_text))
    try:
        payload = response.json()
    except json.JSONDecodeError:
        snippet = raw_text.strip().replace("\n", " ")[:200]
        raise RouterLLMUnavailableError(
            f"Router LLM returned non-JSON response: {snippet or '<empty>'}"
        ) from None
    if not isinstance(payload, dict):
        raise RouterLLMUnavailableError("Router LLM returned a non-object response payload")
    if payload.get("error"):
        raise RouterLLMUnavailableError(f"Router LLM provider error: {payload['error']}")
    return _parse_json_content(_extract_message_text(payload))


def _is_retryable_provider_error(exc: Exception) -> bool:
    if isinstance(exc, RouterLLMUnavailableError):
        return True
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code if exc.response is not None else None
        return status_code in _RETRYABLE_STATUS_CODES
    return False


def _post_with_retries(
    client: httpx.Client,
    *,
    provider: RouterProviderConfig,
    prompt: str,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(_ROUTER_PROVIDER_MAX_ATTEMPTS):
        try:
            return _post_chat_completion(client, provider=provider, prompt=prompt)
        except Exception as exc:
            last_error = exc
            if attempt >= _ROUTER_PROVIDER_MAX_ATTEMPTS - 1 or not _is_retryable_provider_error(exc):
                raise
            time.sleep(0.25 * (attempt + 1))
    detail = str(last_error) if last_error is not None else "unknown router llm failure"
    raise RouterLLMUnavailableError(detail)


def _post_chat_completion(
    client: httpx.Client,
    *,
    provider: RouterProviderConfig,
    prompt: str,
) -> dict[str, Any]:
    response = client.post(
        f"{_api_base_url(provider)}/chat/completions",
        headers={
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json; charset=utf-8",
        },
        json={
            "model": provider.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": "You are the policy-insight-runtime master router. Return JSON only.",
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
        },
    )
    response.raise_for_status()
    return _parse_response_payload(response)


def complete_router_prompt(prompt: str) -> dict[str, Any]:
    settings = RuntimeSettings.from_env()
    providers = _provider_configs(settings)
    if not providers:
        raise RouterLLMUnavailableError("Router LLM is not configured")

    client = httpx.Client(timeout=30.0)
    last_error: Exception | None = None
    try:
        for provider in providers:
            try:
                return _post_with_retries(client, provider=provider, prompt=prompt)
            except Exception as exc:
                last_error = exc
                continue
    finally:
        client.close()

    detail = str(last_error) if last_error is not None else "unknown router llm failure"
    raise RouterLLMUnavailableError(detail)
