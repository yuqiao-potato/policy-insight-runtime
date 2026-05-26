from __future__ import annotations

import httpx
import json
from types import SimpleNamespace

import pytest

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.api import APICrawler
from policy_runtime.infrastructure.crawlers import base as crawler_base
import policy_runtime.infrastructure.crawlers.fetch as crawler_fetch


def test_api_crawler_retries_transient_timeout_and_returns_items(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        text = json.dumps(
            {
                "items": [
                    {
                        "url": "https://example.com/articles/policy-update",
                        "title": "Policy Update",
                        "summary": "Key change landed.",
                    }
                ]
            }
        )

    class FakeClient:
        def __enter__(self):
            return self

            def __exit__(self, exc_type, exc, tb):
                return False

    crawler = APICrawler(max_retries=1, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda url, **kwargs: FakeResponse(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-api",
            name="API Source",
            base_url="https://api.example.com/feed",
            crawl_method="api",
            crawl_config={
                "api_params": {"country": "US", "limit": 5},
            },
        )
    )

    assert len(batch.items) == 1
    assert batch.items[0].url == "https://example.com/articles/policy-update"
    assert batch.items[0].title == "Policy Update"


def test_api_crawler_builds_newsapi_request_from_provider_config(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        text = json.dumps(
            {
                "articles": [
                    {
                        "url": "https://example.com/articles/newsapi-policy-update",
                        "title": "NewsAPI Policy Update",
                        "description": "Key change landed.",
                        "publishedAt": "2026-05-19T08:00:00Z",
                        "source": {"name": "Example Source"},
                    }
                ]
            }
        )

    class FakeClient:
        def __enter__(self):
            return self

            def __exit__(self, exc_type, exc, tb):
                return False

    crawler = APICrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda url, **kwargs: FakeResponse(), raising=False)
    monkeypatch.setattr(
        "policy_runtime.infrastructure.crawlers.api.RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                newsapi_api_key="newsapi-key",
                newsapi_base_url="https://newsapi.org/v2",
                gnews_api_key="",
                gnews_base_url="https://gnews.io/api/v4",
                bing_news_api_key="",
                bing_news_base_url="https://api.bing.microsoft.com/v7.0/news",
                mediastack_api_key="",
                mediastack_base_url="https://api.mediastack.com/v1",
            )
        ),
        raising=False,
    )

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-api-newsapi",
            name="NewsAPI Source",
            base_url="https://newsapi.org/",
            crawl_method="api",
            crawl_config={
                "api_provider": "newsapi",
                "api_endpoint": "everything",
                "query": "gambling nigeria",
                "language": "en",
                "domains": ["example.com"],
                "search_in": ["title", "description"],
                "sort_by": "publishedAt",
                "api_params": {"pageSize": 5},
            },
        )
    )

    assert len(batch.items) == 1
    assert batch.items[0].url == "https://example.com/articles/newsapi-policy-update"
    assert batch.items[0].title == "NewsAPI Policy Update"


def test_base_crawler_client_disables_host_env_network_settings(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(crawler_base.httpx, "Client", FakeClient, raising=False)

    crawler = APICrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    client = crawler._client()

    assert isinstance(client, FakeClient)
    assert captured["trust_env"] is False


def test_fetch_document_uses_curl_fallback_for_transport_failures(monkeypatch) -> None:
    calls: list[str] = []

    class FakeHttpxClient:
        def __init__(self, **kwargs):
            calls.append("httpx")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url, params=None):
            raise httpx.ConnectError("connection failed")

    class FakeCompleted:
        stdout = "<html><body>fallback</body></html>"

    monkeypatch.setattr(crawler_fetch.httpx, "Client", FakeHttpxClient, raising=False)
    monkeypatch.setattr(
        crawler_fetch.subprocess,
        "run",
        lambda command, check, capture_output, text: calls.append("curl") or FakeCompleted(),
        raising=False,
    )

    with pytest.raises(httpx.ConnectError):
        crawler_fetch.fetch_document(
            "https://example.com/article",
            timeout=3.0,
            use_curl_fallback=False,
        )

    document = crawler_fetch.fetch_document(
        "https://example.com/article",
        timeout=3.0,
        use_curl_fallback=True,
    )

    assert document.text == "<html><body>fallback</body></html>"
    assert calls == ["httpx", "httpx", "curl"]


def test_api_crawler_filters_by_required_terms_and_recent_limit(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {
                "articles": [
                    {
                        "url": "https://example.com/articles/1",
                        "title": "Policy Update One",
                        "description": "Required term present.",
                    },
                    {
                        "url": "https://example.com/articles/2",
                        "title": "General Update",
                        "description": "Required term missing.",
                    },
                    {
                        "url": "https://example.com/articles/3",
                        "title": "Policy Update Two",
                        "description": "Required term present.",
                    },
                ]
            }

    crawler = APICrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda url, **kwargs: FakeResponse(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-api-filtered",
            name="API Source",
            base_url="https://api.example.com/feed",
            crawl_method="api",
            crawl_config={
                "required_terms": ["policy"],
                "recent_urls_limit": 1,
            },
        )
    )

    assert [item.url for item in batch.items] == ["https://example.com/articles/1"]


