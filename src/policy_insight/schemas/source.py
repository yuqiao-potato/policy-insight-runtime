from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from policy_insight.domain.enums import CountryCode, CrawlMethod, SourceTier

_STRING_KEYS = {
    "feed_url",
    "entrypoint_url",
    "list_page_url",
    "article_link_selector",
    "content_type",
    "api_provider",
    "api_endpoint",
    "query",
    "country",
    "language",
    "category",
    "market",
    "freshness",
    "sort_by",
    "from",
    "to",
    "content_selector",
    "title_selector",
    "author_selector",
    "published_at_selector",
    "exclude_selector",
    "title_attr",
    "author_attr",
    "published_at_attr",
    "source_kind",
    "institution_role",
}
_INT_KEYS = {
    "max_items",
    "entry_scan_limit",
    "recent_urls_limit",
    "min_clean_text_length",
    "page",
    "offset",
}
_BOOL_KEYS = {
    "fetch_article_html",
    "use_playwright",
}
_STRING_LIST_KEYS = {
    "article_urls",
    "seed_urls",
    "list_page_urls",
    "pdf_urls",
    "url_allow_patterns",
    "url_deny_patterns",
    "url_exclude_patterns",
    "content_selectors",
    "title_selectors",
    "author_selectors",
    "published_at_selectors",
    "exclude_selectors",
    "domains",
    "exclude_domains",
    "search_in",
    "keywords",
    "countries",
    "languages",
    "categories",
    "required_terms",
    "required_all_terms",
    "country_terms",
    "blocked_terms",
}


def _validate_crawl_config(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("crawl_config must be a JSON object")

    normalized = dict(value)
    for key, item in normalized.items():
        if key in _STRING_KEYS and not (isinstance(item, str) and item.strip()):
            raise ValueError(f"crawl_config.{key} must be a non-empty string")
        if key in _INT_KEYS:
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                raise ValueError(f"crawl_config.{key} must be a non-negative integer")
        if key in _BOOL_KEYS and not isinstance(item, bool):
            raise ValueError(f"crawl_config.{key} must be a boolean")
        if key in _STRING_LIST_KEYS:
            if not isinstance(item, list) or any(
                not isinstance(entry, str) or not entry.strip() for entry in item
            ):
                raise ValueError(f"crawl_config.{key} must be a list of non-empty strings")
    return normalized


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
    return [str(item).strip() for item in value if isinstance(item, str) and item.strip()]


def _validate_crawl_requirements(
    *,
    base_url: str,
    crawl_method: CrawlMethod,
    crawl_config: dict[str, Any],
) -> None:
    if crawl_method == CrawlMethod.RSS:
        if _config_string(crawl_config, "feed_url") is None:
            raise ValueError("crawl_config.feed_url is required for rss sources")
        return

    if crawl_method == CrawlMethod.API:
        provider = _config_string(crawl_config, "api_provider")
        if provider is None:
            raise ValueError("crawl_config.api_provider is required for api sources")
        has_query = _config_string(crawl_config, "query") is not None
        has_keywords = bool(_config_string_list(crawl_config, "keywords"))
        if not has_query and not has_keywords:
            raise ValueError(
                "crawl_config.query or crawl_config.keywords is required for api sources"
            )
        return

    if crawl_method != CrawlMethod.CRAWLER:
        return

    has_list_pages = bool(
        _config_string(crawl_config, "list_page_url")
        or _config_string_list(crawl_config, "list_page_urls")
    )
    if has_list_pages and _config_string(crawl_config, "article_link_selector") is None:
        raise ValueError(
            "crawl_config.article_link_selector is required when list_page_url or "
            "list_page_urls is set"
        )

    content_type = (_config_string(crawl_config, "content_type") or "").lower()
    is_pdf_source = content_type == "pdf" or str(base_url).lower().endswith(".pdf")
    if not is_pdf_source:
        return

    has_pdf_targets = bool(
        _config_string(crawl_config, "entrypoint_url")
        or _config_string_list(crawl_config, "pdf_urls")
        or str(base_url).lower().endswith(".pdf")
    )
    if not has_pdf_targets:
        raise ValueError(
            "crawl_config.entrypoint_url or crawl_config.pdf_urls is required for pdf sources"
        )


class SourceBase(BaseModel):
    name: str
    base_url: HttpUrl
    source_tier: SourceTier
    weight: Decimal
    country: CountryCode | None = None
    crawl_method: CrawlMethod
    crawl_interval_hours: int
    crawl_config: dict = Field(default_factory=dict)
    media_group: str | None = None

    @field_validator("crawl_config")
    @classmethod
    def validate_crawl_config(cls, value: dict) -> dict:
        return _validate_crawl_config(value)

    @model_validator(mode="after")
    def validate_crawl_requirements(self) -> SourceBase:
        _validate_crawl_requirements(
            base_url=str(self.base_url),
            crawl_method=self.crawl_method,
            crawl_config=self.crawl_config,
        )
        return self


class SourceCreate(SourceBase):
    is_active: bool = True


class SourceStatusUpdate(BaseModel):
    is_active: bool


class SourceRead(SourceBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    is_active: bool
    crawl_state: dict | None = None
    is_due: bool = False
    next_crawl_at: datetime | None = None
    due_reason: str | None = None
    next_retry_at: datetime | None = None
    consecutive_failures: int = 0
    last_crawl_started_at: datetime | None = None
    last_crawled_at: datetime | None = None
    last_crawl_status: str | None = None
    last_crawl_error: str | None = None
    created_at: datetime
    updated_at: datetime


class SourceSeedResponse(BaseModel):
    created_count: int
    updated_count: int
    unchanged_count: int
    source_ids: list[str]


class CrawlEnqueueResponse(BaseModel):
    source_id: UUID
    status: str
    task_name: str
    already_queued: bool = False
    run_token: str | None = None
    queued_at: datetime | None = None
    due_reason: str | None = None


class CrawlDispatchItemRead(BaseModel):
    source_id: UUID
    status: str
    queued_at: datetime
    run_token: str | None = None
    due_reason: str | None = None
    already_queued: bool = False


class CrawlDispatchResponse(BaseModel):
    queued_source_ids: list[UUID]
    queued_count: int
    as_of: datetime
    queued_sources: list[CrawlDispatchItemRead] = Field(default_factory=list)


class SourceCrawlRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_type: str
    queue_name: str
    entity_type: str | None = None
    entity_id: UUID | None = None
    attempt_no: int
    status: str
    payload: dict = Field(default_factory=dict)
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
