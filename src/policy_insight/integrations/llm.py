from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Any

import httpx

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.core.metrics import (
    record_llm_provider_call,
    record_llm_provider_fallback,
    set_llm_provider_circuit_open,
)

logger = get_logger(__name__)
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


@dataclass(frozen=True, slots=True)
class LLMProviderConfig:
    role: str
    provider: str
    api_key: str
    model: str
    base_url: str | None

    @property
    def identifier(self) -> str:
        return f"{self.role}:{self.provider}:{self.model}"


@dataclass(slots=True)
class CircuitState:
    consecutive_failures: int = 0
    opened_until: datetime | None = None


@dataclass(slots=True)
class LLMProviderRuntimeStatus:
    role: str
    provider: str
    model: str
    configured: bool
    api_key_configured: bool
    base_url_configured: bool
    circuit_open: bool
    consecutive_failures: int
    opened_until: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "provider": self.provider,
            "model": self.model,
            "configured": self.configured,
            "api_key_configured": self.api_key_configured,
            "base_url_configured": self.base_url_configured,
            "circuit_open": self.circuit_open,
            "consecutive_failures": self.consecutive_failures,
            "opened_until": self.opened_until,
        }


@dataclass(slots=True)
class LLMResilienceStatus:
    fallback_enabled: bool
    circuit_breaker_enabled: bool
    degraded_processing_enabled: bool
    failure_threshold: int
    recovery_seconds: int
    providers: list[LLMProviderRuntimeStatus]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fallback_enabled": self.fallback_enabled,
            "circuit_breaker_enabled": self.circuit_breaker_enabled,
            "degraded_processing_enabled": self.degraded_processing_enabled,
            "failure_threshold": self.failure_threshold,
            "recovery_seconds": self.recovery_seconds,
            "providers": [item.to_dict() for item in self.providers],
        }


_CIRCUIT_STATES: dict[str, CircuitState] = {}
_CIRCUIT_LOCK = Lock()


def reset_llm_circuit_breakers() -> int:
    with _CIRCUIT_LOCK:
        reset_count = len(_CIRCUIT_STATES)
        for identifier, state in _CIRCUIT_STATES.items():
            if not state.opened_until:
                continue
            role, provider, _model = identifier.split(":", 2)
            set_llm_provider_circuit_open(
                provider=provider,
                provider_role=role,
                is_open=False,
            )
        _CIRCUIT_STATES.clear()
    return reset_count


def force_open_llm_circuit_breakers(
    *,
    roles: list[str] | None = None,
    duration_seconds: int = 300,
) -> dict[str, Any]:
    settings = get_settings()
    normalized_roles = {
        str(role).strip().lower() for role in (roles or ["primary"]) if str(role).strip()
    }
    effective_duration = max(1, int(duration_seconds))
    if not bool(getattr(settings, "llm_circuit_breaker_enabled", True)):
        return {
            "opened_count": 0,
            "duration_seconds": effective_duration,
            "opened": [],
        }

    client = LLMClient()
    provider_configs = [
        config for config in client._provider_configs() if config.role in normalized_roles
    ]
    if not provider_configs:
        return {
            "opened_count": 0,
            "duration_seconds": effective_duration,
            "opened": [],
        }

    opened_until = datetime.now(UTC) + timedelta(seconds=effective_duration)
    failure_threshold = max(
        1,
        int(getattr(settings, "llm_circuit_breaker_failure_threshold", 3)),
    )
    opened: list[dict[str, Any]] = []
    with _CIRCUIT_LOCK:
        for provider_config in provider_configs:
            state = client._get_circuit_state_locked(provider_config)
            state.consecutive_failures = max(state.consecutive_failures, failure_threshold)
            state.opened_until = opened_until
            set_llm_provider_circuit_open(
                provider=provider_config.provider,
                provider_role=provider_config.role,
                is_open=True,
            )
            opened.append(
                {
                    "role": provider_config.role,
                    "provider": provider_config.provider,
                    "model": provider_config.model,
                    "opened_until": opened_until,
                }
            )

    return {
        "opened_count": len(opened),
        "duration_seconds": effective_duration,
        "opened": opened,
    }


def _coerce_non_negative_int(value: object) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        result = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, result)


