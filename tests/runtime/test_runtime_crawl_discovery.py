from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.web import WebCrawler
from policy_runtime.infrastructure.crawlers.rss import RSSCrawler
from policy_runtime.infrastructure.crawlers.discovery import (
    build_discovery_rules,
    discover_article_urls_from_list_page,
    filter_candidate_urls,
    truncate_recent_urls,
)


def test_discover_article_urls_from_list_page_filters_homepage_noise() -> None:
    html = """
    <html>
      <body>
        <nav>
          <a href="/">Home</a>
          <a href="/news">News</a>
          <a href="/about">About</a>
        </nav>
        <main>
          <article>
            <a href="/articles/policy-update">Policy Update</a>
          </article>
          <article>
            <a href="/articles/second-update?utm_source=home">Second Update</a>
          </article>
        </main>
      </body>
    </html>
    """

    urls = discover_article_urls_from_list_page(
        html,
        base_url="https://example.com/news",
        article_link_selector="a[href]",
    )

    assert urls == [
        "https://example.com/articles/policy-update",
        "https://example.com/articles/second-update",
    ]


def test_filter_candidate_urls_applies_required_and_blocked_terms() -> None:
    source = RuntimeSourceRecord(
        id="src-web",
        name="Web Source",
        base_url="https://example.com",
        crawl_method="web",
    )

    urls = filter_candidate_urls(
        [
            "https://example.com/articles/policy-update",
            "https://example.com/articles/press-release",
            "https://example.com/articles/community-roundup",
        ],
        source=source,
        required_terms=["policy"],
        blocked_terms=["press", "roundup"],
    )

    assert urls == ["https://example.com/articles/policy-update"]


def test_filter_candidate_urls_keeps_candidate_when_any_required_term_matches() -> None:
    source = RuntimeSourceRecord(
        id="src-web",
        name="Web Source",
        base_url="https://example.com",
        crawl_method="web",
    )

    urls = filter_candidate_urls(
        [
            "https://example.com/articles/1 illegal gaming notice from lagos state",
            "https://example.com/articles/general-update",
        ],
        source=source,
        required_terms=["gaming board", "illegal gaming", "unlicensed gaming"],
        blocked_terms=[],
    )

    assert urls == ["https://example.com/articles/1 illegal gaming notice from lagos state"]


def test_filter_candidate_urls_ignores_domain_name_when_matching_required_terms() -> None:
    source = RuntimeSourceRecord(
        id="src-igaming-today",
        name="iGaming Today",
        base_url="https://www.igamingtoday.com",
        crawl_method="web",
    )

    urls = filter_candidate_urls(
        [
            "https://www.igamingtoday.com/company-newsroom-update",
            "https://www.igamingtoday.com/brazil-gaming-tax-update",
        ],
        source=source,
        required_terms=["gaming"],
        blocked_terms=[],
    )

    assert urls == ["https://www.igamingtoday.com/brazil-gaming-tax-update"]


def test_filter_candidate_urls_applies_allow_and_deny_patterns() -> None:
    source = RuntimeSourceRecord(
        id="src-web",
        name="Web Source",
        base_url="https://example.com",
        crawl_method="web",
    )

    urls = filter_candidate_urls(
        [
            "https://example.com/news/archive/march-2026",
            "https://example.com/announcements/suspension-notice",
            "https://example.com/contact",
        ],
        source=source,
        required_terms=[],
        blocked_terms=[],
        allow_patterns=["/announcements/"],
        deny_patterns=["/news/archive/"],
    )

    assert urls == ["https://example.com/announcements/suspension-notice"]


