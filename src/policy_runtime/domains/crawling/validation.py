from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from policy_runtime.domains.crawling.contracts import ValidatedRuntimeSourceConfig

_VALID_SOURCE_SEMANTIC_CLASSES = {"event_news", "reference_inventory", "signal_only"}


def validate_runtime_source_crawl_config(record: Mapping[str, Any]) -> ValidatedRuntimeSourceConfig:
    crawl_method = str(record.get("crawl_method") or "web").strip().lower() or "web"
    crawl_config = _normalize_crawl_config(record.get("crawl_config"))
    canonical_crawl_method = "web" if crawl_method == "crawler" else crawl_method
    source_semantic_class = resolve_source_semantic_class(crawl_config, record)

    if canonical_crawl_method == "web" and _has_any(crawl_config, "list_page_urls") and not _text(
        crawl_config, "article_link_selector"
    ):
        raise ValueError("web source with list_page_urls requires article_link_selector")
    if canonical_crawl_method == "api" and not (_text(crawl_config, "query") or _has_any(crawl_config, "keywords")):
        raise ValueError("api source requires query or keywords")
    if canonical_crawl_method == "rss" and not _text(crawl_config, "feed_url"):
        raise ValueError("rss source requires feed_url")

    normalized_crawl_config = dict(crawl_config)
    normalized_crawl_config["source_semantic_class"] = source_semantic_class
    return ValidatedRuntimeSourceConfig(crawl_method=canonical_crawl_method, crawl_config=normalized_crawl_config)


def resolve_source_semantic_class(
    crawl_config: Mapping[str, Any],
    record: Mapping[str, Any] | None = None,
) -> str:
    explicit_value = _semantic_class_text(crawl_config)
    if explicit_value:
        if explicit_value not in _VALID_SOURCE_SEMANTIC_CLASSES:
            raise ValueError("source_semantic_class must be one of event_news, reference_inventory, signal_only")
        return explicit_value

    record_explicit = _record_text(record or {}, "source_semantic_class")
    if record_explicit:
        if record_explicit not in _VALID_SOURCE_SEMANTIC_CLASSES:
            raise ValueError("source_semantic_class must be one of event_news, reference_inventory, signal_only")
        return record_explicit

    source_kind = _text(crawl_config, "source_kind")
    institution_role = _text(crawl_config, "institution_role")
    media_group = _text(crawl_config, "media_group")
    source_name = _record_text(record or {}, "name")

    if _is_reference_inventory(source_name, source_kind, institution_role, media_group, crawl_config):
        return "reference_inventory"
    if _is_signal_only(source_kind, institution_role, media_group, crawl_config):
        return "signal_only"
    return "event_news"


def _normalize_crawl_config(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _has_any(crawl_config: Mapping[str, Any], key: str) -> bool:
    value = crawl_config.get(key)
    if isinstance(value, list):
        return any(str(item).strip() for item in value)
    return bool(_text(crawl_config, key))


def _text(crawl_config: Mapping[str, Any], key: str) -> str:
    value = crawl_config.get(key)
    if isinstance(value, str):
        return value.strip()
    return ""


def _semantic_class_text(crawl_config: Mapping[str, Any]) -> str:
    return _text(crawl_config, "source_semantic_class")


def _record_text(record: Mapping[str, Any], key: str) -> str:
    value = record.get(key)
    if isinstance(value, str):
        return value.strip()
    return ""


def _is_reference_inventory(
    source_name: str,
    source_kind: str,
    institution_role: str,
    media_group: str,
    crawl_config: Mapping[str, Any],
) -> bool:
    if _has_any(crawl_config, "article_urls"):
        return True
    return any(
        keyword in " ".join([source_name, source_kind, institution_role, media_group]).lower()
        for keyword in (
            "lottery regulatory office",
            "national assembly",
            "house of assembly",
            "parliament",
            "regulatory office",
            "guidelines and policies",
            "licensing and permit",
            "approved gaming operators",
            "complaint portal",
            "enabling laws",
        )
    )


def _is_signal_only(
    source_kind: str,
    institution_role: str,
    media_group: str,
    crawl_config: Mapping[str, Any],
) -> bool:
    joined = " ".join([source_kind, institution_role, media_group]).lower()
    if "news_aggregator" in joined or "aggregator" in joined:
        return True
    if _has_any(crawl_config, "feed_url") and _has_any(crawl_config, "required_terms") and _has_any(
        crawl_config, "url_deny_patterns"
    ):
        return "gambling insider" in joined or "association" in joined or "google news" in joined
    return False
