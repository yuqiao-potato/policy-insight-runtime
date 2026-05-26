from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from time import struct_time
from types import SimpleNamespace
from typing import Any
from urllib.parse import urljoin

import feedparser
import httpx
from bs4 import BeautifulSoup

from policy_insight.domain.enums import SourceTier
from policy_insight.models.source import Source
from policy_insight.services.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_insight.services.hash_service import normalize_url_for_hash

STRONG_GAMBLING_TERMS = (
    "gambling",
    "betting",
    "lottery",
    "lotteries",
    "casino",
    "sportsbook",
    "bookmaker",
    "gaming board",
    "gaming authority",
    "betting operator",
    "gaming operator",
)
DOMAIN_EXTERNAL_TERMS = (
    "fisheries",
    "fishing",
    "fishermen",
    "fish stocks",
    "boats",
    "landing sites",
    "lake victoria",
    "border fishing",
    "solar light fishing",
    "mukene",
)


def _to_datetime(value: struct_time | None) -> datetime | None:
    if value is None:
        return None
    return datetime(*value[:6], tzinfo=UTC)


def _parse_iso_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _normalize_string_key(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    if candidate.lower().startswith(("http://", "https://")):
        return normalize_url_for_hash(candidate)
    return candidate


def _entry_key(entry: dict[str, Any]) -> str | None:
    for key in ("id", "guid", "link", "title"):
        value = _normalize_string_key(entry.get(key))
        if value is not None:
            return value
    return None


def _source_crawl_state(source: Source) -> dict[str, Any]:
    if isinstance(source.crawl_state, dict):
        return source.crawl_state
    return {}


def _feed_request_headers(rss_state: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    etag = rss_state.get("feed_etag")
    if isinstance(etag, str) and etag.strip():
        headers["If-None-Match"] = etag.strip()

    modified = rss_state.get("feed_modified")
    if isinstance(modified, str) and modified.strip():
        headers["If-Modified-Since"] = modified.strip()
    return headers


def _entry_url(entry: dict[str, Any], feed_url: str) -> str:
    raw_url = entry.get("link")
    if isinstance(raw_url, str) and raw_url.strip():
        return normalize_url_for_hash(urljoin(feed_url, raw_url.strip()))
    return normalize_url_for_hash(feed_url)


def _recent_urls(value: object, *, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []

    urls: list[str] = []
    seen: set[str] = set()
    for item in value:
        normalized = _normalize_string_key(item)
        if normalized is None or normalized in seen:
            continue
        seen.add(normalized)
        urls.append(normalized)
        if len(urls) >= limit:
            break
    return urls


def _pattern_list(crawl_config: dict[str, object], *keys: str) -> list[str]:
    patterns: list[str] = []
    for key in keys:
        value = crawl_config.get(key, [])
        if not isinstance(value, list):
            continue
        patterns.extend(str(pattern).strip() for pattern in value if str(pattern).strip())
    return patterns


def _url_contains_pattern(url: str, pattern: str) -> bool:
    normalized_pattern = pattern.strip()
    if not normalized_pattern:
        return False
    if normalized_pattern in url:
        return True
    if normalized_pattern.endswith("/"):
        trimmed_pattern = normalized_pattern.rstrip("/")
        return bool(trimmed_pattern) and trimmed_pattern in url
    return False


def _url_matches_patterns(
    url: str,
    *,
    allow_patterns: list[str],
    deny_patterns: list[str],
) -> bool:
    if allow_patterns and not any(
        _url_contains_pattern(url, pattern) for pattern in allow_patterns
    ):
        return False
    if deny_patterns and any(_url_contains_pattern(url, pattern) for pattern in deny_patterns):
        return False
    return True


def _matches_any_term(text: str, terms: list[str]) -> bool:
    if not terms:
        return True
    lowered = text.lower()
    return any(term.lower() in lowered for term in terms if term.strip())


def _matches_all_terms(text: str, terms: list[str]) -> bool:
    if not terms:
        return True
    lowered = text.lower()
    return all(term.lower() in lowered for term in terms if term.strip())


def _matches_blocked_terms(text: str, terms: list[str]) -> bool:
    if not terms:
        return False
    lowered = text.lower()
    return any(term.lower() in lowered for term in terms if term.strip())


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
    fetch_article_html: bool,
    country_terms: list[str],
) -> bool:
    return (
        bool(country_terms)
        and not fetch_article_html
        and _source_tier_value(source) == SourceTier.T4.value
    )


def _matches_country_focus_in_title_or_url(
    *,
    title: object,
    url: str,
    country_terms: list[str],
) -> bool:
    focus_parts = [value for value in [title, url] if isinstance(value, str) and value]
    if not focus_parts:
        return False
    focus_text = " ".join(focus_parts).lower()
    return _matches_any_term(focus_text, country_terms)


def _has_any_builtin_term(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in terms)


def _passes_domain_prefilter(
    text: str,
    *,
    fetch_article_html: bool,
) -> bool:
    del fetch_article_html
    if _has_any_builtin_term(text, STRONG_GAMBLING_TERMS):
        return True
    if _has_any_builtin_term(text, DOMAIN_EXTERNAL_TERMS):
        return False
    return True


def _request_headers(crawl_config: dict[str, object]) -> dict[str, str]:
    headers: dict[str, str] = {}
    user_agent = crawl_config.get("user_agent")
    if isinstance(user_agent, str) and user_agent.strip():
        headers["User-Agent"] = user_agent.strip()
    extra_headers = crawl_config.get("request_headers")
    if isinstance(extra_headers, dict):
        for key, value in extra_headers.items():
            if isinstance(key, str) and key.strip() and isinstance(value, str) and value.strip():
                headers[key.strip()] = value.strip()
    return headers


def _is_sitemap_index(response: httpx.Response, *, feed_url: str) -> bool:
    body = response.text if isinstance(response.text, str) else ""
    content_type = str(response.headers.get("content-type") or "").lower()
    return "<sitemapindex" in body.lower() or (
        "application/xml" in content_type
        and "/sitemap" in feed_url
        and "sitemapindex" in body.lower()
    )


def _parse_sitemap_entries(response: httpx.Response) -> list[dict[str, Any]]:
    soup = BeautifulSoup(response.content, "xml")
    entries: list[dict[str, Any]] = []
    for url_node in soup.find_all("url"):
        loc = None
        for child in url_node.children:
            child_name = getattr(child, "name", None)
            if isinstance(child_name, str) and child_name.split(":")[-1].lower() == "loc":
                loc = child.get_text(" ", strip=True)
                break
        if not loc:
            continue

        def _descendant_text(node, *tag_names: str) -> str | None:
            wanted = {name.lower() for name in tag_names}
            for tag in node.find_all(True):
                tag_name = str(getattr(tag, "name", "")).split(":")[-1].lower()
                if tag_name in wanted:
                    value = tag.get_text(" ", strip=True)
                    if value:
                        return value
            return None

        published_raw = _descendant_text(url_node, "publication_date", "lastmod")
        published_parsed = None
        published_dt = _parse_iso_datetime(published_raw)
        if published_dt is not None:
            published_parsed = published_dt.utctimetuple()
        title = _descendant_text(url_node, "title")
        keywords = _descendant_text(url_node, "keywords")
        summary = keywords or title or ""
        entries.append(
            {
                "id": loc,
                "link": loc,
                "title": title,
                "summary": summary,
                "published_parsed": published_parsed,
            }
        )
    return entries


def _parse_sitemap_index_locs(response: httpx.Response) -> list[str]:
    soup = BeautifulSoup(response.content, "xml")
    candidates: list[tuple[datetime | None, str]] = []
    seen: set[str] = set()
    for sitemap_node in soup.find_all("sitemap"):
        loc_tag = sitemap_node.find("loc")
        if loc_tag is None:
            continue
        loc = loc_tag.get_text(" ", strip=True)
        normalized = normalize_url_for_hash(loc)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        lastmod_tag = sitemap_node.find("lastmod")
        lastmod = (
            _parse_iso_datetime(lastmod_tag.get_text(" ", strip=True)) if lastmod_tag else None
        )
        candidates.append((lastmod, normalized))
    candidates.sort(
        key=lambda item: (item[0] is not None, item[0] or datetime.min.replace(tzinfo=UTC)),
        reverse=True,
    )
    return [loc for _lastmod, loc in candidates]


def _recent_urls_from_entries(
    entries: list[dict[str, Any]],
    *,
    feed_url: str,
    limit: int,
    allow_patterns: list[str],
    deny_patterns: list[str],
) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        normalized = _entry_url(entry, feed_url)
        if not _url_matches_patterns(
            normalized,
            allow_patterns=allow_patterns,
            deny_patterns=deny_patterns,
        ):
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        urls.append(normalized)
        if len(urls) >= limit:
            break
    return urls


class RSSCrawler(BaseCrawler):
    def _open_client(self, *, crawl_config: dict[str, object]):
        headers = _request_headers(crawl_config)
        try:
            return self._client(headers=headers or None)
        except TypeError:
            return self._client()

    def _fetch_with_curl(self, url: str, *, request_headers: dict[str, str]) -> bytes:
        command = ["curl", "-L", "--silent", "--show-error"]
        user_agent = request_headers.get("User-Agent") or "Mozilla/5.0"
        command.extend(["-A", user_agent])
        for key, value in request_headers.items():
            if key.lower() == "user-agent":
                continue
            command.extend(["-H", f"{key}: {value}"])
        if "Accept" not in request_headers:
            command.extend(
                ["-H", "Accept: application/rss+xml,application/xml,text/xml;q=0.9,*/*;q=0.8"]
            )
        if "Accept-Language" not in request_headers:
            command.extend(["-H", "Accept-Language: en-US,en;q=0.9"])
        command.append(url)
        result = subprocess.run(command, capture_output=True, timeout=max(int(self.timeout), 25))
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(stderr or f"curl failed for {url}")
        return result.stdout

    def _fetch_feed(
        self,
        client: httpx.Client,
        *,
        feed_url: str,
        rss_state: dict[str, Any],
        crawl_config: dict[str, object],
    ) -> httpx.Response:
        try:
            return self._get_with_retries(
                client,
                feed_url,
                context="rss:feed",
                headers=_feed_request_headers(rss_state),
                allow_status_codes={httpx.codes.NOT_MODIFIED},
            )
        except Exception:
            if not bool(crawl_config.get("use_curl_fallback", False)):
                raise
            headers = _request_headers(crawl_config)
            body = self._fetch_with_curl(feed_url, request_headers=headers)
            return httpx.Response(
                status_code=200,
                content=body,
                request=httpx.Request("GET", feed_url),
                headers={"content-type": "application/xml"},
            )

    def _parse_feed_response(
        self,
        response: httpx.Response,
        *,
        feed_url: str,
    ):
        response_headers = dict(response.headers)
        response_headers.setdefault("content-location", feed_url)
        parsed = feedparser.parse(response.content, response_headers=response_headers)
        if getattr(parsed, "entries", None):
            return parsed

        if _is_sitemap_index(response, feed_url=feed_url):
            return SimpleNamespace(entries=[], sitemap_locs=_parse_sitemap_index_locs(response))

        body = response.text if isinstance(response.text, str) else ""
        content_type = str(response.headers.get("content-type") or "").lower()
        if (
            "<urlset" not in body.lower()
            and "application/xml" not in content_type
            and "/sitemap" not in feed_url
        ):
            return parsed

        return SimpleNamespace(entries=_parse_sitemap_entries(response), sitemap_locs=[])

    def _base_rss_state(
        self,
        *,
        response: httpx.Response,
        checked_at: datetime,
        rss_state: dict[str, Any],
        not_modified: bool,
    ) -> dict[str, Any]:
        feed_etag = response.headers.get("etag")
        if not feed_etag:
            feed_etag = rss_state.get("feed_etag")

        feed_modified = response.headers.get("last-modified")
        if not feed_modified:
            feed_modified = rss_state.get("feed_modified")

        return {
            "last_checked_at": checked_at.isoformat(),
            "not_modified": not_modified,
            "feed_status_code": response.status_code,
            "feed_etag": feed_etag,
            "feed_modified": feed_modified,
        }

    def crawl(self, source: Source) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        feed_url = str(crawl_config.get("feed_url") or source.base_url)
        fetch_article_html = bool(crawl_config.get("fetch_article_html", False))
        max_items = int(crawl_config.get("max_items", 10))
        entry_scan_limit = max(max_items, int(crawl_config.get("entry_scan_limit", max_items * 3)))
        recent_urls_limit = max(
            max_items,
            int(crawl_config.get("recent_urls_limit", max_items * 2)),
        )
        allow_patterns = _pattern_list(crawl_config, "url_allow_patterns")
        deny_patterns = _pattern_list(
            crawl_config,
            "url_deny_patterns",
            "url_exclude_patterns",
        )
        required_terms = _pattern_list(crawl_config, "required_terms")
        required_all_terms = _pattern_list(crawl_config, "required_all_terms")
        country_terms = _pattern_list(crawl_config, "country_terms")
        blocked_terms = _pattern_list(crawl_config, "blocked_terms")
        strict_country_focus = _requires_strict_country_focus(
            source,
            fetch_article_html=fetch_article_html,
            country_terms=country_terms,
        )

        rss_state = _source_crawl_state(source).get("rss", {})
        last_entry_key = (
            _normalize_string_key(rss_state.get("last_entry_key"))
            if isinstance(rss_state, dict)
            else None
        )
        last_published_at = (
            _parse_iso_datetime(rss_state.get("last_published_at"))
            if isinstance(rss_state, dict)
            else None
        )
        recent_urls = (
            set(_recent_urls(rss_state.get("recent_urls"), limit=recent_urls_limit))
            if isinstance(rss_state, dict)
            else set()
        )

        with self._open_client(crawl_config=crawl_config) as client:
            feed_response = self._fetch_feed(
                client,
                feed_url=feed_url,
                rss_state=rss_state if isinstance(rss_state, dict) else {},
                crawl_config=crawl_config,
            )
            checked_at = datetime.now(UTC)
            base_rss_state = self._base_rss_state(
                response=feed_response,
                checked_at=checked_at,
                rss_state=rss_state if isinstance(rss_state, dict) else {},
                not_modified=feed_response.status_code == httpx.codes.NOT_MODIFIED,
            )
            if feed_response.status_code == httpx.codes.NOT_MODIFIED:
                return CrawlBatch(items=[], crawl_state={"rss": base_rss_state})

            parsed = self._parse_feed_response(feed_response, feed_url=feed_url)
            sitemap_locs = list(getattr(parsed, "sitemap_locs", [])[: entry_scan_limit * 2])
            if sitemap_locs:
                sitemap_entries: list[dict[str, Any]] = []
                for sitemap_loc in sitemap_locs:
                    if len(sitemap_entries) >= entry_scan_limit * 4:
                        break
                    sitemap_response = self._fetch_feed(
                        client,
                        feed_url=sitemap_loc,
                        rss_state={},
                        crawl_config=crawl_config,
                    )
                    nested = self._parse_feed_response(sitemap_response, feed_url=sitemap_loc)
                    sitemap_entries.extend(list(getattr(nested, "entries", [])))
                sitemap_entries.sort(
                    key=lambda entry: (
                        _to_datetime(entry.get("published_parsed") or entry.get("updated_parsed"))
                        or datetime.min.replace(tzinfo=UTC)
                    ),
                    reverse=True,
                )
                parsed = SimpleNamespace(entries=sitemap_entries)
        items: list[CrawlItem] = []
        entries = list(parsed.entries[:entry_scan_limit])
        seen_urls: set[str] = set()
        with self._open_client(crawl_config=crawl_config) as client:
            for entry in entries:
                if len(items) >= max_items:
                    break
                entry_key = _entry_key(entry)
                published_at = _to_datetime(
                    entry.get("published_parsed") or entry.get("updated_parsed")
                )
                if last_entry_key and entry_key and entry_key == last_entry_key:
                    continue
                if last_published_at is not None and published_at is not None:
                    if published_at < last_published_at:
                        continue
                url = _entry_url(entry, feed_url)
                if not _url_matches_patterns(
                    url,
                    allow_patterns=allow_patterns,
                    deny_patterns=deny_patterns,
                ):
                    continue
                if url in seen_urls or url in recent_urls:
                    continue
                seen_urls.add(url)
                title = entry.get("title")
                summary = entry.get("summary") or ""
                content_blocks = entry.get("content") or []
                content_text = "".join(
                    part.get("value", "") for part in content_blocks if isinstance(part, dict)
                )
                search_text = " ".join(
                    str(part)
                    for part in [title, summary, content_text, url]
                    if isinstance(part, str) and part
                )
                if not _matches_all_terms(search_text, required_all_terms):
                    continue
                if not _matches_any_term(search_text, required_terms):
                    continue
                if not _passes_domain_prefilter(
                    search_text,
                    fetch_article_html=fetch_article_html,
                ):
                    continue
                if not _matches_any_term(search_text, country_terms):
                    continue
                if strict_country_focus and not _matches_country_focus_in_title_or_url(
                    title=title,
                    url=url,
                    country_terms=country_terms,
                ):
                    continue
                if blocked_terms and _matches_blocked_terms(search_text, blocked_terms):
                    continue
                if fetch_article_html and url:
                    response = self._get_with_retries(client, url, context="rss:article")
                    raw_html = response.text
                else:
                    raw_html = entry.get("summary") or ""
                    if entry.get("content"):
                        raw_html = "".join(part.get("value", "") for part in entry["content"])
                items.append(
                    CrawlItem(
                        url=url,
                        raw_html=raw_html,
                        title=title,
                        published_at=published_at,
                        metadata={"feed_url": feed_url},
                    )
                )

        rss_crawl_state = dict(base_rss_state)
        if entries:
            head_entry = entries[0]
            head_published_at = _to_datetime(
                head_entry.get("published_parsed") or head_entry.get("updated_parsed")
            )
            rss_crawl_state.update(
                {
                    "last_entry_key": _entry_key(head_entry),
                    "last_published_at": (
                        head_published_at.isoformat() if head_published_at is not None else None
                    ),
                    "recent_urls": _recent_urls_from_entries(
                        entries,
                        feed_url=feed_url,
                        limit=recent_urls_limit,
                        allow_patterns=allow_patterns,
                        deny_patterns=deny_patterns,
                    ),
                }
            )
        else:
            rss_crawl_state.update(
                {
                    "last_entry_key": None,
                    "last_published_at": None,
                    "recent_urls": [],
                }
            )
        return CrawlBatch(items=items, crawl_state={"rss": rss_crawl_state})