def test_default_igaming_today_source_filters_review_and_evergreen_noise_urls() -> None:
    default_sources = json.loads(
        (Path(__file__).resolve().parents[2] / "src/policy_runtime/app/bootstrap/default_sources.json").read_text()
    )
    igaming_today = next(row for row in default_sources if row["name"] == "iGaming Today")
    rules = build_discovery_rules(igaming_today["crawl_config"])
    source = RuntimeSourceRecord(
        id="src-igaming-today",
        name="iGaming Today",
        base_url="https://www.igamingtoday.com",
        crawl_method="web",
    )

    urls = filter_candidate_urls(
        [
            "https://www.igamingtoday.com/mighty-mania-slot-review",
            "https://www.igamingtoday.com/editorial-guidelines-at-igamingtoday-com",
            "https://www.igamingtoday.com/responsible-gambling-at-igamingtoday-com",
            "https://www.igamingtoday.com/gambling-regulations-in-somalia",
            "https://www.igamingtoday.com/gambling-regulation-in-spain",
            "https://www.igamingtoday.com/brazil-betting-tax-update",
        ],
        source=source,
        required_terms=rules.required_terms,
        blocked_terms=rules.blocked_terms,
        allow_patterns=rules.allow_patterns,
        deny_patterns=rules.deny_patterns,
    )

    assert urls == ["https://www.igamingtoday.com/brazil-betting-tax-update"]


def test_truncate_recent_urls_keeps_newest_urls_first() -> None:
    urls = [
        "https://example.com/articles/1",
        "https://example.com/articles/2",
        "https://example.com/articles/3",
    ]

    assert truncate_recent_urls(urls, recent_urls_limit=2) == [
        "https://example.com/articles/1",
        "https://example.com/articles/2",
    ]


def test_rss_crawler_filters_blocked_and_required_entries(monkeypatch) -> None:
    class FakeResponse:
        content = b"<rss></rss>"

    class FakeEntry:
        def items(self):
            return {
                "link": "https://example.com/articles/policy-update",
                "title": "Policy Update",
                "summary": "Relevant change landed.",
                "published_parsed": datetime(2026, 5, 19, 8, 30, tzinfo=UTC).timetuple(),
            }.items()

    class FakeParsed:
        entries = [
            FakeEntry(),
            {
                "link": "https://example.com/articles/general-update",
                "title": "General Update",
                "summary": "Blocked topic.",
                "published_parsed": datetime(2026, 5, 19, 9, 30, tzinfo=UTC).timetuple(),
            },
        ]

    crawler = RSSCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda url, **kwargs: FakeResponse(), raising=False)
    import policy_runtime.infrastructure.crawlers.rss as rss_module

    monkeypatch.setattr(rss_module.feedparser, "parse", lambda content: FakeParsed(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-rss",
            name="RSS Source",
            base_url="https://example.com/feed",
            crawl_method="rss",
            crawl_config={
                "feed_url": "https://example.com/feed",
                "required_terms": ["policy"],
                "blocked_terms": ["blocked"],
            },
        )
    )

    assert len(batch.items) == 1
    assert batch.items[0].url == "https://example.com/articles/policy-update"
    assert batch.items[0].published_at == datetime(2026, 5, 19, 8, 30, tzinfo=UTC)


