from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from html import unescape
import re
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup


@dataclass(slots=True)
class DiscoveryRules:
    required_terms: list[str]
    blocked_terms: list[str]
    allow_patterns: list[str]
    deny_patterns: list[str]
    recent_urls_limit: int | None


def discover_article_urls_from_list_page(
    raw_html: str,
    *,
    base_url: str,
    article_link_selector: str,
) -> list[str]:
    soup = BeautifulSoup(raw_html, "html.parser")
    urls: list[str] = []
    seen: set[str] = set()
    for anchor in soup.select(article_link_selector):
        href = str(anchor.get("href") or "").strip()
        if not href:
            continue
        candidate = _normalize_url(urljoin(base_url, href))
        if not candidate or _is_noise_url(candidate):
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        urls.append(candidate)
    return urls


def filter_candidate_urls(
    urls: Iterable[str],
    *,
    source: object | None = None,
    required_terms: Iterable[str] | None = None,
    blocked_terms: Iterable[str] | None = None,
    allow_patterns: Iterable[str] | None = None,
    deny_patterns: Iterable[str] | None = None,
) -> list[str]:
    required = [term.casefold() for term in (required_terms or []) if str(term).strip()]
    blocked = [term.casefold() for term in (blocked_terms or []) if str(term).strip()]
    allow = [term.casefold() for term in (allow_patterns or []) if str(term).strip()]
    deny = [term.casefold() for term in (deny_patterns or []) if str(term).strip()]
    filtered: list[str] = []
    for url in urls:
        candidate = _normalize_url(str(url))
        if not candidate:
            continue
        lowered = candidate.casefold()
        term_haystack = _candidate_term_haystack(candidate)
        if allow and not any(pattern in lowered for pattern in allow):
            continue
        if any(pattern in lowered for pattern in deny):
            continue
        if required and not any(term in term_haystack for term in required):
            continue
        if any(term in term_haystack for term in blocked):
            continue
        if _is_noise_url(candidate):
            continue
        filtered.append(candidate)
    return filtered


def truncate_recent_urls(urls: Iterable[str], *, recent_urls_limit: int | None) -> list[str]:
    items: list[str] = []
    seen: set[str] = set()
    for url in urls:
        candidate = str(url).strip()
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        items.append(candidate)
    if recent_urls_limit is None or recent_urls_limit < 0:
        return items
    return items[:recent_urls_limit]


def url_condition_map(value: object) -> dict[str, dict[str, object]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, dict[str, object]] = {}
    for key, item in value.items():
        normalized = _normalize_url(str(key))
        if not normalized or not isinstance(item, dict):
            continue
        result[normalized] = dict(item)
    return result


def build_discovery_rules(crawl_config: dict[str, Any]) -> DiscoveryRules:
    required_terms = _list_of_strings(crawl_config.get("required_terms"))
    blocked_terms = _list_of_strings(crawl_config.get("blocked_terms"))
    allow_patterns = _list_of_strings(crawl_config.get("url_allow_patterns"))
    deny_patterns = _list_of_strings(crawl_config.get("url_deny_patterns"))
    recent_urls_limit = _int_value(crawl_config.get("recent_urls_limit"))
    return DiscoveryRules(
        required_terms=required_terms,
        blocked_terms=blocked_terms,
        allow_patterns=allow_patterns,
        deny_patterns=deny_patterns,
        recent_urls_limit=recent_urls_limit,
    )


def _list_of_strings(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _int_value(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _normalize_url(url: str) -> str:
    cleaned = urldefrag(unescape(url.strip()))[0]
    parsed = urlparse(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return cleaned
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    query = ""
    if parsed.query:
        query_parts = []
        for part in parsed.query.split("&"):
            if not part:
                continue
            key = part.split("=", 1)[0].casefold()
            if key.startswith("utm_") or key in {"fbclid", "gclid", "ref"}:
                continue
            query_parts.append(part)
        query = "&".join(query_parts)
    return parsed._replace(path=path, query=query).geturl()


def _candidate_term_haystack(url: str) -> str:
    parsed = urlparse(url)
    parts = [parsed.path or ""]
    if parsed.query:
        parts.append(parsed.query)
    raw = " ".join(parts).casefold()
    return re.sub(r"[-_./:=?&]+", " ", raw)


def _is_noise_url(url: str) -> bool:
    parsed = urlparse(url)
    path = (parsed.path or "/").casefold()
    if path in {"", "/"}:
        return True
    if path in {"/home", "/about", "/contact", "/privacy", "/terms", "/news"}:
        return True
    if path.endswith((".css", ".js", ".xml")):
        return True
    return False
