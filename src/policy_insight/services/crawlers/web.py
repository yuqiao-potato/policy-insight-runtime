from __future__ import annotations

import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from urllib.parse import unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

from policy_insight.models.source import Source
from policy_insight.services.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_insight.services.crawlers.metadata import (
    build_http_crawl_metadata,
    build_pdf_crawl_metadata,
)
from policy_insight.services.hash_service import normalize_url_for_hash


@dataclass(slots=True)
class URLDiscoveryResult:
    urls: list[str]
    recent_urls: list[str]
    list_page_conditions: dict[str, dict[str, object]]
    not_modified_urls: list[str]


def _source_crawl_state(source: Source) -> dict:
    if isinstance(source.crawl_state, dict):
        return source.crawl_state
    return {}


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


def _url_condition_map(value: object) -> dict[str, dict[str, object]]:
    if not isinstance(value, dict):
        return {}

    conditions: dict[str, dict[str, object]] = {}
    for url, state in value.items():
        if not isinstance(url, str) or not url.strip() or not isinstance(state, dict):
            continue
        conditions[normalize_url_for_hash(url)] = dict(state)
    return conditions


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


def _looks_like_pdf(url: str, response: httpx.Response) -> bool:
    headers = getattr(response, "headers", {})
    get_header = getattr(headers, "get", lambda *_args, **_kwargs: "")
    content_type = str(get_header("content-type") or "").lower()
    normalized_path = urlparse(url).path.lower()
    return normalized_path.endswith(".pdf") or "application/pdf" in content_type


def _title_from_url(url: str) -> str | None:
    path = unquote(urlparse(url).path or "")
    filename = path.rsplit("/", 1)[-1].strip()
    if not filename:
        return None
    if filename.lower().endswith(".pdf"):
        filename = filename[:-4]
    normalized = " ".join(
        segment for segment in filename.replace("-", " ").replace("_", " ").split() if segment
    )
    return normalized or None


def _crawl_item_from_response(url: str, response: httpx.Response) -> CrawlItem:
    response_url = str(getattr(response, "url", url) or url)
    if _looks_like_pdf(response_url, response):
        reader = PdfReader(BytesIO(response.content))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        return CrawlItem(
            url=response_url,
            raw_html=text,
            title=_title_from_url(response_url),
            metadata=build_pdf_crawl_metadata(response, reader),
        )
    return CrawlItem(
        url=response_url,
        raw_html=response.text,
        metadata=build_http_crawl_metadata(response),
    )


def _verify_tls(crawl_config: dict[str, object]) -> bool:
    return bool(crawl_config.get("verify_tls", True))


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


def _looks_like_challenge_response(response: httpx.Response) -> bool:
    if response.status_code in {
        httpx.codes.ACCEPTED,
        httpx.codes.FORBIDDEN,
        httpx.codes.TOO_MANY_REQUESTS,
    }:
        body = response.text.lower()
        return any(
            token in body
            for token in (
                "sgcaptcha",
                "just a moment",
                "cf-mitigated",
                "enable javascript and cookies",
            )
        )
    return False