def test_rss_crawler_uses_longer_timeout_and_curl_fallback_for_google_news_search(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeResponse:
        content = b"<rss></rss>"

    class FakeParsed:
        entries = []

    crawler = RSSCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    def fake_fetch_bytes(url, *, timeout_override, use_curl_fallback=False, **kwargs):
        captured["timeout"] = timeout_override
        captured["use_curl_fallback"] = use_curl_fallback
        return FakeResponse()

    monkeypatch.setattr(crawler, "_fetch_bytes", fake_fetch_bytes, raising=False)
    import policy_runtime.infrastructure.crawlers.rss as rss_module

    monkeypatch.setattr(rss_module.feedparser, "parse", lambda content: FakeParsed(), raising=False)

    crawler.crawl(
        RuntimeSourceRecord(
            id="src-rss-google-news",
            name="Google News Search",
            base_url="https://news.google.com/rss/search?q=test",
            crawl_method="rss",
            crawl_config={
                "feed_url": "https://news.google.com/rss/search?q=site%3Aparliament.go.ke%20tax",
            },
        )
    )

    assert captured["timeout"] >= 45.0
    assert captured["use_curl_fallback"] is True


def test_rss_crawler_reuses_feed_etag_and_updates_state(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeResponse:
        content = b"<rss></rss>"
        headers = {"etag": 'W/"feed-2"', "last-modified": "Mon, 19 May 2026 08:00:00 GMT"}
        status_code = 200

    class FakeParsed:
        entries = [
            {
                "link": "https://example.com/articles/policy-update",
                "title": "Policy Update",
                "summary": "Relevant change landed.",
                "published_parsed": datetime(2026, 5, 19, 8, 30, tzinfo=UTC).timetuple(),
            }
        ]

    crawler = RSSCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    def fake_fetch_bytes(url, *, headers=None, **kwargs):
        captured["headers"] = headers
        return FakeResponse()

    monkeypatch.setattr(crawler, "_fetch_bytes", fake_fetch_bytes, raising=False)
    import policy_runtime.infrastructure.crawlers.rss as rss_module

    monkeypatch.setattr(rss_module.feedparser, "parse", lambda content: FakeParsed(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-rss-stateful",
            name="RSS Stateful",
            base_url="https://example.com/feed",
            crawl_method="rss",
            crawl_state={
                "rss": {
                    "feed_etag": 'W/"feed-1"',
                    "feed_modified": "Sun, 18 May 2026 08:00:00 GMT",
                    "recent_urls": ["https://example.com/articles/already-seen"],
                }
            },
            crawl_config={
                "feed_url": "https://example.com/feed",
                "required_terms": ["policy"],
            },
        )
    )

    assert captured["headers"]["If-None-Match"] == 'W/"feed-1"'
    assert captured["headers"]["If-Modified-Since"] == "Sun, 18 May 2026 08:00:00 GMT"
    assert batch.crawl_state["rss"]["feed_etag"] == 'W/"feed-2"'
    assert batch.crawl_state["rss"]["feed_modified"] == "Mon, 19 May 2026 08:00:00 GMT"
    assert batch.crawl_state["rss"]["feed_status_code"] == 200
    assert batch.crawl_state["rss"]["not_modified"] is False
    assert batch.crawl_state["rss"]["recent_urls"] == ["https://example.com/articles/policy-update"]


def test_rss_crawler_returns_empty_items_for_not_modified_feed(monkeypatch) -> None:
    class FakeResponse:
        content = b""
        headers = {"etag": 'W/"feed-1"', "last-modified": "Mon, 19 May 2026 08:00:00 GMT"}
        status_code = 304

    crawler = RSSCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda *args, **kwargs: FakeResponse(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-rss-304",
            name="RSS 304",
            base_url="https://example.com/feed",
            crawl_method="rss",
            crawl_state={"rss": {"recent_urls": ["https://example.com/articles/seen-1"]}},
            crawl_config={"feed_url": "https://example.com/feed"},
        )
    )

    assert batch.items == []
    assert batch.crawl_state["rss"]["feed_status_code"] == 304
    assert batch.crawl_state["rss"]["not_modified"] is True
    assert batch.crawl_state["rss"]["recent_urls"] == ["https://example.com/articles/seen-1"]


def test_web_crawler_defaults_to_curl_fallback_for_transport_resilience(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeDocument:
        url = "https://example.com/articles/policy-update"
        text = "<html><head><title>Policy Update</title></head><body><h1>Policy Update</h1></body></html>"
        headers = {"content-type": "text/html"}

    crawler = WebCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    def fake_fetch_document(url, *, timeout_override, use_curl_fallback=False, **kwargs):
        captured["timeout"] = timeout_override
        captured["use_curl_fallback"] = use_curl_fallback
        return FakeDocument()

    monkeypatch.setattr(crawler, "_fetch_document", fake_fetch_document, raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-web-resilient",
            name="Web Source",
            base_url="https://example.com",
            crawl_method="web",
            crawl_config={
                "article_urls": ["https://example.com/articles/policy-update"],
            },
        )
    )

    assert captured["use_curl_fallback"] is True
    assert captured["timeout"] >= 15.0
    assert len(batch.items) == 1


def test_web_crawler_persists_recent_urls_and_list_page_conditions(monkeypatch) -> None:
    requested: list[tuple[str, dict[str, str] | None]] = []

    class FakeDocument:
        def __init__(self, *, url: str, text: str, headers: dict[str, str]) -> None:
            self.url = url
            self.text = text
            self.headers = headers

    crawler = WebCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    def fake_fetch_document(url, *, headers=None, **kwargs):
        requested.append((url, headers))
        if url == "https://example.com/news":
            return FakeDocument(
                url=url,
                text="""
                <html><body>
                  <a href="/articles/policy-update">Policy Update</a>
                  <a href="/articles/second-update">Second Update</a>
                </body></html>
                """,
                headers={"content-type": "text/html", "etag": '"page-2"', "last-modified": "Mon, 19 May 2026 09:00:00 GMT"},
            )
        return FakeDocument(
            url=url,
            text=f"<html><head><title>{url}</title></head><body><h1>{url}</h1></body></html>",
            headers={"content-type": "text/html", "etag": '"article-1"'},
        )

    monkeypatch.setattr(crawler, "_fetch_document", fake_fetch_document, raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-web-stateful",
            name="Web Stateful",
            base_url="https://example.com",
            crawl_method="web",
            crawl_state={
                "web": {
                    "recent_urls": ["https://example.com/articles/already-seen"],
                    "list_page_conditions": {
                        "https://example.com/news": {
                            "etag": '"page-1"',
                            "modified": "Sun, 18 May 2026 09:00:00 GMT",
                        }
                    },
                }
            },
            crawl_config={
                "list_page_urls": ["https://example.com/news"],
                "article_link_selector": "a[href]",
                "recent_urls_limit": 3,
            },
        )
    )

    assert requested[0][1]["If-None-Match"] == '"page-1"'
    assert requested[0][1]["If-Modified-Since"] == "Sun, 18 May 2026 09:00:00 GMT"
    assert batch.crawl_state["web"]["recent_urls"] == [
        "https://example.com/articles/policy-update",
        "https://example.com/articles/second-update",
        "https://example.com/articles/already-seen",
    ]
    assert "https://example.com/news" in batch.crawl_state["web"]["list_page_conditions"]
    assert batch.crawl_state["web"]["list_page_conditions"]["https://example.com/news"]["etag"] == '"page-2"'
    assert "https://example.com/articles/policy-update" in batch.crawl_state["web"]["article_conditions"]