def test_api_crawler_accepts_item_when_any_required_term_matches(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {
                "articles": [
                    {
                        "url": "https://example.com/articles/1",
                        "title": "Lagos public notice on illegal gaming",
                        "description": "State authority warns against illegal gaming operators.",
                    },
                    {
                        "url": "https://example.com/articles/2",
                        "title": "General market update",
                        "description": "No gaming signal.",
                    },
                ]
            }

    crawler = APICrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda url, **kwargs: FakeResponse(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-api-any-required",
            name="API Source",
            base_url="https://api.example.com/feed",
            crawl_method="api",
            crawl_config={
                "required_terms": ["gaming board", "illegal gaming", "unlicensed gaming"],
            },
        )
    )

    assert [item.url for item in batch.items] == ["https://example.com/articles/1"]


def test_api_crawler_applies_allow_patterns_to_item_urls(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> object:
            return {
                "articles": [
                    {
                        "url": "https://reuters.com/world/africa/lagos-power-grid",
                        "title": "Lagos power grid update",
                        "description": "Nigeria business update.",
                    },
                    {
                        "url": "https://guardian.ng/news/illegal-gaming-crackdown",
                        "title": "Illegal gaming crackdown in Lagos",
                        "description": "Regulators target illegal gaming operators.",
                    },
                ]
            }

    crawler = APICrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(crawler, "_fetch_bytes", lambda url, **kwargs: FakeResponse(), raising=False)

    batch = crawler.crawl(
        RuntimeSourceRecord(
            id="src-api-allow",
            name="API Source",
            base_url="https://api.example.com/feed",
            crawl_method="api",
            crawl_config={
                "required_terms": ["illegal gaming", "gaming"],
                "url_allow_patterns": ["guardian.ng"],
            },
        )
    )

    assert [item.url for item in batch.items] == [
        "https://guardian.ng/news/illegal-gaming-crackdown"
    ]
def test_api_crawler_requires_gnews_api_key(monkeypatch) -> None:
    crawler = APICrawler(max_retries=0, backoff_seconds=0.0, max_backoff_seconds=0.0)
    monkeypatch.setattr(
        "policy_runtime.infrastructure.crawlers.api.RuntimeSettings",
        SimpleNamespace(
            from_env=lambda: SimpleNamespace(
                newsapi_api_key="",
                newsapi_base_url="https://newsapi.org/v2",
                gnews_api_key="",
                gnews_base_url="https://gnews.io/api/v4",
                bing_news_api_key="",
                bing_news_base_url="https://api.bing.microsoft.com/v7.0/news",
                mediastack_api_key="",
                mediastack_base_url="https://api.mediastack.com/v1",
            )
        ),
        raising=False,
    )

    with pytest.raises(ValueError, match="gnews api key is required"):
        crawler.crawl(
            RuntimeSourceRecord(
                id="src-api-gnews",
                name="GNews Source",
                base_url="https://gnews.io/",
                crawl_method="api",
                crawl_config={
                    "api_provider": "gnews",
                    "query": "gambling nigeria",
                },
            )
        )


def test_fetch_backend_respects_tls_headers_and_curl_fallback(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    class FakeResponse:
        status_code = 200
        text = "ok"
        content = b"ok"
        headers = {"content-type": "text/plain"}
        url = "https://example.com/article"

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url: str, **kwargs):
            calls.append((url, kwargs))
            raise httpx.ConnectError("boom", request=httpx.Request("GET", url))

    monkeypatch.setattr(crawler_fetch.httpx, "Client", FakeClient, raising=False)
    monkeypatch.setattr(
        crawler_fetch.subprocess,
        "run",
        lambda command, check, capture_output, text: type(
            "Result",
            (),
            {"stdout": "fallback ok"},
        )(),
        raising=False,
    )

    document = crawler_fetch.fetch_document(
        "https://example.com/article",
        timeout=3.0,
        verify_tls=False,
        use_curl_fallback=True,
        request_headers={"X-Test": "1"},
    )

    assert document.url == "https://example.com/article"
    assert document.text == "fallback ok"
    assert calls[0][1]["verify"] is False
    assert calls[0][1]["headers"]["X-Test"] == "1"


def test_fetch_document_allows_304_not_modified_without_raising(monkeypatch) -> None:
    class FakeResponse:
        status_code = 304
        text = ""
        content = b""
        headers = {"etag": 'W/"feed-1"', "last-modified": "Mon, 19 May 2026 08:00:00 GMT"}
        url = "https://example.com/feed"

        def raise_for_status(self) -> None:
            raise httpx.HTTPStatusError(
                "not modified",
                request=httpx.Request("GET", self.url),
                response=self,
            )

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url: str, params=None):
            return FakeResponse()

    monkeypatch.setattr(crawler_fetch.httpx, "Client", FakeClient, raising=False)

    document = crawler_fetch.fetch_document(
        "https://example.com/feed",
        timeout=3.0,
        request_headers={"If-None-Match": 'W/"feed-0"'},
    )

    assert document.status_code == 304
    assert document.headers["etag"] == 'W/"feed-1"'


def test_fetch_document_preserves_status_code_for_success_responses(monkeypatch) -> None:
    class FakeResponse:
        status_code = 200
        text = "ok"
        content = b"ok"
        headers = {"content-type": "text/plain"}
        url = "https://example.com/article"

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url: str, params=None):
            return FakeResponse()

    monkeypatch.setattr(crawler_fetch.httpx, "Client", FakeClient, raising=False)

    document = crawler_fetch.fetch_document(
        "https://example.com/article",
        timeout=3.0,
    )

    assert document.status_code == 200
