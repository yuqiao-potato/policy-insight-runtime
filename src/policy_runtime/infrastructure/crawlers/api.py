from __future__ import annotations

from datetime import UTC, datetime
from html import escape
from typing import Any
from urllib.parse import urljoin

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_runtime.infrastructure.crawlers.discovery import build_discovery_rules, filter_candidate_urls


class APICrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        request = _build_api_request(source, crawl_config)
        api_url = request["url"]
        if not api_url:
            return CrawlBatch(items=[])

        timeout = _source_timeout(crawl_config, default=self.timeout)

        response = self._fetch_bytes(
            api_url,
            headers=request["headers"],
            params=request["params"],
            verify_tls=_bool_config(crawl_config, "verify_tls", default=True),
            use_curl_fallback=_bool_config(crawl_config, "use_curl_fallback", default=True),
            use_playwright=_bool_config(crawl_config, "use_playwright", default=False),
            timeout_override=timeout,
        )

        payload = _decode_payload(response)
        raw_items = _extract_items(payload, provider=request["provider"])
        rules = build_discovery_rules(crawl_config)
        metadata_rules = _rule_metadata(rules)
        items: list[CrawlItem] = []
        for index, raw_item in enumerate(raw_items):
            if not isinstance(raw_item, dict):
                continue
            item_url = _string_value(raw_item, "url", "link") or f"{api_url}#item-{index}"
            title = _string_value(raw_item, "title", "name") or ""
            candidate_text = _item_search_text(raw_item, item_url=item_url, title=title)
            if not filter_candidate_urls(
                [candidate_text],
                required_terms=rules.required_terms,
                blocked_terms=rules.blocked_terms,
            ):
                continue
            published_at = _parse_datetime(_string_value(raw_item, "published_at", "publishedAt", "pubDate"))
            items.append(
                CrawlItem(
                    url=item_url,
                    canonical_url=item_url,
                    title=title,
                    raw_html=_render_item_html(raw_item, title=title),
                    published_at=published_at,
                    crawl_metadata={
                        "api_url": api_url,
                        "item_index": index,
                        "provider": request["provider"] or "generic",
                        **metadata_rules,
                    },
                )
            )
        if rules.recent_urls_limit is not None:
            items = items[: rules.recent_urls_limit]
        return CrawlBatch(items=items, crawl_state={"api_url": api_url, "item_count": len(items)})


