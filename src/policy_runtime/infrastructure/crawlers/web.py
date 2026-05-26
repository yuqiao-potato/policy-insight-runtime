from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
import httpx

from bs4 import BeautifulSoup

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_runtime.infrastructure.crawlers.discovery import (
    build_discovery_rules,
    discover_article_urls_from_list_page,
    filter_candidate_urls,
    truncate_recent_urls,
    url_condition_map,
)


class WebCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        discovery_rules = build_discovery_rules(crawl_config)
        metadata_rules = _rule_metadata(discovery_rules)
        items: list[CrawlItem] = []
        timeout = _source_timeout(crawl_config, default=self.timeout)
        web_state = _web_state(source)

        if _looks_like_list_page(crawl_config):
            article_urls, web_crawl_state = _discover_stateful_article_urls(
                self,
                source,
                crawl_config,
                web_state=web_state,
                timeout=timeout,
                discovery_rules=discovery_rules,
            )
            article_condition_map = url_condition_map(web_state.get("article_conditions"))
            for article_url in article_urls:
                article_headers = dict(_request_headers(crawl_config) or {})
                previous_article_state = article_condition_map.get(article_url, {})
                article_headers.update(self._conditional_request_headers(previous_article_state))
                article_document = self._fetch_document(
                    article_url,
                    headers=article_headers or None,
                    verify_tls=_bool_config(crawl_config, "verify_tls", default=True),
                    use_curl_fallback=_bool_config(crawl_config, "use_curl_fallback", default=True),
                    use_playwright=_bool_config(crawl_config, "use_playwright", default=False),
                    timeout_override=timeout,
                )
                response_url = article_document.url
                response_headers = dict(article_document.headers or {})
                web_crawl_state["article_conditions"][response_url] = _conditional_state_for_document(
                    self,
                    document=article_document,
                    previous_state=previous_article_state,
                )
                items.append(
                    CrawlItem(
                        url=response_url,
                        canonical_url=response_url,
                        title=_extract_title(article_document.text),
                        raw_html=article_document.text,
                        published_at=_extract_published_at(article_document.text),
                        crawl_metadata={
                            "content_type": response_headers.get("content-type", ""),
                            "source_url": article_url,
                            **metadata_rules,
                        },
                    )
                )
            return CrawlBatch(items=items, crawl_state={"web": web_crawl_state})

        urls = _candidate_urls(source, crawl_config)

        for url in urls:
            document = self._fetch_document(
                url,
                headers=_request_headers(crawl_config),
                verify_tls=_bool_config(crawl_config, "verify_tls", default=True),
                use_curl_fallback=_bool_config(crawl_config, "use_curl_fallback", default=True),
                use_playwright=_bool_config(crawl_config, "use_playwright", default=False),
                timeout_override=timeout,
            )
            response_url = document.url
            response_text = document.text
            if _looks_like_list_page(crawl_config):
                article_urls = discover_article_urls_from_list_page(
                    response_text,
                    base_url=response_url,
                    article_link_selector=str(crawl_config.get("article_link_selector") or "a[href]"),
                )
                article_urls = filter_candidate_urls(
                    article_urls,
                    source=source,
                    required_terms=discovery_rules.required_terms,
                    blocked_terms=discovery_rules.blocked_terms,
                    allow_patterns=discovery_rules.allow_patterns,
                    deny_patterns=discovery_rules.deny_patterns,
                )
                article_urls = truncate_recent_urls(
                    article_urls,
                    recent_urls_limit=discovery_rules.recent_urls_limit,
                )
                for article_url in article_urls:
                    article_document = self._fetch_document(
                        article_url,
                        headers=_request_headers(crawl_config),
                        verify_tls=_bool_config(crawl_config, "verify_tls", default=True),
                        use_curl_fallback=_bool_config(crawl_config, "use_curl_fallback", default=True),
                        use_playwright=_bool_config(crawl_config, "use_playwright", default=False),
                        timeout_override=timeout,
                    )
                    items.append(
                        CrawlItem(
                            url=article_document.url,
                            canonical_url=article_document.url,
                            title=_extract_title(article_document.text),
                            raw_html=article_document.text,
                            published_at=_extract_published_at(article_document.text),
                            crawl_metadata={
                                "content_type": article_document.headers.get("content-type", ""),
                                "source_url": article_url,
                                **metadata_rules,
                            },
                        )
                    )
                break
            items.append(
                CrawlItem(
                    url=response_url,
                    canonical_url=response_url,
                    title=_extract_title(response_text),
                    raw_html=response_text,
                    published_at=_extract_published_at(response_text),
                    crawl_metadata={
                        "content_type": document.headers.get("content-type", ""),
                        "source_url": url,
                        **metadata_rules,
                    },
                )
            )

        return CrawlBatch(items=items, crawl_state={"web": {"last_urls": urls}})