class LLMClient:
    def __init__(self) -> None:
        settings = get_settings()
        self.provider = getattr(settings, "llm_provider", "openai")
        self.base_url = getattr(settings, "llm_base_url", None)
        self.api_key = getattr(settings, "llm_api_key", None)
        self.model = getattr(settings, "llm_model", "gpt-4.1-mini")
        self.fallback_provider = getattr(settings, "llm_fallback_provider", None)
        self.fallback_base_url = getattr(settings, "llm_fallback_base_url", None)
        self.fallback_api_key = getattr(settings, "llm_fallback_api_key", None)
        self.fallback_model = getattr(settings, "llm_fallback_model", None)
        self.fallback_enabled = bool(getattr(settings, "llm_fallback_enabled", True))
        self.circuit_breaker_enabled = bool(getattr(settings, "llm_circuit_breaker_enabled", True))
        self.failure_threshold = max(
            1,
            int(getattr(settings, "llm_circuit_breaker_failure_threshold", 3)),
        )
        self.recovery_seconds = max(
            1,
            int(getattr(settings, "llm_circuit_breaker_recovery_seconds", 300)),
        )
        self._client = httpx.Client(timeout=30.0)
        self.last_call_metadata: dict[str, Any] = {}

    def _provider_configs(self) -> list[LLMProviderConfig]:
        providers: list[LLMProviderConfig] = []
        seen: set[tuple[str, str, str, str | None]] = set()

        def _append_provider(
            *,
            role: str,
            provider: str | None,
            api_key: str | None,
            model: str | None,
            base_url: str | None,
        ) -> None:
            normalized_provider = str(provider or "").strip().lower()
            normalized_key = str(api_key or "").strip()
            normalized_model = str(model or "").strip()
            normalized_base_url = str(base_url).strip() if base_url is not None else None
            if not normalized_provider or not normalized_key or not normalized_model:
                return
            dedupe_key = (
                normalized_provider,
                normalized_key,
                normalized_model,
                normalized_base_url,
            )
            if dedupe_key in seen:
                return
            seen.add(dedupe_key)
            providers.append(
                LLMProviderConfig(
                    role=role,
                    provider=normalized_provider,
                    api_key=normalized_key,
                    model=normalized_model,
                    base_url=normalized_base_url,
                )
            )

        _append_provider(
            role="primary",
            provider=self.provider,
            api_key=self.api_key,
            model=self.model,
            base_url=self.base_url,
        )
        if self.fallback_enabled:
            _append_provider(
                role="fallback",
                provider=self.fallback_provider or self.provider,
                api_key=self.fallback_api_key,
                model=self.fallback_model or self.model,
                base_url=self.fallback_base_url,
            )
        return providers

    def _api_base_url(self, provider_config: LLMProviderConfig) -> str:
        if provider_config.base_url:
            return provider_config.base_url.rstrip("/")
        if provider_config.provider == "openai":
            return "https://api.openai.com/v1"
        raise NotImplementedError(
            f"Provider '{provider_config.provider}' requires PI_LLM_BASE_URL for chat completions"
        )

    def _get_circuit_state_locked(self, provider_config: LLMProviderConfig) -> CircuitState:
        state = _CIRCUIT_STATES.get(provider_config.identifier)
        if state is None:
            state = CircuitState()
            _CIRCUIT_STATES[provider_config.identifier] = state
        return state

    def _circuit_is_open(self, provider_config: LLMProviderConfig) -> bool:
        if not self.circuit_breaker_enabled:
            return False
        now = datetime.now(UTC)
        with _CIRCUIT_LOCK:
            state = self._get_circuit_state_locked(provider_config)
            if state.opened_until is None:
                return False
            if state.opened_until > now:
                return True
            state.opened_until = None
            set_llm_provider_circuit_open(
                provider=provider_config.provider,
                provider_role=provider_config.role,
                is_open=False,
            )
            return False

    def _record_failure(self, provider_config: LLMProviderConfig) -> None:
        if not self.circuit_breaker_enabled:
            return
        now = datetime.now(UTC)
        with _CIRCUIT_LOCK:
            state = self._get_circuit_state_locked(provider_config)
            state.consecutive_failures += 1
            if state.consecutive_failures >= self.failure_threshold:
                state.opened_until = now + timedelta(seconds=self.recovery_seconds)
                set_llm_provider_circuit_open(
                    provider=provider_config.provider,
                    provider_role=provider_config.role,
                    is_open=True,
                )

    def _record_success(self, provider_config: LLMProviderConfig) -> None:
        if not self.circuit_breaker_enabled:
            return
        with _CIRCUIT_LOCK:
            state = self._get_circuit_state_locked(provider_config)
            state.consecutive_failures = 0
            state.opened_until = None
            set_llm_provider_circuit_open(
                provider=provider_config.provider,
                provider_role=provider_config.role,
                is_open=False,
            )

    def _extract_message_text(self, payload: dict[str, Any]) -> str:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("LLM response did not include choices")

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
        raise RuntimeError("LLM response content was not a supported text format")

    def _parse_json_content(self, content: str) -> dict[str, Any]:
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
                raise
        if not isinstance(parsed, dict):
            raise RuntimeError("LLM response JSON was not an object")
        return parsed

    def _chat_json(
        self,
        *,
        prompt_name: str,
        system_prompt: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self.last_call_metadata = {}
        providers = self._provider_configs()
        if not providers:
            raise NotImplementedError("No configured LLM providers")

        attempts: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        last_exception: Exception | None = None

        for provider_config in providers:
            if self._circuit_is_open(provider_config):
                skipped.append(
                    {
                        "provider": provider_config.provider,
                        "provider_role": provider_config.role,
                        "model": provider_config.model,
                        "reason": "circuit_open",
                    }
                )
                record_llm_provider_call(
                    call_type=prompt_name,
                    provider=provider_config.provider,
                    provider_role=provider_config.role,
                    outcome="circuit_open",
                )
                continue

            logger.info(
                "llm.chat_json.called",
                provider=provider_config.provider,
                provider_role=provider_config.role,
                model=provider_config.model,
                prompt_name=prompt_name,
            )
            attempt_started_at = time.perf_counter()
            try:
                response = self._client.post(
                    f"{self._api_base_url(provider_config)}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {provider_config.api_key}",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    json={
                        "model": provider_config.model,
                        "temperature": 0.2,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {
                                "role": "system",
                                "content": system_prompt,
                            },
                            {
                                "role": "user",
                                "content": json.dumps(payload, ensure_ascii=False),
                            },
                        ],
                    },
                )
                response.raise_for_status()
                result = response.json()
                if result.get("error"):
                    raise RuntimeError(f"LLM provider error: {result['error']}")
                usage = result.get("usage", {}) if isinstance(result, dict) else {}
                message_text = self._extract_message_text(result)
                parsed = self._parse_json_content(message_text)
            except NotImplementedError as exc:
                latency_ms = max(0, int((time.perf_counter() - attempt_started_at) * 1000))
                last_exception = exc
                attempts.append(
                    {
                        "provider": provider_config.provider,
                        "provider_role": provider_config.role,
                        "model": provider_config.model,
                        "outcome": "not_implemented",
                        "error": str(exc),
                        "latency_ms": latency_ms,
                    }
                )
                record_llm_provider_call(
                    call_type=prompt_name,
                    provider=provider_config.provider,
                    provider_role=provider_config.role,
                    outcome="not_implemented",
                )
                continue
            except Exception as exc:
                latency_ms = max(0, int((time.perf_counter() - attempt_started_at) * 1000))
                last_exception = exc
                self._record_failure(provider_config)
                attempts.append(
                    {
                        "provider": provider_config.provider,
                        "provider_role": provider_config.role,
                        "model": provider_config.model,
                        "outcome": "error",
                        "error": str(exc),
                        "latency_ms": latency_ms,
                    }
                )
                record_llm_provider_call(
                    call_type=prompt_name,
                    provider=provider_config.provider,
                    provider_role=provider_config.role,
                    outcome="error",
                )
                continue

            self._record_success(provider_config)
            latency_ms = max(0, int((time.perf_counter() - attempt_started_at) * 1000))
            attempts.append(
                {
                    "provider": provider_config.provider,
                    "provider_role": provider_config.role,
                    "model": provider_config.model,
                    "outcome": "success",
                    "input_tokens": _coerce_non_negative_int(
                        usage.get("prompt_tokens") if isinstance(usage, dict) else None
                    ),
                    "output_tokens": _coerce_non_negative_int(
                        usage.get("completion_tokens") if isinstance(usage, dict) else None
                    ),
                    "latency_ms": latency_ms,
                }
            )
            record_llm_provider_call(
                call_type=prompt_name,
                provider=provider_config.provider,
                provider_role=provider_config.role,
                outcome="success",
            )

            if provider_config.role != "primary" and providers:
                record_llm_provider_fallback(
                    call_type=prompt_name,
                    from_provider=providers[0].provider,
                    to_provider=provider_config.provider,
                )

            self.last_call_metadata = {
                "provider": provider_config.provider,
                "provider_role": provider_config.role,
                "model": provider_config.model,
                "used_fallback_provider": provider_config.role != "primary",
                "attempts": attempts,
                "skipped": skipped,
                "degraded": False,
            }
            return parsed

        self.last_call_metadata = {
            "provider": None,
            "provider_role": None,
            "model": None,
            "used_fallback_provider": False,
            "attempts": attempts,
            "skipped": skipped,
            "degraded": True,
        }

        if last_exception is not None:
            raise last_exception
        raise RuntimeError("No available LLM providers after circuit-breaker checks")

    def semantic_relevance(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="semantic_relevance",
            system_prompt=(
                "You are a policy relevance classifier for gaming compliance. "
                "Return only a JSON object with keys: is_relevant, label, countries, "
                "event_type_hint, semantic_summary, semantic_keywords. "
                "label must be one of yes, no, uncertain. countries must be ISO-like "
                "country codes from tracked_countries in the input context such as NG, KE, TZ, UG. "
                "If the article is primarily about another jurisdiction or no tracked jurisdiction "
                "is materially implicated, return label=no and countries=[]. "
                "event_type_hint must be one of: license_change, tax_change, "
                "operating_compliance, advertising_restriction, consumer_protection, "
                "aml_compliance, market_access_restriction, enforcement_penalty, other, or null."
            ),
            payload=payload,
        )

    def rag_qa(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="rag_qa",
            system_prompt=(
                "You answer gambling policy and compliance questions using only the provided "
                "context. Return only JSON with key: answer. answer must be concise Chinese. "
                "If evidence is insufficient, say so explicitly. When you reference evidence, "
                "cite the provided snippet refs such as [E1-S1] inline. If a cited event has "
                "knowledge_conflict=true, mention that the conclusion still needs manual review."
            ),
            payload=payload,
        )

    def event_match(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="event_match",
            system_prompt=(
                "You decide whether an incoming article matches an existing policy event. "
                "Return only JSON with keys: is_match, confidence, reason. "
                "confidence must be a number between 0 and 1."
            ),
            payload=payload,
        )

    def tier1_analysis(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="tier1_analysis",
            system_prompt=(
                "You are a senior compliance analyst for gambling policy monitoring. "
                "Read the event and source payload, then return only one JSON object with keys: "
                "countries, policy_type, issuing_body, summary_zh, summary_en, impact_rating, "
                "rating_reason, key_values, effective_date, source_discrepancies. "
                "countries must be an array of country codes such as NG, KE, TZ, UG. "
                "policy_type must be one of: license_change, tax_change, operating_compliance, "
                "advertising_restriction, consumer_protection, aml_compliance, "
                "market_access_restriction, enforcement_penalty, other. "
                "impact_rating must be one of: critical, high, medium, low. "
                "effective_date must be YYYY-MM-DD or null. summary_zh must be concise Chinese. "
                "key_values must be an object. source_discrepancies must be an array."
            ),
            payload=payload,
        )

    def tier2_analysis(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="tier2_analysis",
            system_prompt=(
                "You are a senior policy analyst. Return only JSON with keys: "
                "action_items, impact_analysis, risk_assessment. action_items must be an array "
                "of objects with keys: task, owner, priority, and optional reason. "
                "priority must be one of critical, high, medium, low."
            ),
            payload=payload,
        )

    def health_probe(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="health_probe",
            system_prompt=(
                "You are an operational LLM health probe. Return only one JSON object with keys: "
                "status, echo. status must be ok. echo must briefly reflect the input message."
            ),
            payload=payload,
        )

    def summarize_event_text_zh(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="summarize_event_text_zh",
            system_prompt=(
                "You rewrite one English gambling-policy event snippet into concise Chinese. "
                "Return only JSON with key: summary_zh. "
                "summary_zh must be one short Chinese sentence. "
                "Keep only factual event content. "
                "Remove article headlines, source metadata, role labels, "
                "issuing body labels, policy type labels, impact labels, and markdown."
            ),
            payload=payload,
        )

    def business_brief_zh(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._chat_json(
            prompt_name="business_brief_zh",
            system_prompt=(
                "You are a senior gambling policy analyst "
                "writing a business-facing brief in Chinese. "
                "The input contains several related recent news events as context. "
                "Return only JSON with key: brief_zh. "
                "brief_zh must be concise Chinese, 80-180 Chinese characters preferred. "
                "Focus on business implications, regulatory direction, "
                "actionable monitoring points, and material risks. "
                "Do not enumerate events one by one. "
                "Do not repeat raw source metadata, retrieval scope, or operational headings."
            ),
            payload=payload,
        )


def _runtime_status_for_slot(
    *,
    role: str,
    provider: str,
    api_key: str | None,
    model: str,
    base_url: str | None,
    circuit_breaker_enabled: bool,
) -> LLMProviderRuntimeStatus:
    normalized_provider = str(provider or "").strip().lower() or "unknown"
    normalized_model = str(model or "").strip() or "unknown"
    identifier = f"{role}:{normalized_provider}:{normalized_model}"
    now = datetime.now(UTC)
    with _CIRCUIT_LOCK:
        state = _CIRCUIT_STATES.get(identifier)
        consecutive_failures = int(state.consecutive_failures if state else 0)
        opened_until = state.opened_until if state else None
        circuit_open = bool(
            circuit_breaker_enabled and opened_until is not None and opened_until > now
        )
        if state is not None and opened_until is not None and opened_until <= now:
            state.opened_until = None
            opened_until = None
            set_llm_provider_circuit_open(
                provider=normalized_provider,
                provider_role=role,
                is_open=False,
            )

    api_key_configured = bool(str(api_key or "").strip())
    configured = (
        api_key_configured and normalized_provider != "unknown" and normalized_model != "unknown"
    )
    return LLMProviderRuntimeStatus(
        role=role,
        provider=normalized_provider,
        model=normalized_model,
        configured=configured,
        api_key_configured=api_key_configured,
        base_url_configured=bool(str(base_url or "").strip()),
        circuit_open=circuit_open,
        consecutive_failures=consecutive_failures,
        opened_until=opened_until,
    )


def get_llm_resilience_status() -> LLMResilienceStatus:
    settings = get_settings()
    fallback_enabled = bool(getattr(settings, "llm_fallback_enabled", True))
    circuit_breaker_enabled = bool(getattr(settings, "llm_circuit_breaker_enabled", True))
    primary_provider = str(getattr(settings, "llm_provider", "openai") or "openai")
    primary_model = str(getattr(settings, "llm_model", "gpt-4.1-mini") or "gpt-4.1-mini")

    providers = [
        _runtime_status_for_slot(
            role="primary",
            provider=primary_provider,
            api_key=getattr(settings, "llm_api_key", None),
            model=primary_model,
            base_url=getattr(settings, "llm_base_url", None),
            circuit_breaker_enabled=circuit_breaker_enabled,
        )
    ]

    fallback_config_present = any(
        bool(str(getattr(settings, name, None) or "").strip())
        for name in (
            "llm_fallback_provider",
            "llm_fallback_api_key",
            "llm_fallback_base_url",
            "llm_fallback_model",
        )
    )
    if fallback_enabled and fallback_config_present:
        providers.append(
            _runtime_status_for_slot(
                role="fallback",
                provider=getattr(settings, "llm_fallback_provider", None) or primary_provider,
                api_key=getattr(settings, "llm_fallback_api_key", None),
                model=getattr(settings, "llm_fallback_model", None) or primary_model,
                base_url=getattr(settings, "llm_fallback_base_url", None),
                circuit_breaker_enabled=circuit_breaker_enabled,
            )
        )

    return LLMResilienceStatus(
        fallback_enabled=fallback_enabled,
        circuit_breaker_enabled=circuit_breaker_enabled,
        degraded_processing_enabled=bool(
            getattr(settings, "llm_degraded_processing_enabled", True)
        ),
        failure_threshold=max(
            1,
            int(getattr(settings, "llm_circuit_breaker_failure_threshold", 3)),
        ),
        recovery_seconds=max(
            1,
            int(getattr(settings, "llm_circuit_breaker_recovery_seconds", 300)),
        ),
        providers=providers,
    )


def probe_llm_connection(message: str = "policy_insight health probe") -> dict[str, Any]:
    client = LLMClient()
    payload = {
        "message": message,
        "requested_at": datetime.now(UTC).isoformat(),
    }
    try:
        response = client.health_probe(payload)
        metadata = dict(getattr(client, "last_call_metadata", {}) or {})
        return {
            "ok": True,
            "provider": metadata.get("provider"),
            "provider_role": metadata.get("provider_role"),
            "model": metadata.get("model"),
            "used_fallback_provider": bool(metadata.get("used_fallback_provider", False)),
            "degraded": bool(metadata.get("degraded", False)),
            "error": None,
            "response": response if isinstance(response, dict) else {},
            "attempts": list(metadata.get("attempts", [])),
            "skipped": list(metadata.get("skipped", [])),
        }
    except Exception as exc:
        metadata = dict(getattr(client, "last_call_metadata", {}) or {})
        return {
            "ok": False,
            "provider": metadata.get("provider"),
            "provider_role": metadata.get("provider_role"),
            "model": metadata.get("model"),
            "used_fallback_provider": bool(metadata.get("used_fallback_provider", False)),
            "degraded": bool(metadata.get("degraded", True)),
            "error": str(exc),
            "response": {},
            "attempts": list(metadata.get("attempts", [])),
            "skipped": list(metadata.get("skipped", [])),
        }
