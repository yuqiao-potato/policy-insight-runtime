from __future__ import annotations

from datetime import UTC, datetime
from time import struct_time
from typing import Any

import feedparser
import httpx

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_runtime.infrastructure.crawlers.discovery import build_discovery_rules, filter_candidate_urls, truncate_recent_urls


def _to_datetime(value: struct_time | None) -> datetime | None:
    if value is None:
        return None
    return datetime(*value[:6], tzinfo=UTC)


class RSSCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        rss_state = _rss_state(source)
        feed_url = str(crawl_config.get("feed_url") or source.base_url).strip()
        if not feed_url:
            return CrawlBatch(items=[])

        timeout = _source_timeout(crawl_config, default=self.timeout)
        headers = _request_headers(crawl_config)
        headers.update(_feed_request_headers(rss_state))

        response = self._fetch_bytes(
            feed_url,
            headers=headers or None,
            verify_tls=_bool_config(crawl_config, "verify_tls", default=True),
            use_curl_fallback=_bool_config(crawl_config, "use_curl_fallback", default=True),
            use_playwright=_bool_config(crawl_config, "use_playwright", default=False),
            timeout_override=timeout,
        )

        recent_urls_limit = _recent_urls_limit(crawl_config)
        if getattr(response, "status_code", 200) == httpx.codes.NOT_MODIFIED:
            return CrawlBatch(
                items=[],
                crawl_state={
                    "rss": _build_rss_state(
                        response=response,
                        previous_state=rss_state,
                        not_modified=True,
                        recent_urls=truncate_recent_urls(rss_state.get("recent_urls", []), recent_urls_limit=recent_urls_limit),
                    )
                },
            )

        parsed = feedparser.parse(response.content)
        rules = build_discovery_rules(crawl_config)
        metadata_rules = _rule_metadata(rules)
        items: list[CrawlItem] = []
        for entry in parsed.entries:
            entry_dict = _as_dict(entry)
            entry_url = str(entry_dict.get("link") or feed_url).strip()
            title = str(entry_dict.get("title") or "").strip()
            if not filter_candidate_urls(
                [entry_url],
                required_terms=rules.required_terms,
                blocked_terms=rules.blocked_terms,
                allow_patterns=rules.allow_patterns,
                deny_patterns=rules.deny_patterns,
            ):
                continue
            raw_html = _entry_raw_html(entry_dict, title=title, fallback_url=entry_url)
            items.append(
                CrawlItem(
                    url=entry_url,
                    canonical_url=entry_url,
                    title=title,
                    raw_html=raw_html,
                    published_at=_to_datetime(entry_dict.get("published_parsed")),
                    crawl_metadata={"feed_url": feed_url, **metadata_rules},
                )
            )
        recent_urls = truncate_recent_urls(
            [item.url for item in items],
            recent_urls_limit=recent_urls_limit,
        )
        return CrawlBatch(
            items=items,
            crawl_state={
                "rss": _build_rss_state(
                    response=response,
                    previous_state=rss_state,
                    not_modified=False,
                    recent_urls=recent_urls,
                )
            },
        )


def _as_dict(entry: Any) -> dict[str, Any]:
    if hasattr(entry, "items"):
        return dict(entry.items())
    if isinstance(entry, dict):
        return dict(entry)
    return {}


def _entry_raw_html(entry: dict[str, Any], *, title: str, fallback_url: str) -> str:
    content = entry.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict):
            value = first.get("value")
            if isinstance(value, str) and value.strip():
                return value
    summary = entry.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary
    if title:
        return f"<article><h1>{title}</h1><p>{fallback_url}</p></article>"
    return f"<article><p>{fallback_url}</p></article>"


def _request_headers(crawl_config: dict[str, Any]) -> dict[str, str] | None:
    headers = crawl_config.get("request_headers")
    if isinstance(headers, dict):
        return {str(key): str(value) for key, value in headers.items() if str(key).strip()}
    return {}


def _source_timeout(crawl_config: dict[str, Any], *, default: float) -> float:
    value = crawl_config.get("http_timeout_seconds")
    if isinstance(value, (int, float)) and float(value) > 0:
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return default
        if parsed > 0:
            return parsed
    if str(crawl_config.get("feed_url") or "").startswith("https://news.google.com/rss/search"):
        return max(default, 45.0)
    return default


def _bool_config(crawl_config: dict[str, Any], key: str, *, default: bool) -> bool:
    value = crawl_config.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return default


def _rule_metadata(rules: object) -> dict[str, object]:
    return {
        "required_terms": list(getattr(rules, "required_terms", []) or []),
        "blocked_terms": list(getattr(rules, "blocked_terms", []) or []),
        "allow_patterns": list(getattr(rules, "allow_patterns", []) or []),
        "deny_patterns": list(getattr(rules, "deny_patterns", []) or []),
    }


def _rss_state(source: RuntimeSourceRecord) -> dict[str, Any]:
    value = source.crawl_state.get("rss")
    if isinstance(value, dict):
        return dict(value)
    return {}


def _feed_request_headers(rss_state: dict[str, Any]) -> dict[str, str]:
    feed_etag = rss_state.get("feed_etag")
    feed_modified = rss_state.get("feed_modified")
    headers: dict[str, str] = {}
    if isinstance(feed_etag, str) and feed_etag.strip():
        headers["If-None-Match"] = feed_etag.strip()
    if isinstance(feed_modified, str) and feed_modified.strip():
        headers["If-Modified-Since"] = feed_modified.strip()
    return headers


def _build_response_state(
    *,
    response: object,
    previous_state: dict[str, Any],
) -> dict[str, Any]:
    headers = getattr(response, "headers", {})
    normalized_headers = (
        {str(key).lower(): str(value) for key, value in headers.items()}
        if isinstance(headers, dict)
        else {}
    )
    status_code = getattr(response, "status_code", 200)
    etag = normalized_headers.get("etag")
    if not etag and isinstance(previous_state.get("feed_etag"), str):
        etag = previous_state.get("feed_etag")
    modified = normalized_headers.get("last-modified")
    if not modified and isinstance(previous_state.get("feed_modified"), str):
        modified = previous_state.get("feed_modified")
    return {
        "feed_etag": etag,
        "feed_modified": modified,
        "feed_status_code": int(status_code),
        "last_checked_at": datetime.now(UTC).isoformat(),
    }


def _build_rss_state(
    *,
    response: object,
    previous_state: dict[str, Any],
    not_modified: bool,
    recent_urls: list[str],
) -> dict[str, Any]:
    base = _build_response_state(response=response, previous_state=previous_state)
    return {
        "feed_etag": base.get("feed_etag"),
        "feed_modified": base.get("feed_modified"),
        "feed_status_code": base.get("feed_status_code"),
        "last_checked_at": base.get("last_checked_at"),
        "not_modified": not_modified,
        "recent_urls": recent_urls,
    }


def _recent_urls_limit(crawl_config: dict[str, Any]) -> int | None:
    value = crawl_config.get("recent_urls_limit")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None