def _extract_items(payload: object, *, provider: str = "") -> list[object]:
    if isinstance(payload, list):
        return list(payload)
    if isinstance(payload, dict):
        if provider == "bing_news":
            value = payload.get("value")
            if isinstance(value, list):
                return value
        for key in ("items", "articles", "results", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def _string_value(item: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _render_item_html(item: dict[str, Any], *, title: str) -> str:
    body_parts: list[str] = ["<article>"]
    if title:
        body_parts.append(f"<h1>{escape(title)}</h1>")
    for key in ("description", "summary", "content", "body"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            body_parts.append(f"<p>{escape(value.strip())}</p>")
    body_parts.append("</article>")
    return "".join(body_parts)


def _build_api_request(
    source: RuntimeSourceRecord,
    crawl_config: dict[str, Any],
) -> dict[str, Any]:
    provider = str(crawl_config.get("api_provider") or "").strip().lower()
    if not provider:
        api_url = str(crawl_config.get("api_url") or source.base_url).strip()
        params = crawl_config.get("api_params")
        return {
            "provider": "",
            "url": api_url,
            "headers": None,
            "params": dict(params) if isinstance(params, dict) else None,
        }

    settings = RuntimeSettings.from_env()
    api_params = dict(crawl_config.get("api_params") or {})

    if provider == "newsapi":
        if not settings.newsapi_api_key.strip():
            raise ValueError("newsapi api key is required for newsapi provider")
        endpoint = str(crawl_config.get("api_endpoint") or "everything").strip("/")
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
            "pageSize": api_params.pop("pageSize", crawl_config.get("max_items") or 20),
            "page": api_params.pop("page", 1),
        }
        params.update(api_params)
        return {
            "provider": provider,
            "url": urljoin(settings.newsapi_base_url.rstrip("/") + "/", endpoint),
            "headers": {"X-Api-Key": settings.newsapi_api_key} if settings.newsapi_api_key else None,
            "params": _compact_mapping(params),
        }

    if provider == "gnews":
        if not settings.gnews_api_key.strip():
            raise ValueError("gnews api key is required for gnews provider")
        endpoint = str(crawl_config.get("api_endpoint") or "search").strip("/")
        params = {
            "q": _config_string(crawl_config, "query"),
            "country": _config_string(crawl_config, "country"),
            "lang": _config_string(crawl_config, "language"),
            "category": _config_string(crawl_config, "category"),
            "max": api_params.pop("max", crawl_config.get("max_items") or 20),
            "apikey": settings.gnews_api_key or None,
        }
        params.update(api_params)
        return {
            "provider": provider,
            "url": urljoin(settings.gnews_base_url.rstrip("/") + "/", endpoint),
            "headers": None,
            "params": _compact_mapping(params),
        }

    if provider == "mediastack":
        if not settings.mediastack_api_key.strip():
            raise ValueError("mediastack api key is required for mediastack provider")
        endpoint = str(crawl_config.get("api_endpoint") or "news").strip("/")
        params = {
            "access_key": settings.mediastack_api_key or None,
            "keywords": _config_csv(crawl_config, "keywords", "query"),
            "countries": _config_csv(crawl_config, "countries", "country"),
            "languages": _config_csv(crawl_config, "languages", "language"),
            "categories": _config_csv(crawl_config, "categories", "category"),
            "sort": _config_string(crawl_config, "sort_by"),
            "limit": api_params.pop("limit", crawl_config.get("max_items") or 20),
            "offset": api_params.pop("offset", 0),
        }
        params.update(api_params)
        return {
            "provider": provider,
            "url": urljoin(settings.mediastack_base_url.rstrip("/") + "/", endpoint),
            "headers": None,
            "params": _compact_mapping(params),
        }

    if provider == "bing_news":
        if not settings.bing_news_api_key.strip():
            raise ValueError("bing news api key is required for bing_news provider")
        endpoint = str(crawl_config.get("api_endpoint") or "search").strip("/")
        params = {
            "q": _config_string(crawl_config, "query"),
            "mkt": _config_string(crawl_config, "market"),
            "count": api_params.pop("count", crawl_config.get("max_items") or 20),
            "freshness": _config_string(crawl_config, "freshness"),
            "sortBy": _config_string(crawl_config, "sort_by"),
        }
        params.update(api_params)
        headers = (
            {"Ocp-Apim-Subscription-Key": settings.bing_news_api_key}
            if settings.bing_news_api_key
            else None
        )
        return {
            "provider": provider,
            "url": urljoin(settings.bing_news_base_url.rstrip("/") + "/", endpoint),
            "headers": headers,
            "params": _compact_mapping(params),
        }

    api_url = str(crawl_config.get("api_url") or source.base_url).strip()
    return {
        "provider": provider,
        "url": api_url,
        "headers": None,
        "params": _compact_mapping(api_params) or None,
    }


def _config_string(crawl_config: dict[str, Any], key: str) -> str | None:
    value = crawl_config.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _config_csv(crawl_config: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = crawl_config.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list):
            items = [str(item).strip() for item in value if str(item).strip()]
            if items:
                return ",".join(items)
    return None


def _compact_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in payload.items()
        if value is not None and value != ""
    }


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


def _item_search_text(item: dict[str, Any], *, item_url: str, title: str) -> str:
    parts = [item_url, title]
    for key in ("description", "summary", "content", "body"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return " ".join(parts)


def _rule_metadata(rules: object) -> dict[str, object]:
    return {
        "required_terms": list(getattr(rules, "required_terms", []) or []),
        "blocked_terms": list(getattr(rules, "blocked_terms", []) or []),
        "allow_patterns": list(getattr(rules, "allow_patterns", []) or []),
        "deny_patterns": list(getattr(rules, "deny_patterns", []) or []),
    }


def _decode_payload(response: object) -> object:
    json_loader = getattr(response, "json", None)
    if callable(json_loader):
        try:
            return json_loader()
        except Exception:
            pass
    text = getattr(response, "text", "")
    if isinstance(text, str) and text.strip():
        import json

        return json.loads(text)
    content = getattr(response, "content", b"")
    if isinstance(content, (bytes, bytearray)) and content:
        import json

        return json.loads(bytes(content).decode("utf-8"))
    return {}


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