def test_web_crawler_preserves_prior_recent_urls_when_list_page_not_modified(monkeypatch) -> None:
    class FakeDocument:
        url = "https://example.com/news"
        text = ""
        headers = {"content-type": "text/html", "etag": '"page-1"', "last-modified": "Mon, 19 May 2026 09:00:00 GMT"}
        status_code = 304

    crawler = WebCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_document", lambda *args, **kwargs: FakeDocument(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-web-304",
            name="Web 304",
            base_url="https://example.com",
            crawl_method="web",
            crawl_state={
                "web": {
                    "recent_urls": ["https://example.com/articles/seen-1"],
                    "list_page_conditions": {"https://example.com/news": {"etag": '"page-1"'}},
                }
            },
            crawl_config={
                "list_page_urls": ["https://example.com/news"],
                "article_link_selector": "a[href]",
            },
        )
    )

    assert batch.crawl_state["web"]["recent_urls"] == ["https://example.com/articles/seen-1"]
    assert batch.crawl_state["web"]["not_modified_urls"] == ["https://example.com/news"]


def test_web_crawler_reuses_article_conditions_when_refetching_recent_article(monkeypatch) -> None:
    requested: list[tuple[str, dict[str, str] | None]] = []

    class FakeDocument:
        def __init__(
            self,
            *,
            url: str,
            text: str,
            headers: dict[str, str],
            status_code: int = 200,
        ) -> None:
            self.url = url
            self.text = text
            self.headers = headers
            self.status_code = status_code

    crawler = WebCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    def fake_fetch_document(url, *, headers=None, **kwargs):
        requested.append((url, headers))
        if url == "https://example.com/news":
            return FakeDocument(
                url=url,
                text="",
                headers={"etag": '"page-1"', "last-modified": "Mon, 19 May 2026 09:00:00 GMT"},
                status_code=304,
            )
        return FakeDocument(
            url=url,
            text="<html><head><title>Policy Update</title></head><body><h1>Policy Update</h1></body></html>",
            headers={"etag": '"article-2"', "last-modified": "Mon, 19 May 2026 10:00:00 GMT"},
        )

    monkeypatch.setattr(crawler, "_fetch_document", fake_fetch_document, raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-web-article-conditions",
            name="Web Article Conditions",
            base_url="https://example.com",
            crawl_method="web",
            crawl_state={
                "web": {
                    "recent_urls": ["https://example.com/articles/seen-1"],
                    "list_page_conditions": {
                        "https://example.com/news": {
                            "etag": '"page-1"',
                            "modified": "Mon, 19 May 2026 09:00:00 GMT",
                        }
                    },
                    "article_conditions": {
                        "https://example.com/articles/seen-1": {
                            "etag": '"article-1"',
                            "modified": "Mon, 19 May 2026 08:00:00 GMT",
                        }
                    },
                }
            },
            crawl_config={
                "list_page_urls": ["https://example.com/news"],
                "article_link_selector": "a[href]",
            },
        )
    )

    assert requested[1][0] == "https://example.com/articles/seen-1"
    assert requested[1][1]["If-None-Match"] == '"article-1"'
    assert requested[1][1]["If-Modified-Since"] == "Mon, 19 May 2026 08:00:00 GMT"
    assert batch.crawl_state["web"]["article_conditions"]["https://example.com/articles/seen-1"]["etag"] == '"article-2"'


