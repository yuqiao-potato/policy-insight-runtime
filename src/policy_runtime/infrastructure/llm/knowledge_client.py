from __future__ import annotations

import json
from typing import Any

import httpx

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.llm.router_client import (
    RouterLLMUnavailableError,
    _api_base_url,
    _provider_configs,
)


def summarize_knowledge_from_events(
    query: str,
    *,
    events: list[dict[str, Any]],
) -> str:
    settings = RuntimeSettings.from_env()
    providers = _provider_configs(settings)
    if not providers:
        raise RouterLLMUnavailableError("Knowledge LLM is not configured")

    prompt = _build_knowledge_prompt(query, events=events)
    client = httpx.Client(timeout=30.0)
    last_error: Exception | None = None
    try:
        for provider in providers:
            try:
                return _post_knowledge_completion(client, provider=provider, prompt=prompt)
            except Exception as exc:
                last_error = exc
                continue
    finally:
        client.close()

    detail = str(last_error) if last_error is not None else "unknown knowledge llm failure"
    raise RouterLLMUnavailableError(detail)


def _post_knowledge_completion(
    client: httpx.Client,
    *,
    provider,
    prompt: str,
) -> str:
    response = client.post(
        f"{_api_base_url(provider)}/chat/completions",
        headers={
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json; charset=utf-8",
        },
        json={
            "model": provider.model,
            "temperature": 0.1,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are the policy-insight-runtime knowledge summarizer. "
                        "Use only the provided evidence. "
                        "Write one concise Chinese answer. "
                        "If the evidence only supports a tentative inference, explicitly say it is a 初步判断."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
        },
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise RouterLLMUnavailableError("Knowledge LLM returned a non-object response payload")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RouterLLMUnavailableError("Knowledge LLM response did not include choices")
    message = choices[0].get("message", {})
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        text_parts = [
            str(part.get("text", "")).strip()
            for part in content
            if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
        ]
        merged = "\n".join(part for part in text_parts if part).strip()
        if merged:
            return merged
    raise RouterLLMUnavailableError("Knowledge LLM response content was not a supported text format")


def _build_knowledge_prompt(query: str, *, events: list[dict[str, Any]]) -> str:
    safe_events = [
        {
            "event_id": str(event.get("event_id") or "").strip(),
            "country": str(event.get("country") or "").strip(),
            "title": str(event.get("title") or "").strip(),
            "summary": str(event.get("summary") or "").strip(),
            "source_name": str(event.get("source_name") or "").strip(),
            "source_url": str(event.get("source_url") or "").strip(),
            "published_at": str(event.get("published_at") or "").strip(),
        }
        for event in events
    ]
    return (
        "请基于以下事件证据回答用户问题，并输出一句中文知识归纳。\n"
        "要求：\n"
        "1. 只能使用给定证据，不要补充外部事实。\n"
        "2. 如果只能做弱推断，要明确写“基于当前事件证据，可初步判断……”。\n"
        "3. 不要复述“当前可归纳出的知识结论是：{summary}”这种模板。\n"
        "4. 不要输出项目实现细节。\n\n"
        f"用户问题：{query}\n"
        f"事件证据：{json.dumps(safe_events, ensure_ascii=False)}"
    )
