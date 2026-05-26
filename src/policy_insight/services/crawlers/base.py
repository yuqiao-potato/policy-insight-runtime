from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from policy_insight.core.config import get_settings

logger = logging.getLogger(__name__)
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
    collected_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    title: str | None = None
    published_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CrawlBatch:
    items: list[CrawlItem]
    crawl_state: dict[str, Any] = field(default_factory=dict)


class BaseCrawler:
    def __init__(
        self,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_seconds: float | None = None,
        max_backoff_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self.timeout = settings.crawl_http_timeout_seconds if timeout is None else timeout
        self.max_retries = max(
            0,
            settings.crawl_http_max_retries if max_retries is None else max_retries,
        )
        self.backoff_seconds = (
            settings.crawl_http_backoff_seconds if backoff_seconds is None else backoff_seconds
        )
        self.max_backoff_seconds = max(
            0.0,
            (
                settings.crawl_http_max_backoff_seconds
                if max_backoff_seconds is None
                else max_backoff_seconds
            ),
        )

    def _client(
        self,
        *,
        verify: bool = True,
        headers: dict[str, str] | None = None,
    ) -> httpx.Client:
        default_headers = {
            "User-Agent": ("PolicyInsightBot/0.1 (+https://internal.example/policy-insight-agent)")
        }
        if headers:
            default_headers.update(headers)
        return httpx.Client(
            timeout=self.timeout,
            follow_redirects=True,
            verify=verify,
            headers=default_headers,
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
        response: httpx.Response,
        *,
        previous_state: dict[str, Any] | None = None,
        checked_at: datetime | None = None,
    ) -> dict[str, Any]:
        previous_state = previous_state if isinstance(previous_state, dict) else {}
        checked_at = checked_at or datetime.now(UTC)
        state: dict[str, Any] = {
            "status_code": response.status_code,
            "checked_at": checked_at.isoformat(),
        }
        headers = getattr(response, "headers", {})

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

    def _retry_delay_seconds(self, attempt_no: int) -> float:
        if attempt_no <= 0 or self.backoff_seconds <= 0:
            return 0.0
        delay = self.backoff_seconds * (2 ** (attempt_no - 1))
        return min(delay, self.max_backoff_seconds)

    def _is_retryable_http_status(self, status_code: int) -> bool:
        return status_code in _RETRYABLE_STATUS_CODES

    def _is_retryable_exception(self, exc: Exception) -> bool:
        if isinstance(exc, httpx.HTTPStatusError):
            return self._is_retryable_http_status(exc.response.status_code)
        return isinstance(
            exc,
            (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError),
        )

    def _get_with_retries(
        self,
        client: httpx.Client,
        url: str,
        *,
        context: str,
        headers: dict[str, str] | None = None,
        allow_status_codes: set[int] | frozenset[int] | None = None,
    ) -> httpx.Response:
        total_attempts = self.max_retries + 1
        allowed = allow_status_codes or frozenset()
        for attempt_no in range(1, total_attempts + 1):
            try:
                if headers:
                    response = client.get(url, headers=headers)
                else:
                    response = client.get(url)
                if response.status_code in allowed:
                    return response
                response.raise_for_status()
                return response
            except Exception as exc:
                retryable = self._is_retryable_exception(exc)
                if not retryable or attempt_no >= total_attempts:
                    raise

                delay_seconds = self._retry_delay_seconds(attempt_no)
                logger.warning(
                    (
                        "Retrying crawl fetch after transient error: "
                        "context=%s url=%s attempt=%s/%s delay=%.2fs error=%s"
                    ),
                    context,
                    url,
                    attempt_no,
                    total_attempts,
                    delay_seconds,
                    exc,
                )
                self._sleep(delay_seconds)

        raise RuntimeError("Unreachable")