def _candidate_urls(source: RuntimeSourceRecord, crawl_config: dict[str, Any]) -> list[str]:
    candidates = crawl_config.get("article_urls")
    if isinstance(candidates, list):
        urls = [str(item).strip() for item in candidates if str(item).strip()]
        if urls:
            return urls
    list_page_urls = crawl_config.get("list_page_urls")
    if isinstance(list_page_urls, list):
        urls = [str(item).strip() for item in list_page_urls if str(item).strip()]
        if urls:
            return urls
    entrypoint = str(crawl_config.get("entrypoint_url") or source.base_url).strip()
    return [entrypoint] if entrypoint else []


def _looks_like_list_page(crawl_config: dict[str, Any]) -> bool:
    return bool(crawl_config.get("list_page_urls"))


def _request_headers(crawl_config: dict[str, Any]) -> dict[str, str] | None:
    headers = crawl_config.get("request_headers")
    if isinstance(headers, dict):
        return {str(key): str(value) for key, value in headers.items() if str(key).strip()}
    return None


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


def _extract_title(raw_html: str) -> str:
    soup = BeautifulSoup(raw_html, "html.parser")
    heading = soup.find("h1")
    heading_text = heading.get_text(" ", strip=True) if heading is not None else ""
    title_text = soup.title.string.strip() if soup.title and soup.title.string else ""
    if heading_text:
        if not title_text:
            return heading_text
        if _looks_like_title_suffix_noise(title_text, heading_text):
            return heading_text
    if title_text:
        return title_text
    if heading_text:
        return heading_text
    return ""


def _looks_like_title_suffix_noise(title_text: str, heading_text: str) -> bool:
    normalized_title = " ".join(str(title_text or "").split())
    normalized_heading = " ".join(str(heading_text or "").split())
    if not normalized_title or not normalized_heading:
        return False
    if normalized_title == normalized_heading:
        return False
    title_lower = normalized_title.casefold()
    heading_lower = normalized_heading.casefold()
    if not title_lower.startswith(heading_lower):
        return False
    suffix = title_lower[len(heading_lower):].strip(" -|:")
    if not suffix:
        return False
    noisy_markers = (
        "slot review",
        "news, insights",
        "igamingtoday.com",
        "official site",
    )
    return any(marker in suffix for marker in noisy_markers)


def _extract_published_at(raw_html: str) -> datetime | None:
    soup = BeautifulSoup(raw_html, "html.parser")
    candidates = [
        ("meta", {"property": "article:published_time"}),
        ("meta", {"name": "article:published_time"}),
        ("meta", {"property": "og:updated_time"}),
        ("meta", {"name": "pubdate"}),
        ("meta", {"name": "publishdate"}),
        ("meta", {"name": "publication_date"}),
        ("time", {}),
    ]
    for tag_name, attrs in candidates:
        if tag_name == "time":
            for time_tag in soup.find_all("time"):
                value = _time_value(time_tag)
                parsed = _parse_datetime(value)
                if parsed is not None:
                    return parsed
            continue
        element = soup.find(tag_name, attrs=attrs)
        if element is None:
            continue
        value = element.get("content") or element.get("datetime") or element.get_text(" ", strip=True)
        parsed = _parse_datetime(value)
        if parsed is not None:
            return parsed
    return _extract_date_from_html_text(raw_html)


def _time_value(tag: object) -> str:
    if not hasattr(tag, "get"):
        return ""
    value = tag.get("datetime") or tag.get("content")
    if isinstance(value, str) and value.strip():
        return value.strip()
    text = getattr(tag, "get_text", lambda *args, **kwargs: "")(" ", strip=True)
    return str(text or "").strip()


