from __future__ import annotations

import pytest

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord, ValidatedRuntimeSourceConfig
from policy_runtime.domains.crawling.validation import validate_runtime_source_crawl_config


def test_validate_runtime_source_crawl_config_rejects_list_page_without_article_selector() -> None:
    with pytest.raises(ValueError, match="article_link_selector"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "web",
                "crawl_config": {
                    "list_page_urls": ["https://example.com/news"],
                },
            }
        )


def test_validate_runtime_source_crawl_config_normalizes_blank_and_crawler_methods_to_web() -> None:
    blank_result = validate_runtime_source_crawl_config({"crawl_config": {}})
    crawler_result = validate_runtime_source_crawl_config({"crawl_method": "crawler", "crawl_config": {}})

    assert blank_result == ValidatedRuntimeSourceConfig(
        crawl_method="web",
        crawl_config={"source_semantic_class": "event_news"},
    )
    assert crawler_result == ValidatedRuntimeSourceConfig(
        crawl_method="web",
        crawl_config={"source_semantic_class": "event_news"},
    )


@pytest.mark.parametrize(
    ("record", "expected_source_semantic_class"),
    [
        (
            {
                "crawl_method": "rss",
                "crawl_config": {
                    "feed_url": "https://example.com/feed",
                    "source_kind": "industry_media",
                    "institution_role": "trade_publication",
                },
            },
            "event_news",
        ),
        (
            {
                "crawl_method": "crawler",
                "crawl_config": {
                    "entrypoint_url": "https://example.com/policies",
                    "source_kind": "government_body",
                    "institution_role": "legislature",
                },
            },
            "event_news",
        ),
    ],
)
def test_validate_runtime_source_crawl_config_infers_source_semantic_class(
    record: dict[str, object],
    expected_source_semantic_class: str,
) -> None:
    result = validate_runtime_source_crawl_config(record)

    assert result.crawl_config["source_semantic_class"] == expected_source_semantic_class


def test_validate_runtime_source_crawl_config_preserves_explicit_source_semantic_class() -> None:
    result = validate_runtime_source_crawl_config(
        {
            "crawl_method": "rss",
            "crawl_config": {
                "feed_url": "https://example.com/feed",
                "source_kind": "industry_media",
                "institution_role": "trade_publication",
                "source_semantic_class": "reference_inventory",
            },
        }
    )

    assert result.crawl_config["source_semantic_class"] == "reference_inventory"


def test_validate_runtime_source_crawl_config_rejects_invalid_source_semantic_class() -> None:
    with pytest.raises(ValueError, match="source_semantic_class"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "rss",
                "crawl_config": {
                    "feed_url": "https://example.com/feed",
                    "source_semantic_class": "bogus",
                },
            }
        )


def test_validate_runtime_source_crawl_config_rejects_crawler_alias_without_article_selector() -> None:
    with pytest.raises(ValueError, match="article_link_selector"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "crawler",
                "crawl_config": {
                    "list_page_urls": ["https://example.com/news"],
                },
            }
        )


def test_validate_runtime_source_crawl_config_rejects_api_source_without_query_or_keywords() -> None:
    with pytest.raises(ValueError, match="query|keywords"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "api",
                "crawl_config": {
                    "api_provider": "newsapi",
                },
            }
        )


def test_validate_runtime_source_crawl_config_rejects_rss_source_without_feed_url() -> None:
    with pytest.raises(ValueError, match="feed_url"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "rss",
                "crawl_config": {},
            }
        )


def test_runtime_source_record_derives_source_semantic_class_from_crawl_config() -> None:
    record = RuntimeSourceRecord(
        id="src-1",
        name="Example Source",
        crawl_config={
            "source_kind": "aggregator",
            "institution_role": "news_aggregator",
        },
    )

    assert record.source_semantic_class == "signal_only"


def test_validate_runtime_source_crawl_config_rejects_invalid_source_semantic_class_in_seed() -> None:
    with pytest.raises(ValueError, match="source_semantic_class"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "rss",
                "crawl_config": {
                    "feed_url": "https://example.com/feed",
                    "source_kind": "industry_media",
                    "institution_role": "trade_publication",
                    "source_semantic_class": "invalid",
                },
            }
        )