def test_web_crawler_extracts_published_at_from_page_body_date(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeDocument:
        url = "https://example.com/articles/policy-update"
        text = """
        <html>
          <head><title>Policy Update</title></head>
          <body>
            <h1>Policy Update</h1>
            <i class="fa fa-calendar-alt mr-1"></i> 10 Apr, 2026
          </body>
        </html>
        """
        headers = {"content-type": "text/html"}

    crawler = WebCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    def fake_fetch_document(url, *, timeout_override, use_curl_fallback=False, **kwargs):
        captured["timeout"] = timeout_override
        return FakeDocument()

    monkeypatch.setattr(crawler, "_fetch_document", fake_fetch_document, raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-web-date",
            name="Web Source",
            base_url="https://example.com",
            crawl_method="web",
            crawl_config={
                "article_urls": ["https://example.com/articles/policy-update"],
            },
        )
    )

    assert len(batch.items) == 1
    assert batch.items[0].published_at is not None
    assert batch.items[0].published_at.year == 2026
    assert batch.items[0].published_at.month == 4
    assert batch.items[0].published_at.day == 10


def test_web_crawler_prefers_h1_over_site_suffix_title_noise(monkeypatch) -> None:
    class FakeDocument:
        url = "https://www.igamingtoday.com/spain-considers-celebrity-and-influencer-gambling-ads-restrictions/"
        text = """
        <html>
          <head>
            <title>Spain Considers Celebrity and Influencer Gambling Ads Restrictions - iGamingToday.com - News, insights and Slots review</title>
            <meta property="article:published_time" content="2026-05-19T12:17:32+00:00" />
          </head>
          <body>
            <article>
              <h1>Spain Considers Celebrity and Influencer Gambling Ads Restrictions</h1>
              <p>Spain opened a public consultation on gambling advertising restrictions.</p>
            </article>
          </body>
        </html>
        """
        headers = {"content-type": "text/html"}

    crawler = WebCrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)

    monkeypatch.setattr(crawler, "_fetch_document", lambda *args, **kwargs: FakeDocument(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-igaming-today-title",
            name="iGaming Today",
            base_url="https://www.igamingtoday.com",
            crawl_method="web",
            crawl_config={
                "article_urls": [
                    "https://www.igamingtoday.com/spain-considers-celebrity-and-influencer-gambling-ads-restrictions/"
                ],
            },
        )
    )

    assert len(batch.items) == 1
    assert batch.items[0].title == "Spain Considers Celebrity and Influencer Gambling Ads Restrictions"