def _extract_date_from_html_text(raw_html: str) -> datetime | None:
    text = BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)
    patterns = (
        r"\b(20\d{2}[-/]\d{1,2}[-/]\d{1,2})\b",
        r"\b(\d{1,2}[-/]\d{1,2}[-/](?:20)?\d{2})\b",
        r"\b(\d{1,2}\s+[A-Za-z]{3,9},?\s+20\d{2})\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match is None:
            continue
        parsed = _parse_datetime(match.group(1))
        if parsed is not None:
            return parsed
    return None


def _parse_datetime(value: str | None) -> datetime | None:
    normalized = str(value or "").strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    normalized = normalized.replace("/", "-").replace(",", "")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        for fmt in ("%d %b %Y", "%d %B %Y", "%d %b %Y %H:%M", "%d %B %Y %H:%M"):
            try:
                parsed = datetime.strptime(normalized, fmt)
                return parsed.replace(tzinfo=None)
            except ValueError:
                continue
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=None)
    return parsed


def _rule_metadata(discovery_rules: object) -> dict[str, object]:
    return {
        "required_terms": list(getattr(discovery_rules, "required_terms", []) or []),
        "blocked_terms": list(getattr(discovery_rules, "blocked_terms", []) or []),
        "allow_patterns": list(getattr(discovery_rules, "allow_patterns", []) or []),
        "deny_patterns": list(getattr(discovery_rules, "deny_patterns", []) or []),
    }


def _web_state(source: RuntimeSourceRecord) -> dict[str, Any]:
    value = source.crawl_state.get("web")
    if isinstance(value, dict):
        return dict(value)
    return {}


def _discover_stateful_article_urls(
    crawler: BaseCrawler,
    source: RuntimeSourceRecord,
    crawl_config: dict[str, Any],
    *,
    web_state: dict[str, Any],
    timeout: float,
    discovery_rules: object,
) -> tuple[list[str], dict[str, Any]]:
    request_headers = _request_headers(crawl_config) or {}
    list_page_urls = _candidate_urls(source, crawl_config)
    list_page_conditions = url_condition_map(web_state.get("list_page_conditions"))
    previous_recent_urls = truncate_recent_urls(
        web_state.get("recent_urls", []),
        recent_urls_limit=getattr(discovery_rules, "recent_urls_limit", None),
    )
    discovered_urls: list[str] = []
    next_list_page_conditions: dict[str, dict[str, object]] = {}
    not_modified_urls: list[str] = []

    for list_page_url in list_page_urls:
        previous_state = list_page_conditions.get(list_page_url, {})
        headers = dict(request_headers)
        headers.update(crawler._conditional_request_headers(previous_state))
        document = crawler._fetch_document(
            list_page_url,
            headers=headers or None,
            verify_tls=_bool_config(crawl_config, "verify_tls", default=True),
            use_curl_fallback=_bool_config(crawl_config, "use_curl_fallback", default=True),
            use_playwright=_bool_config(crawl_config, "use_playwright", default=False),
            timeout_override=timeout,
        )
        next_list_page_conditions[list_page_url] = _conditional_state_for_document(
            crawler,
            document=document,
            previous_state=previous_state,
        )
        if getattr(document, "status_code", 200) == httpx.codes.NOT_MODIFIED:
            not_modified_urls.append(list_page_url)
            continue

        discovered_urls = discover_article_urls_from_list_page(
            document.text,
            base_url=document.url,
            article_link_selector=str(crawl_config.get("article_link_selector") or "a[href]"),
        )
        discovered_urls = filter_candidate_urls(
            discovered_urls,
            source=source,
            required_terms=getattr(discovery_rules, "required_terms", []),
            blocked_terms=getattr(discovery_rules, "blocked_terms", []),
            allow_patterns=getattr(discovery_rules, "allow_patterns", []),
            deny_patterns=getattr(discovery_rules, "deny_patterns", []),
        )
        discovered_urls = truncate_recent_urls(
            discovered_urls,
            recent_urls_limit=getattr(discovery_rules, "recent_urls_limit", None),
        )
        break

    merged_recent_urls = truncate_recent_urls(
        [*discovered_urls, *previous_recent_urls],
        recent_urls_limit=getattr(discovery_rules, "recent_urls_limit", None),
    )
    next_article_urls = discovered_urls or list(previous_recent_urls)
    return next_article_urls, {
        "recent_urls": merged_recent_urls,
        "list_page_conditions": next_list_page_conditions,
        "article_conditions": {},
        "not_modified_urls": not_modified_urls,
        "last_checked_at": datetime.now(UTC).isoformat(),
    }


def _conditional_state_for_document(
    crawler: BaseCrawler,
    *,
    document: object,
    previous_state: dict[str, Any],
) -> dict[str, object]:
    return crawler._conditional_response_state(
        document,
        previous_state=previous_state,
    )