class WebCrawler(BaseCrawler):
    def _fetch_with_curl(self, url: str, *, request_headers: dict[str, str]) -> str:
        command = ["curl", "-L", "--silent", "--show-error"]
        user_agent = request_headers.get("User-Agent") or "Mozilla/5.0"
        command.extend(["-A", user_agent])
        for key, value in request_headers.items():
            if key.lower() == "user-agent":
                continue
            command.extend(["-H", f"{key}: {value}"])
        if "Accept" not in request_headers:
            command.extend(
                ["-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"]
            )
        if "Accept-Language" not in request_headers:
            command.extend(["-H", "Accept-Language: en-US,en;q=0.9"])
        command.append(url)
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=max(int(self.timeout), 25)
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or f"curl failed for {url}")
        return result.stdout

    def _open_client(self, *, verify_tls: bool, request_headers: dict[str, str]):
        try:
            return self._client(verify=verify_tls, headers=request_headers or None)
        except TypeError:
            return self._client()

    def crawl(self, source: Source) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        use_playwright = bool(crawl_config.get("use_playwright", False))
        verify_tls = _verify_tls(crawl_config)
        request_headers = _request_headers(crawl_config)
        list_page_urls = self._list_page_urls(source)
        recent_urls: list[str] = []
        web_crawl_state: dict[str, object] = {
            "last_checked_at": datetime.now(UTC).isoformat(),
            "list_page_urls": list_page_urls[:5],
        }
        if use_playwright and list_page_urls:
            discovery = self._discover_article_urls_with_playwright(source, list_page_urls)
            urls = discovery.urls
            recent_urls = discovery.recent_urls
        elif list_page_urls:
            discovery = self._discover_article_urls(
                source,
                list_page_urls,
                verify_tls=verify_tls,
                request_headers=request_headers,
            )
            urls = discovery.urls
            recent_urls = discovery.recent_urls
            web_crawl_state["list_page_conditions"] = discovery.list_page_conditions
            if discovery.not_modified_urls:
                web_crawl_state["not_modified_urls"] = discovery.not_modified_urls[:10]
        else:
            urls = list(self._candidate_urls(source))
            recent_urls = urls[:10]

        if use_playwright and not list_page_urls:
            return CrawlBatch(
                items=[
                    self._fetch_with_playwright(
                        url,
                        wait_until=str(
                            crawl_config.get("playwright_wait_until", "domcontentloaded")
                            or "domcontentloaded"
                        ),
                        timeout_ms=int(crawl_config.get("playwright_timeout_ms", 20000)),
                        post_wait_ms=int(crawl_config.get("playwright_post_wait_ms", 0)),
                    )
                    for url in urls
                ],
                crawl_state={
                    "web": {
                        "last_checked_at": datetime.now(UTC).isoformat(),
                        "last_urls": urls[:10],
                        "recent_urls": recent_urls[:10],
                    }
                },
            )
        items, next_article_conditions, not_modified_urls = self._fetch_http_candidate_urls(
            source,
            urls,
            verify_tls=verify_tls,
            request_headers=request_headers,
        )
        web_crawl_state["article_conditions"] = next_article_conditions
        web_crawl_state["last_urls"] = urls[:10]
        web_crawl_state["recent_urls"] = recent_urls[:10]
        if not_modified_urls:
            existing = web_crawl_state.get("not_modified_urls", [])
            if isinstance(existing, list):
                web_crawl_state["not_modified_urls"] = (existing + not_modified_urls)[:10]
            else:
                web_crawl_state["not_modified_urls"] = not_modified_urls[:10]
        return CrawlBatch(items=items, crawl_state={"web": web_crawl_state})

    def _fetch_http_candidate_urls(
        self,
        source: Source,
        urls: list[str],
        *,
        verify_tls: bool,
        request_headers: dict[str, str],
    ) -> tuple[list[CrawlItem], dict[str, dict[str, object]], list[str]]:
        web_state = _source_crawl_state(source).get("web", {})
        previous_article_conditions = (
            _url_condition_map(web_state.get("article_conditions"))
            if isinstance(web_state, dict)
            else {}
        )
        items: list[CrawlItem] = []
        next_article_conditions: dict[str, dict[str, object]] = {}
        not_modified_urls: list[str] = []
        with self._open_client(verify_tls=verify_tls, request_headers=request_headers) as client:
            for url in urls:
                cache_key = normalize_url_for_hash(url)
                previous_state = previous_article_conditions.get(cache_key)
                response = self._get_with_retries(
                    client,
                    url,
                    context="web:article",
                    headers=self._conditional_request_headers(previous_state),
                    allow_status_codes={httpx.codes.NOT_MODIFIED},
                )
                next_article_conditions[cache_key] = self._conditional_response_state(
                    response,
                    previous_state=previous_state,
                )
                if response.status_code == httpx.codes.NOT_MODIFIED:
                    not_modified_urls.append(url)
                    continue
                if _looks_like_challenge_response(response):
                    crawl_config = (
                        source.crawl_config if isinstance(source.crawl_config, dict) else {}
                    )
                    if bool(crawl_config.get("use_curl_fallback", False)):
                        curl_html = self._fetch_with_curl(url, request_headers=request_headers)
                        items.append(CrawlItem(url=url, raw_html=curl_html))
                        continue
                items.append(_crawl_item_from_response(url, response))
        return items, next_article_conditions, not_modified_urls

    def _candidate_urls(self, source: Source) -> Iterable[str]:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        configured_urls = (
            crawl_config.get("article_urls")
            or crawl_config.get("seed_urls")
            or [crawl_config.get("entrypoint_url") or source.base_url]
        )
        max_items = int(crawl_config.get("max_items", len(configured_urls)))
        return configured_urls[:max_items]

    def _list_page_urls(self, source: Source) -> list[str]:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        configured_urls = crawl_config.get("list_page_urls")
        if isinstance(configured_urls, list) and configured_urls:
            return [str(url).strip() for url in configured_urls if str(url).strip()]
        list_page_url = crawl_config.get("list_page_url")
        if isinstance(list_page_url, str) and list_page_url.strip():
            return [list_page_url.strip()]
        return []

    def _discover_article_urls(
        self,
        source: Source,
        list_page_urls: list[str],
        *,
        verify_tls: bool = True,
        request_headers: dict[str, str] | None = None,
    ) -> URLDiscoveryResult:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        selector = str(crawl_config.get("article_link_selector") or "").strip()
        if not selector:
            urls = list(self._candidate_urls(source))
            return URLDiscoveryResult(
                urls=urls,
                recent_urls=urls[:10],
                list_page_conditions={},
                not_modified_urls=[],
            )

        max_items = int(crawl_config.get("max_items", 10))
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
        web_state = _source_crawl_state(source).get("web", {})
        previous_list_page_conditions = (
            _url_condition_map(web_state.get("list_page_conditions"))
            if isinstance(web_state, dict)
            else {}
        )
        prior_recent_urls_list = (
            _recent_urls(web_state.get("recent_urls"), limit=recent_urls_limit)
            if isinstance(web_state, dict)
            else []
        )
        discovered: list[str] = []
        seen_discovered: set[str] = set()
        recent_discovered: list[str] = []
        seen_recent: set[str] = set()
        next_list_page_conditions: dict[str, dict[str, object]] = {}
        not_modified_urls: list[str] = []

        with self._open_client(
            verify_tls=verify_tls, request_headers=request_headers or {}
        ) as client:
            for list_page_url in list_page_urls:
                cache_key = normalize_url_for_hash(list_page_url)
                previous_state = previous_list_page_conditions.get(cache_key)
                response = self._get_with_retries(
                    client,
                    list_page_url,
                    context="web:list_page",
                    headers=self._conditional_request_headers(previous_state),
                    allow_status_codes={httpx.codes.NOT_MODIFIED},
                )
                next_list_page_conditions[cache_key] = self._conditional_response_state(
                    response,
                    previous_state=previous_state,
                )
                if response.status_code == httpx.codes.NOT_MODIFIED:
                    not_modified_urls.append(list_page_url)
                    continue
                page_html = response.text
                if _looks_like_challenge_response(response):
                    crawl_config = (
                        source.crawl_config if isinstance(source.crawl_config, dict) else {}
                    )
                    if bool(crawl_config.get("use_curl_fallback", False)):
                        page_html = self._fetch_with_curl(
                            str(list_page_url), request_headers=request_headers or {}
                        )
                page_urls = self._extract_article_urls(
                    base_url=str(list_page_url),
                    html=page_html,
                    selector=selector,
                    allow_patterns=allow_patterns,
                    deny_patterns=deny_patterns,
                    required_terms=required_terms,
                )
                for url in page_urls:
                    if url not in seen_recent and len(recent_discovered) < recent_urls_limit:
                        seen_recent.add(url)
                        recent_discovered.append(url)
                    if url in seen_discovered:
                        continue
                    seen_discovered.add(url)
                    discovered.append(url)
                    if len(discovered) >= max_items:
                        for prior_url in prior_recent_urls_list:
                            if len(recent_discovered) >= recent_urls_limit:
                                break
                            if prior_url in seen_recent:
                                continue
                            seen_recent.add(prior_url)
                            recent_discovered.append(prior_url)
                        return URLDiscoveryResult(
                            urls=discovered,
                            recent_urls=recent_discovered,
                            list_page_conditions=next_list_page_conditions,
                            not_modified_urls=not_modified_urls,
                        )
        for prior_url in prior_recent_urls_list:
            if len(recent_discovered) >= recent_urls_limit:
                break
            if prior_url in seen_recent:
                continue
            seen_recent.add(prior_url)
            recent_discovered.append(prior_url)
        return URLDiscoveryResult(
            urls=discovered,
            recent_urls=recent_discovered,
            list_page_conditions=next_list_page_conditions,
            not_modified_urls=not_modified_urls,
        )

    def _discover_article_urls_with_playwright(
        self,
        source: Source,
        list_page_urls: list[str],
    ) -> URLDiscoveryResult:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        selector = str(crawl_config.get("article_link_selector") or "").strip()
        if not selector:
            urls = list(self._candidate_urls(source))
            return URLDiscoveryResult(
                urls=urls,
                recent_urls=urls[:10],
                list_page_conditions={},
                not_modified_urls=[],
            )

        allow_patterns = _pattern_list(crawl_config, "url_allow_patterns")
        deny_patterns = _pattern_list(
            crawl_config,
            "url_deny_patterns",
            "url_exclude_patterns",
        )
        required_terms = _pattern_list(crawl_config, "required_terms")
        max_items = int(crawl_config.get("max_items", 10))
        recent_urls_limit = max(
            max_items,
            int(crawl_config.get("recent_urls_limit", max_items * 2)),
        )
        web_state = _source_crawl_state(source).get("web", {})
        prior_recent_urls = (
            set(_recent_urls(web_state.get("recent_urls"), limit=recent_urls_limit))
            if isinstance(web_state, dict)
            else set()
        )
        discovered: list[str] = []
        seen_discovered: set[str] = set()
        recent_discovered: list[str] = []
        seen_recent: set[str] = set()
        for list_page_url in list_page_urls:
            wait_until = str(
                crawl_config.get("playwright_wait_until", "domcontentloaded") or "domcontentloaded"
            )
            timeout_ms = int(crawl_config.get("playwright_timeout_ms", 20000))
            post_wait_ms = int(crawl_config.get("playwright_post_wait_ms", 0))
            html = self._fetch_with_playwright(
                str(list_page_url),
                wait_until=wait_until,
                timeout_ms=timeout_ms,
                post_wait_ms=post_wait_ms,
            ).raw_html
            page_urls = self._extract_article_urls(
                base_url=str(list_page_url),
                html=html,
                selector=selector,
                allow_patterns=allow_patterns,
                deny_patterns=deny_patterns,
                required_terms=required_terms,
            )
            for url in page_urls:
                if url not in seen_recent and len(recent_discovered) < recent_urls_limit:
                    seen_recent.add(url)
                    recent_discovered.append(url)
                if url in prior_recent_urls or url in seen_discovered:
                    continue
                seen_discovered.add(url)
                discovered.append(url)
                if len(discovered) >= max_items:
                    return URLDiscoveryResult(
                        urls=discovered,
                        recent_urls=recent_discovered,
                        list_page_conditions={},
                        not_modified_urls=[],
                    )
        return URLDiscoveryResult(
            urls=discovered,
            recent_urls=recent_discovered,
            list_page_conditions={},
            not_modified_urls=[],
        )

    def _extract_article_urls(
        self,
        *,
        base_url: str,
        html: str,
        selector: str,
        allow_patterns: list[str],
        deny_patterns: list[str],
        required_terms: list[str],
    ) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        seen: set[str] = set()
        for element in soup.select(selector):
            href = element.get("href")
            if not href:
                candidate_text = element.get_text(" ", strip=True)
                if candidate_text.startswith(("http://", "https://", "/")):
                    href = candidate_text
            if not href:
                continue
            normalized = self._normalize_url(base_url, href)
            if normalized is None:
                continue
            searchable_path = unquote(urlparse(normalized).path or "")
            search_text = " ".join(
                part for part in [searchable_path, element.get_text(" ", strip=True)] if part
            )
            if not _matches_any_term(search_text, required_terms):
                continue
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
        return urls

    def _normalize_url(self, base_url: str, href: str) -> str | None:
        candidate = href.strip()
        if not candidate or candidate.startswith("#") or candidate.startswith("javascript:"):
            return None
        absolute_url = urljoin(base_url, candidate)
        parsed = urlparse(absolute_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return normalize_url_for_hash(parsed._replace(fragment="").geturl())

    def _fetch_with_playwright(
        self,
        url: str,
        *,
        wait_until: str = "domcontentloaded",
        timeout_ms: int = 20000,
        post_wait_ms: int = 0,
    ) -> CrawlItem:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(ignore_https_errors=True)
            page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            if post_wait_ms > 0:
                page.wait_for_timeout(post_wait_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 5000))
            except Exception:
                pass
            content = page.content()
            browser.close()
        return CrawlItem(url=url, raw_html=content)
