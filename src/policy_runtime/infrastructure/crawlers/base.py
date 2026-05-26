from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.crawlers.fetch import fetch_document, fetch_bytes

_RETRYABLE_STATUS_CODES = frozenset(
    {
        httpx.codes.REQUEST_TIMEOUT,
        httpx.codes.TOO_EARLY,
        httpx.codes.TOO_MANY_REQUESTS,
        httpx.codes.INTERNAL_SERVER_ERROR,
        httpx.codes.BAD_GATEWAY,
        httpx.codes.SERVICE_UNAVAILABLE,
        httpx.codes.GATEWAY_TIMEOUT,
    }
)


@dataclass(slots=True)
class CrawlItem:
    url: str
    raw_html: str
    canonical_url: str | None = None
    title: str = ""
    published_at: datetime | None = None
    collected_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    crawl_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CrawlBatch:
    items: list[CrawlItem]
    crawl_state: dict[str, Any] = field(default_factory=dict)


class BaseCrawler(ABC):
    def __init__(
        self,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_seconds: float | None = None,
        max_backoff_seconds: float | None = None,
    ) -> None:
        settings = RuntimeSettings.from_env()
        self.timeout = settings.runtime_crawl_http_timeout_seconds if timeout is None else timeout
        self.max_retries = max(
            0,
            settings.runtime_crawl_http_max_retries if max_retries is None else max_retries,
        )
        self.backoff_seconds = (
            settings.runtime_crawl_http_backoff_seconds if backoff_seconds is None else backoff_seconds
        )
        self.max_backoff_seconds = max(
            0.0,
            (
                settings.runtime_crawl_http_max_backoff_seconds
                if max_backoff_seconds is None
                else max_backoff_seconds
            ),
        )

    @abstractmethod
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        raise NotImplementedError

    def _client(self, *, headers: dict[str, str] | None = None) -> httpx.Client:
        request_headers = {
            "User-Agent": "policy-runtime-crawler/0.1",
            "Accept": "*/*",
        }
        if headers:
            request_headers.update(headers)
        return httpx.Client(
            timeout=self.timeout,
            follow_redirects=True,
            headers=request_headers,
            trust_env=False,
        )

    def _fetch_document(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        verify_tls: bool = True,
        use_curl_fallback: bool = False,
        use_playwright: bool = False,
        timeout_override: float | None = None,
    ):
        timeout = self._source_timeout(url, headers=headers, params=params, override=timeout_override)
        return fetch_document(
            url,
            timeout=timeout,
            verify_tls=verify_tls,
            use_curl_fallback=use_curl_fallback,
            use_playwright=use_playwright,
            request_headers=headers,
            params=params,
        )

    def _fetch_bytes(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        verify_tls: bool = True,
        use_curl_fallback: bool = False,
        use_playwright: bool = False,
        timeout_override: float | None = None,
    ):
        timeout = self._source_timeout(url, headers=headers, params=params, override=timeout_override)
        return fetch_bytes(
            url,
            timeout=timeout,
            verify_tls=verify_tls,
            use_curl_fallback=use_curl_fallback,
            use_playwright=use_playwright,
            request_headers=headers,
            params=params,
        )

    def _source_timeout(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        override: float | None = None,
    ) -> float:
        _ = (url, headers, params)
        if isinstance(override, (int, float)) and float(override) > 0:
            return float(override)
        return self.timeout

    def _get_with_retries(
        self,
        client: httpx.Client,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        allow_status_codes: set[int] | frozenset[int] | None = None,
        **request_kwargs: object,
    ) -> httpx.Response:
        allowed = allow_status_codes or frozenset()
        attempts = self.max_retries + 1
        for attempt in range(1, attempts + 1):
            try:
                response = client.get(url, headers=headers, **request_kwargs)
                if response.status_code in allowed:
                    return response
                response.raise_for_status()
                return response
            except Exception as exc:
                if attempt >= attempts or not self._is_retryable_exception(exc):
                    raise
                self._sleep(self._retry_delay_seconds(attempt))
        raise RuntimeError("unreachable")

    def _retry_delay_seconds(self, attempt_no: int) -> float:
        if attempt_no <= 0 or self.backoff_seconds <= 0:
            return 0.0
        return min(self.backoff_seconds * (2 ** (attempt_no - 1)), self.max_backoff_seconds)

    def _is_retryable_exception(self, exc: Exception) -> bool:
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code in _RETRYABLE_STATUS_CODES
        return isinstance(
            exc,
            (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError),
        )

    def _sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def _conditional_request_headers(self, cached_state: dict[str, Any] | None) -> dict[str, str]:
        if not isinstance(cached_state, dict):
            return {}

        headers: dict[str, str] = {}
        etag = cached_state.get("etag")
        if isinstance(etag, str) and etag.strip():
            headers["If-None-Match"] = etag.strip()

        modified = cached_state.get("modified")
        if isinstance(modified, str) and modified.strip():
            headers["If-Modified-Since"] = modified.strip()
        return headers

    def _conditional_response_state(
        self,
        response: object,
        *,
        previous_state: dict[str, Any] | None = None,
        checked_at: datetime | None = None,
    ) -> dict[str, Any]:
        previous_state = previous_state if isinstance(previous_state, dict) else {}
        checked_at = checked_at or datetime.now(UTC)
        headers = _response_headers(response)
        status_code = _response_status_code(response)
        state: dict[str, Any] = {
            "status_code": status_code,
            "checked_at": checked_at.isoformat(),
        }

        etag = headers.get("etag")
        if not etag and isinstance(previous_state.get("etag"), str):
            etag = previous_state["etag"]
        if isinstance(etag, str) and etag.strip():
            state["etag"] = etag.strip()

        modified = headers.get("last-modified")
        if not modified and isinstance(previous_state.get("modified"), str):
            modified = previous_state["modified"]
        if isinstance(modified, str) and modified.strip():
            state["modified"] = modified.strip()

        return state


def _response_headers(response: object) -> dict[str, str]:
    headers = getattr(response, "headers", {})
    if isinstance(headers, dict):
        return {str(key).lower(): str(value) for key, value in headers.items()}
    return {}


def _response_status_code(response: object) -> int:
    value = getattr(response, "status_code", 200)
    try:
        return int(value)
    except (TypeError, ValueError):
        return 200
