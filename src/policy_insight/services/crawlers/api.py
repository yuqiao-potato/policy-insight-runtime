from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from typing import Any
from urllib.parse import urljoin

import httpx

from policy_insight.core.config import get_settings
from policy_insight.domain.enums import SourceTier
from policy_insight.models.source import Source
from policy_insight.services.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_insight.services.hash_service import normalize_url_for_hash

_PROVIDER_DEFAULT_ENDPOINTS = {
    "gnews": "search",
    "newsapi": "everything",
    "bing_news": "search",
    "mediastack": "news",
}
_PROVIDER_SCAN_LIMITS = {
    "gnews": 100,
    "newsapi": 100,
    "bing_news": 100,
    "mediastack": 100,
}
_SUPPORTED_PROVIDERS = frozenset(_PROVIDER_DEFAULT_ENDPOINTS)


@dataclass(slots=True)
class NormalizedAPINewsItem:
    url: str
    title: str | None = None
    description: str | None = None
    content: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    source_name: str | None = None
    source_url: str | None = None
    image_url: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class APIRequest:
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    provider: str = ""
    endpoint: str = ""
    scan_limit: int = 0


def _source_crawl_state(source: Source) -> dict[str, Any]:
    if isinstance(source.crawl_state, dict):
        return source.crawl_state
    return {}


def _normalize_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.split())
    return normalized or None


def _config_string(crawl_config: dict[str, Any], key: str) -> str | None:
    value = crawl_config.get(key)
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _config_string_list(crawl_config: dict[str, Any], key: str) -> list[str]:
    value = crawl_config.get(key)
    if not isinstance(value, list):
        return []
    results: list[str] = []
    for item in value:
        normalized = _normalize_text(item)
        if normalized is not None:
            results.append(normalized)
    return results


def _config_csv(crawl_config: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = crawl_config.get(key)
        if isinstance(value, str):
            normalized = value.strip()
            if normalized:
                return normalized
        if isinstance(value, list):
            parts = [part for item in value if (part := _normalize_text(item)) is not None]
            if parts:
                return ",".join(parts)
    return None


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    try:
        return datetime.fromisoformat(candidate.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _recent_urls(value: object, *, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []

    urls: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            continue
        normalized = normalize_url_for_hash(item)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        urls.append(normalized)
        if len(urls) >= limit:
            break
    return urls


def _merge_recent_urls(
    current_urls: list[str], previous_urls: list[str], *, limit: int
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for url in [*current_urls, *previous_urls]:
        normalized = normalize_url_for_hash(url)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        merged.append(normalized)
        if len(merged) >= limit:
            break
    return merged


def _build_url(base_url: str, params: dict[str, Any]) -> str:
    normalized_params: dict[str, str] = {}
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            normalized_params[key] = "true" if value else "false"
            continue
        if isinstance(value, (list, tuple, set)):
            joined = ",".join(
                token for item in value if (token := _normalize_text(item)) is not None
            )
            if joined:
                normalized_params[key] = joined
            continue
        normalized = _normalize_text(value)
        if normalized is not None:
            normalized_params[key] = normalized
    return str(httpx.URL(base_url).copy_merge_params(normalized_params))


def _merge_extra_params(params: dict[str, Any], crawl_config: dict[str, Any]) -> dict[str, Any]:
    merged = dict(params)
    extra_params = crawl_config.get("api_params")
    if not isinstance(extra_params, dict):
        return merged
    for key, value in extra_params.items():
        normalized_key = _normalize_text(key)
        if normalized_key is None:
            continue
        merged[normalized_key] = value
    return merged


def _merge_extra_headers(headers: dict[str, str], crawl_config: dict[str, Any]) -> dict[str, str]:
    merged = dict(headers)
    extra_headers = crawl_config.get("api_headers")
    if not isinstance(extra_headers, dict):
        return merged
    for key, value in extra_headers.items():
        normalized_key = _normalize_text(key)
        normalized_value = _normalize_text(value)
        if normalized_key is None or normalized_value is None:
            continue
        merged[normalized_key] = normalized_value
    return merged


def _pattern_list(crawl_config: dict[str, Any], *keys: str) -> list[str]:
    patterns: list[str] = []
    for key in keys:
        value = crawl_config.get(key)
        if not isinstance(value, list):
            continue
        patterns.extend(str(pattern).strip().lower() for pattern in value if str(pattern).strip())
    return patterns


def _url_matches_patterns(url: str, *, allow_patterns: list[str], deny_patterns: list[str]) -> bool:
    normalized_url = url.lower()
    if allow_patterns and not any(pattern in normalized_url for pattern in allow_patterns):
        return False
    if deny_patterns and any(pattern in normalized_url for pattern in deny_patterns):
        return False
    return True


def _matches_any_term(text: str, terms: list[str]) -> bool:
    if not terms:
        return True
    return any(term in text for term in terms)


def _matches_blocked_terms(text: str, terms: list[str]) -> bool:
    return any(term in text for term in terms)


def _dedupe_texts(*values: str | None) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _normalize_text(value)
        if normalized is None:
            continue
        lowered = normalized.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        results.append(normalized)
    return results


def _render_article_html(item: NormalizedAPINewsItem) -> str:
    blocks = ["<html><body><article>"]
    if item.title:
        blocks.append(f"<h1>{escape(item.title)}</h1>")
    for paragraph in _dedupe_texts(item.description, item.content):
        blocks.append(f"<p>{escape(paragraph)}</p>")
    if item.source_name:
        blocks.append(f"<p>Source: {escape(item.source_name)}</p>")
    blocks.append("</article></body></html>")
    return "".join(blocks)


def _item_search_text(item: NormalizedAPINewsItem) -> str:
    parts = _dedupe_texts(
        item.title,
        item.description,
        item.content,
        item.author,
        item.source_name,
        item.source_url,
        item.url,
    )
    return " ".join(part.lower() for part in parts)


def _crawl_item_from_normalized(provider: str, item: NormalizedAPINewsItem) -> CrawlItem:
    metadata: dict[str, Any] = {
        "api_provider": provider,
    }
    if item.author:
        metadata["author"] = item.author
    if item.source_name:
        metadata["api_source_name"] = item.source_name
    if item.source_url:
        metadata["api_source_url"] = item.source_url
    if item.image_url:
        metadata["image_url"] = item.image_url
    metadata.update(item.raw_metadata)
    return CrawlItem(
        url=item.url,
        raw_html=_render_article_html(item),
        title=item.title,
        published_at=item.published_at,
        metadata=metadata,
    )


def _source_tier_value(source: Source) -> str | None:
    value = getattr(source, "source_tier", None)
    if isinstance(value, str):
        return value.lower()
    enum_value = getattr(value, "value", None)
    if isinstance(enum_value, str):
        return enum_value.lower()
    return None


def _requires_strict_country_focus(
    source: Source,
    *,
    crawl_config: dict[str, Any],
    country_terms: list[str],
) -> bool:
    return (
        bool(country_terms)
        and not bool(crawl_config.get("fetch_article_html", False))
        and _source_tier_value(source) == SourceTier.T4.value
    )


def _item_country_focus_text(item: NormalizedAPINewsItem) -> str:
    parts = _dedupe_texts(item.title, item.url)
    return " ".join(part.lower() for part in parts)


class APICrawler(BaseCrawler):
    def crawl(self, source: Source) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        provider = (_config_string(crawl_config, "api_provider") or "").lower()
        if provider not in _SUPPORTED_PROVIDERS:
            raise ValueError(
                "Unsupported api provider. expected one of: "
                + ", ".join(sorted(_SUPPORTED_PROVIDERS))
            )

        api_state = _source_crawl_state(source).get("api", {})
        max_items = int(crawl_config.get("max_items", 10))
        entry_scan_limit = max(max_items, int(crawl_config.get("entry_scan_limit", max_items * 3)))
        scan_limit = min(entry_scan_limit, _PROVIDER_SCAN_LIMITS[provider])
        recent_urls_limit = max(
            max_items,
            int(crawl_config.get("recent_urls_limit", max_items * 2)),
        )
        prior_recent_urls_list = (
            _recent_urls(api_state.get("recent_urls"), limit=recent_urls_limit)
            if isinstance(api_state, dict)
            else []
        )
        prior_recent_urls = set(prior_recent_urls_list)
        allow_patterns = _pattern_list(crawl_config, "url_allow_patterns")
        deny_patterns = _pattern_list(
            crawl_config,
            "url_deny_patterns",
            "url_exclude_patterns",
        )
        required_terms = _pattern_list(crawl_config, "required_terms")
        if not required_terms:
            required_terms = _pattern_list(crawl_config, "keywords")
        country_terms = _pattern_list(crawl_config, "country_terms")
        blocked_terms = _pattern_list(crawl_config, "blocked_terms")
        strict_country_focus = _requires_strict_country_focus(
            source,
            crawl_config=crawl_config,
            country_terms=country_terms,
        )

        request = self._build_request(
            provider=provider,
            source=source,
            crawl_config=crawl_config,
            scan_limit=scan_limit,
        )
        checked_at = datetime.now(UTC)
        with self._client() as client:
            response = self._get_with_retries(
                client,
                request.url,
                context=f"api:{provider}:{request.endpoint}",
                headers=request.headers or None,
            )
        payload = response.json()
        normalized_items = self._parse_payload(provider, payload)
        normalized_items.sort(
            key=lambda item: item.published_at.timestamp() if item.published_at is not None else 0,
            reverse=True,
        )

        selected_items: list[CrawlItem] = []
        seen_urls: set[str] = set()
        current_recent_urls: list[str] = []
        for item in normalized_items:
            normalized_url = normalize_url_for_hash(item.url)
            if not normalized_url or normalized_url in seen_urls:
                continue
            if not _url_matches_patterns(
                item.url,
                allow_patterns=allow_patterns,
                deny_patterns=deny_patterns,
            ):
                continue
            searchable_text = _item_search_text(item)
            if not _matches_any_term(searchable_text, required_terms):
                continue
            if not _matches_any_term(searchable_text, country_terms):
                continue
            if strict_country_focus and not _matches_any_term(
                _item_country_focus_text(item),
                country_terms,
            ):
                continue
            if blocked_terms and _matches_blocked_terms(searchable_text, blocked_terms):
                continue
            seen_urls.add(normalized_url)
            if len(current_recent_urls) < recent_urls_limit:
                current_recent_urls.append(normalized_url)
            if normalized_url in prior_recent_urls:
                continue
            selected_items.append(_crawl_item_from_normalized(provider, item))
            if len(selected_items) >= max_items:
                break

        latest_published_at = next(
            (item.published_at for item in normalized_items if item.published_at is not None),
            None,
        )
        return CrawlBatch(
            items=selected_items,
            crawl_state={
                "api": {
                    "last_checked_at": checked_at.isoformat(),
                    "provider": provider,
                    "endpoint": request.endpoint,
                    "request_url": request.url,
                    "status_code": response.status_code,
                    "last_result_count": len(normalized_items),
                    "last_selected_count": len(selected_items),
                    "last_published_at": (
                        latest_published_at.isoformat() if latest_published_at is not None else None
                    ),
                    "recent_urls": _merge_recent_urls(
                        current_recent_urls,
                        prior_recent_urls_list,
                        limit=recent_urls_limit,
                    ),
                }
            },
        )

    def _build_request(
        self,
        *,
        provider: str,
        source: Source,
        crawl_config: dict[str, Any],
        scan_limit: int,
    ) -> APIRequest:
        settings = get_settings()
        if provider == "gnews":
            api_key = settings.gnews_api_key
            if not api_key:
                raise ValueError("Missing PI_GNEWS_API_KEY for gnews api source")
            endpoint = (_config_string(crawl_config, "api_endpoint") or "search").strip("/")
            params = {
                "q": _config_string(crawl_config, "query"),
                "country": _config_string(crawl_config, "country"),
                "lang": _config_string(crawl_config, "language"),
                "category": _config_string(crawl_config, "category"),
                "max": scan_limit,
                "apikey": api_key,
            }
            params = _merge_extra_params(params, crawl_config)
            return APIRequest(
                url=_build_url(
                    urljoin(settings.gnews_base_url.rstrip("/") + "/", endpoint), params
                ),
                headers=_merge_extra_headers({}, crawl_config),
                provider=provider,
                endpoint=endpoint,
                scan_limit=scan_limit,
            )

        if provider == "newsapi":
            api_key = settings.newsapi_api_key
            if not api_key:
                raise ValueError("Missing PI_NEWSAPI_API_KEY for newsapi source")
            endpoint = (_config_string(crawl_config, "api_endpoint") or "everything").strip("/")
            params = {
                "q": _config_string(crawl_config, "query"),
                "country": _config_string(crawl_config, "country"),
                "category": _config_string(crawl_config, "category"),
                "language": _config_string(crawl_config, "language"),
                "domains": _config_csv(crawl_config, "domains"),
                "excludeDomains": _config_csv(crawl_config, "exclude_domains"),
                "searchIn": _config_csv(crawl_config, "search_in"),
                "sortBy": _config_string(crawl_config, "sort_by"),
                "from": _config_string(crawl_config, "from"),
                "to": _config_string(crawl_config, "to"),
                "pageSize": scan_limit,
                "page": 1,
            }
            params = _merge_extra_params(params, crawl_config)
            headers = _merge_extra_headers({"X-Api-Key": api_key}, crawl_config)
            return APIRequest(
                url=_build_url(
                    urljoin(settings.newsapi_base_url.rstrip("/") + "/", endpoint), params
                ),
                headers=headers,
                provider=provider,
                endpoint=endpoint,
                scan_limit=scan_limit,
            )

        if provider == "bing_news":
            api_key = settings.bing_news_api_key
            if not api_key:
                raise ValueError("Missing PI_BING_NEWS_API_KEY for bing news source")
            endpoint = (_config_string(crawl_config, "api_endpoint") or "search").strip("/")
            default_market = None
            if source.country is not None:
                country_code = getattr(source.country, "value", source.country)
                if isinstance(country_code, str) and country_code.strip():
                    default_market = f"en-{country_code.upper()}"
            params = {
                "q": _config_string(crawl_config, "query"),
                "mkt": _config_string(crawl_config, "market") or default_market,
                "count": scan_limit,
                "freshness": _config_string(crawl_config, "freshness"),
                "sortBy": _config_string(crawl_config, "sort_by"),
            }
            params = _merge_extra_params(params, crawl_config)
            headers = _merge_extra_headers(
                {"Ocp-Apim-Subscription-Key": api_key},
                crawl_config,
            )
            return APIRequest(
                url=_build_url(
                    urljoin(settings.bing_news_base_url.rstrip("/") + "/", endpoint), params
                ),
                headers=headers,
                provider=provider,
                endpoint=endpoint,
                scan_limit=scan_limit,
            )

        api_key = settings.mediastack_api_key
        if not api_key:
            raise ValueError("Missing PI_MEDIASTACK_API_KEY for mediastack source")
        endpoint = (_config_string(crawl_config, "api_endpoint") or "news").strip("/")
        params = {
            "access_key": api_key,
            "keywords": _config_csv(crawl_config, "keywords", "query"),
            "countries": _config_csv(crawl_config, "countries", "country"),
            "languages": _config_csv(crawl_config, "languages", "language"),
            "categories": _config_csv(crawl_config, "categories", "category"),
            "sort": _config_string(crawl_config, "sort_by"),
            "limit": scan_limit,
            "offset": 0,
        }
        params = _merge_extra_params(params, crawl_config)
        return APIRequest(
            url=_build_url(
                urljoin(settings.mediastack_base_url.rstrip("/") + "/", endpoint), params
            ),
            headers=_merge_extra_headers({}, crawl_config),
            provider=provider,
            endpoint=endpoint,
            scan_limit=scan_limit,
        )

    def _parse_payload(self, provider: str, payload: dict[str, Any]) -> list[NormalizedAPINewsItem]:
        if provider == "gnews":
            results: list[NormalizedAPINewsItem] = []
            for item in payload.get("articles") or []:
                if not isinstance(item, dict):
                    continue
                source = item.get("source") if isinstance(item.get("source"), dict) else {}
                url = _normalize_text(item.get("url"))
                if url is None:
                    continue
                results.append(
                    NormalizedAPINewsItem(
                        url=url,
                        title=_normalize_text(item.get("title")),
                        description=_normalize_text(item.get("description")),
                        content=_normalize_text(item.get("content")),
                        published_at=_parse_datetime(item.get("publishedAt")),
                        source_name=_normalize_text(source.get("name")),
                        source_url=_normalize_text(source.get("url")),
                        image_url=_normalize_text(item.get("image")),
                    )
                )
            return results

        if provider == "newsapi":
            results = []
            for item in payload.get("articles") or []:
                if not isinstance(item, dict):
                    continue
                source = item.get("source") if isinstance(item.get("source"), dict) else {}
                url = _normalize_text(item.get("url"))
                if url is None:
                    continue
                results.append(
                    NormalizedAPINewsItem(
                        url=url,
                        title=_normalize_text(item.get("title")),
                        description=_normalize_text(item.get("description")),
                        content=_normalize_text(item.get("content")),
                        author=_normalize_text(item.get("author")),
                        published_at=_parse_datetime(item.get("publishedAt")),
                        source_name=_normalize_text(source.get("name")),
                        image_url=_normalize_text(item.get("urlToImage")),
                    )
                )
            return results

        if provider == "bing_news":
            results = []
            for item in payload.get("value") or []:
                if not isinstance(item, dict):
                    continue
                url = _normalize_text(item.get("url"))
                if url is None:
                    continue
                providers = item.get("provider") if isinstance(item.get("provider"), list) else []
                provider_name = None
                if providers:
                    first_provider = providers[0] if isinstance(providers[0], dict) else {}
                    provider_name = _normalize_text(first_provider.get("name"))
                results.append(
                    NormalizedAPINewsItem(
                        url=url,
                        title=_normalize_text(item.get("name")),
                        description=_normalize_text(item.get("description")),
                        content=_normalize_text(item.get("description")),
                        published_at=_parse_datetime(item.get("datePublished")),
                        source_name=provider_name,
                        image_url=_normalize_text(
                            (((item.get("image") or {}).get("thumbnail") or {}).get("contentUrl"))
                            if isinstance(item.get("image"), dict)
                            else None
                        ),
                    )
                )
            return results

        results = []
        for item in payload.get("data") or []:
            if not isinstance(item, dict):
                continue
            url = _normalize_text(item.get("url"))
            if url is None:
                continue
            results.append(
                NormalizedAPINewsItem(
                    url=url,
                    title=_normalize_text(item.get("title")),
                    description=_normalize_text(item.get("description")),
                    content=_normalize_text(item.get("description")),
                    author=_normalize_text(item.get("author")),
                    published_at=_parse_datetime(item.get("published_at")),
                    source_name=_normalize_text(item.get("source")),
                    image_url=_normalize_text(item.get("image")),
                    raw_metadata={
                        "language": _normalize_text(item.get("language")),
                        "country": _normalize_text(item.get("country")),
                        "category": _normalize_text(item.get("category")),
                    },
                )
            )
        return results
