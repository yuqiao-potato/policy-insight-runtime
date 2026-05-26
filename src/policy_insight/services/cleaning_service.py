from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

try:
    from readability import Document
except Exception:  # pragma: no cover
    Document = None

from policy_insight.core.published_at import infer_published_at_from_url_hint
from policy_insight.domain.enums import ArticleState, EntityType, RelevanceLabel, SourceTier
from policy_insight.domain.events import (
    CLEANED_ARTICLE_FILTERED,
    CLEANED_ARTICLE_READY_FOR_MATCHING,
)
from policy_insight.models.content import CleanedArticle, RawContent
from policy_insight.models.source import Source
from policy_insight.services.outbox_service import enqueue_outbox_event
from policy_insight.services.relevance_service import (
    RelevanceResult,
    analyze_relevance,
    build_semantic_summary,
    detect_countries,
)
from policy_insight.services.state_transition_service import record_state_transition

_SPACE_RE = re.compile(r"\s+")
_DATE_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:?\d{2})?)?)")
_HUMAN_DATE_FORMATS = (
    "%d %b, %Y",
    "%d %B, %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%B %d, %Y",
    "%b %d, %Y",
)
_WORDPRESS_SHORTCODE_RE = re.compile(
    r"\[(?:pdf-embedder|embed|gallery|caption|video|audio|playlist|contact-form-7|wpforms)[^\]]*\]",
    re.IGNORECASE,
)
_MIN_CLEAN_TEXT_LENGTH = 40
_MIN_CLEAN_ALPHA_CHARS = 20
_KEYWORD_BLOB_HINTS = (
    "fishing crackdown",
    "cross border",
    "authority",
    "regulations",
    "enforcement",
)
_STATIC_INVENTORY_PAGE_TITLES = {
    "approved operators",
    "complaint portal",
    "fct lottery regulation office",
    "federal republic of nigeria",
    "gaming categories",
    "guidelines and policies",
}


@dataclass(slots=True)
class CleanedDocument:
    title: str | None
    clean_text: str
    author: str | None
    published_at: datetime | None
    metadata: dict[str, Any]


@dataclass(slots=True)
class CleanArticleResult:
    article_id: str
    state: str
    relevance_label: str | None
    should_continue: bool


@dataclass(slots=True)
class CleaningDecision:
    state: ArticleState
    relevance_label: str | None
    should_continue: bool


def _normalize_whitespace(text: str) -> str:
    return _SPACE_RE.sub(" ", text.strip())


def _strip_wordpress_shortcodes(text: str) -> str:
    return _WORDPRESS_SHORTCODE_RE.sub(" ", text)


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        pass
    normalized = _normalize_whitespace(value.replace("Sept ", "Sep "))
    for fmt in _HUMAN_DATE_FORMATS:
        try:
            return datetime.strptime(normalized, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _metadata_datetime(metadata: dict[str, Any], *keys: str) -> datetime | None:
    for key in keys:
        parsed = _parse_datetime(_normalize_metadata_text(metadata.get(key)))
        if parsed is not None:
            return parsed
    return None


def _extract_meta(soup: BeautifulSoup, *keys: str) -> str | None:
    for key in keys:
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
    return None


def _source_crawl_config(source: Source | None) -> dict[str, Any]:
    if source is None:
        return {}
    if isinstance(source.crawl_config, dict):
        return source.crawl_config
    return {}


def _extract_selector_text(soup: BeautifulSoup, selector: str | None) -> str | None:
    if not selector:
        return None
    try:
        nodes = soup.select(selector)
    except Exception:
        return None
    if not nodes:
        return None
    text = " ".join(node.get_text(" ", strip=True) for node in nodes)
    normalized = _normalize_whitespace(text)
    return normalized or None


def _extract_first_selector_text(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for selector in selectors:
        extracted = _extract_selector_text(soup, selector)
        if extracted is not None:
            return extracted
    return None


def _extract_selector_attr(
    soup: BeautifulSoup,
    selector: str | None,
    attr_name: str,
) -> str | None:
    if not selector:
        return None
    try:
        node = soup.select_one(selector)
    except Exception:
        return None
    if node is None:
        return None
    value = node.get(attr_name)
    if value is None:
        return None
    normalized = _normalize_whitespace(str(value))
    return normalized or None


def _extract_first_selector_attr(
    soup: BeautifulSoup,
    selectors: list[str],
    attr_name: str,
) -> str | None:
    for selector in selectors:
        extracted = _extract_selector_attr(soup, selector, attr_name)
        if extracted is not None:
            return extracted
    return None


def _drop_selectors(soup: BeautifulSoup | None, selectors: list[str]) -> BeautifulSoup | None:
    if soup is None or not selectors:
        return soup
    for selector in selectors:
        if not selector:
            continue
        try:
            nodes = soup.select(selector)
        except Exception:
            continue
        for node in nodes:
            node.decompose()
    return soup


def _config_selectors(
    crawl_config: dict[str, Any],
    singular_key: str,
    plural_key: str,
) -> list[str]:
    selectors: list[str] = []
    plural_value = crawl_config.get(plural_key)
    if isinstance(plural_value, list):
        selectors.extend(
            str(selector).strip() for selector in plural_value if str(selector).strip()
        )
    singular_value = crawl_config.get(singular_key)
    if isinstance(singular_value, str) and singular_value.strip():
        selectors.append(singular_value.strip())
    return selectors


def _config_attr(crawl_config: dict[str, Any], key: str) -> str | None:
    value = crawl_config.get(key)
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _config_int(crawl_config: dict[str, Any], key: str, default: int) -> int:
    value = crawl_config.get(key)
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return default
        try:
            return max(int(normalized), 0)
        except ValueError:
            return default
    return default


def _normalize_metadata_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = _normalize_whitespace(value)
    return normalized or None


def _json_ld_items(value: object) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if isinstance(value, dict):
        items.append(value)
        graph = value.get("@graph")
        if isinstance(graph, list):
            for entry in graph:
                items.extend(_json_ld_items(entry))
    elif isinstance(value, list):
        for entry in value:
            items.extend(_json_ld_items(entry))
    return items


def _extract_json_ld_nodes(soup: BeautifulSoup | None) -> list[dict[str, Any]]:
    if soup is None:
        return []

    nodes: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_value = script.string or script.get_text(strip=True)
        if not isinstance(raw_value, str) or not raw_value.strip():
            continue
        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            continue
        nodes.extend(_json_ld_items(parsed))
    return nodes


def _extract_json_ld_author(value: object) -> str | None:
    if isinstance(value, str):
        return _normalize_whitespace(value) or None
    if isinstance(value, dict):
        for key in ("name", "alternateName"):
            normalized = _normalize_metadata_text(value.get(key))
            if normalized is not None:
                return normalized
    if isinstance(value, list):
        names = [name for item in value if (name := _extract_json_ld_author(item)) is not None]
        if names:
            return _normalize_whitespace(", ".join(names)) or None
    return None


def _extract_json_ld_metadata(
    soup: BeautifulSoup | None,
) -> tuple[str | None, str | None, datetime | None]:
    title: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    for node in _extract_json_ld_nodes(soup):
        if title is None:
            title = _normalize_metadata_text(node.get("headline")) or _normalize_metadata_text(
                node.get("name")
            )
        if author is None:
            author = _extract_json_ld_author(node.get("author"))
        if published_at is None:
            for key in ("datePublished", "dateModified", "dateCreated"):
                published_at = _parse_datetime(_normalize_metadata_text(node.get(key)))
                if published_at is not None:
                    break
        if title is not None and author is not None and published_at is not None:
            break
    return title, author, published_at


def _extract_first_selector_value(
    soup: BeautifulSoup,
    selectors: list[str],
    attr_name: str | None = None,
) -> str | None:
    if attr_name:
        extracted = _extract_first_selector_attr(soup, selectors, attr_name)
        if extracted is not None:
            return extracted
    return _extract_first_selector_text(soup, selectors)


def extract_cleaned_document(
    raw_html: str,
    source: Source | None = None,
    metadata: dict[str, Any] | None = None,
) -> CleanedDocument:
    candidate_html = raw_html
    title: str | None = None
    metadata = dict(metadata or {})
    crawl_config = _source_crawl_config(source)
    content_selectors = _config_selectors(crawl_config, "content_selector", "content_selectors")
    title_selectors = _config_selectors(crawl_config, "title_selector", "title_selectors")
    author_selectors = _config_selectors(crawl_config, "author_selector", "author_selectors")
    published_at_selectors = _config_selectors(
        crawl_config,
        "published_at_selector",
        "published_at_selectors",
    )
    exclude_selectors = _config_selectors(crawl_config, "exclude_selector", "exclude_selectors")
    title_attr = _config_attr(crawl_config, "title_attr")
    author_attr = _config_attr(crawl_config, "author_attr")
    published_at_attr = _config_attr(crawl_config, "published_at_attr") or "datetime"
    original_soup = (
        BeautifulSoup(raw_html, "html.parser") if "<" in raw_html and ">" in raw_html else None
    )
    rendered_soup: BeautifulSoup | None = None
    original_soup = _drop_selectors(original_soup, exclude_selectors)
    if original_soup is not None:
        configured_content = _extract_first_selector_text(original_soup, content_selectors)
        if configured_content:
            candidate_html = configured_content
        configured_title = _extract_first_selector_value(
            original_soup,
            title_selectors,
            title_attr,
        )
        if configured_title:
            title = configured_title
    metadata_title = _normalize_metadata_text(metadata.get("title"))
    metadata_author = _normalize_metadata_text(metadata.get("author"))
    metadata_published_at = _metadata_datetime(metadata, "published_at")
    metadata_fallback_published_at = _metadata_datetime(
        metadata,
        "http_last_modified",
        "last_modified",
        "pdf_modification_date",
        "pdf_creation_date",
    )
    json_ld_title, json_ld_author, json_ld_published_at = _extract_json_ld_metadata(original_soup)
    configured_author = (
        _extract_first_selector_value(original_soup, author_selectors, author_attr)
        if original_soup is not None
        else None
    )
    configured_published_raw = (
        _extract_first_selector_value(
            original_soup,
            published_at_selectors,
            published_at_attr,
        )
        if original_soup is not None
        else None
    )
    configured_published_at = _parse_datetime(configured_published_raw)
    if title is None and metadata_title is not None:
        title = metadata_title
    if Document is not None and "<html" in raw_html.lower():
        if not (
            isinstance(candidate_html, str)
            and "<" not in candidate_html
            and ">" not in candidate_html
            and candidate_html.strip()
        ):
            readability_input = str(original_soup) if original_soup is not None else raw_html
            doc = Document(readability_input)
            candidate_html = doc.summary(html_partial=True)
            if title is None:
                title = _normalize_whitespace(doc.short_title()) or None

    if "<" in candidate_html and ">" in candidate_html:
        soup = BeautifulSoup(candidate_html, "html.parser")
        rendered_soup = soup
        text = " ".join(soup.stripped_strings)
        author = metadata_author or configured_author
        if author is None:
            author = _extract_meta(
                soup,
                "author",
                "article:author",
                "parsely-author",
                "dc.creator",
            )
        if author is None and original_soup is not None:
            author = _extract_meta(
                original_soup,
                "author",
                "article:author",
                "parsely-author",
                "dc.creator",
            )
        if author is None:
            author = json_ld_author
        published_at = metadata_published_at or configured_published_at or json_ld_published_at
        published_raw = None
        if published_at is None:
            published_raw = (
                _extract_meta(
                    soup,
                    "article:published_time",
                    "article:modified_time",
                    "pubdate",
                    "date",
                    "og:updated_time",
                    "parsely-pub-date",
                    "publication_date",
                    "datePublished",
                    "dc.date",
                )
                if original_soup is not None
                else None
            )
            if published_raw is None:
                published_raw = _extract_meta(
                    original_soup if original_soup is not None else soup,
                    "article:published_time",
                    "article:modified_time",
                    "pubdate",
                    "date",
                    "og:updated_time",
                    "parsely-pub-date",
                    "publication_date",
                    "datePublished",
                    "dc.date",
                )
            if original_soup is not None:
                if published_raw is None:
                    time_node = original_soup.find("time")
                    if time_node is not None:
                        published_raw = time_node.get("datetime") or time_node.get_text(
                            " ",
                            strip=True,
                        )
        if published_at is None:
            published_at = _parse_datetime(published_raw)
    else:
        text = candidate_html
        author = metadata_author or configured_author or json_ld_author
        rendered_soup = original_soup
        published_at = metadata_published_at or configured_published_at or json_ld_published_at
        if published_at is None and original_soup is not None:
            published_raw = _extract_meta(
                original_soup,
                "article:published_time",
                "article:modified_time",
                "pubdate",
                "date",
                "og:updated_time",
                "parsely-pub-date",
                "publication_date",
                "datePublished",
                "dc.date",
            )
            if published_raw is None:
                time_node = original_soup.find("time")
                if time_node is not None:
                    published_raw = time_node.get("datetime") or time_node.get_text(
                        " ",
                        strip=True,
                    )
            published_at = _parse_datetime(published_raw)

    fallback_soup = original_soup if original_soup is not None else rendered_soup
    if author is None and fallback_soup is not None:
        author = _extract_meta(
            fallback_soup,
            "author",
            "article:author",
            "parsely-author",
            "dc.creator",
        )
    if author is None:
        author = json_ld_author

    if title is None:
        title = json_ld_title
    if title is None:
        title_tag = fallback_soup.find("title") if fallback_soup is not None else None
        title = _normalize_whitespace(title_tag.get_text()) if title_tag else None
    if title is None and fallback_soup is not None:
        title = _extract_meta(
            fallback_soup,
            "og:title",
            "twitter:title",
        )

    meta_description = (
        _extract_meta(
            fallback_soup,
            "description",
            "og:description",
            "twitter:description",
        )
        if fallback_soup is not None
        else None
    )
    normalized_text = _normalize_whitespace(_strip_wordpress_shortcodes(text))
    alpha_chars = sum(1 for char in normalized_text if char.isalpha())
    if (
        len(normalized_text) < _MIN_CLEAN_TEXT_LENGTH or alpha_chars < _MIN_CLEAN_ALPHA_CHARS
    ) and meta_description is not None:
        normalized_text = meta_description
    inferred_published_at, inferred_precision = infer_published_at_from_url_hint(
        _normalize_metadata_text(metadata.get("canonical_url"))
        or _normalize_metadata_text(metadata.get("url"))
    )
    if published_at is None:
        if (
            inferred_published_at is not None
            and inferred_precision == "month"
            and metadata_fallback_published_at is not None
            and metadata_fallback_published_at.year == inferred_published_at.year
            and metadata_fallback_published_at.month == inferred_published_at.month
        ):
            published_at = metadata_fallback_published_at
        else:
            published_at = inferred_published_at
    if published_at is None:
        published_at = metadata_fallback_published_at
    if published_at is None:
        match = _DATE_PATTERN.search(raw_html)
        published_at = _parse_datetime(match.group(1)) if match else None

    return CleanedDocument(
        title=title,
        clean_text=normalized_text,
        author=author,
        published_at=published_at,
        metadata=metadata,
    )


def get_cleaned_article_by_raw_content(
    session: Session,
    raw_content_id: UUID,
) -> CleanedArticle | None:
    return session.scalar(
        sa.select(CleanedArticle).where(CleanedArticle.raw_content_id == raw_content_id)
    )


def _is_clean_text_usable(text: str, source: Source | None = None) -> bool:
    normalized = _normalize_whitespace(text)
    crawl_config = _source_crawl_config(source)
    min_clean_text_length = _config_int(
        crawl_config,
        "min_clean_text_length",
        _MIN_CLEAN_TEXT_LENGTH,
    )
    if len(normalized) < min_clean_text_length:
        return False
    alpha_chars = sum(1 for char in normalized if char.isalpha())
    return alpha_chars >= _MIN_CLEAN_ALPHA_CHARS


def _build_filtered_relevance_result(
    cleaned_document: CleanedDocument,
    *,
    source: Source,
) -> RelevanceResult:
    countries = detect_countries(
        cleaned_document.clean_text,
        fallback_country=source.country,
    )
    return RelevanceResult(
        is_relevant=False,
        label=RelevanceLabel.NO,
        countries=countries,
        event_type_hint=None,
        semantic_summary=build_semantic_summary(cleaned_document.clean_text),
        semantic_keywords=[],
    )


def _is_redirect_stub(cleaned_document: CleanedDocument) -> bool:
    normalized_title = _normalize_whitespace(cleaned_document.title or "").lower()
    normalized_text = _normalize_whitespace(cleaned_document.clean_text).lower()
    return normalized_title == "redirecting..." or (
        "redirecting..." in normalized_text
        and "if you are not redirected automatically" in normalized_text
    )


def _is_archive_listing_page(cleaned_document: CleanedDocument) -> bool:
    url = _normalize_metadata_text(cleaned_document.metadata.get("url")) or ""
    normalized_url = url.lower()
    normalized_title = _normalize_whitespace(cleaned_document.title or "").lower()
    normalized_text = _normalize_whitespace(cleaned_document.clean_text).lower()
    return "/archive/" in normalized_url and (
        normalized_title.startswith("gbt | news - ")
        or normalized_title.startswith("news - ")
        or normalized_text.startswith("news - ")
    )


def _looks_like_keyword_blob(cleaned_document: CleanedDocument) -> bool:
    normalized_text = _normalize_whitespace(cleaned_document.clean_text)
    if not normalized_text:
        return False
    if len(normalized_text) < 120:
        return False
    comma_count = normalized_text.count(",")
    sentence_count = normalized_text.count(".")
    if comma_count < 6 or sentence_count > 1:
        return False
    lowered = normalized_text.lower()
    hint_count = sum(1 for hint in _KEYWORD_BLOB_HINTS if hint in lowered)
    return hint_count >= 2


def _is_static_inventory_page(cleaned_document: CleanedDocument) -> bool:
    normalized_title = _normalize_whitespace(cleaned_document.title or "").lower()
    if normalized_title in _STATIC_INVENTORY_PAGE_TITLES:
        return True
    normalized_text = _normalize_whitespace(cleaned_document.clean_text).lower()
    return normalized_text in _STATIC_INVENTORY_PAGE_TITLES


def _noise_override_result(
    cleaned_document: CleanedDocument,
    *,
    source: Source,
) -> tuple[CleaningDecision, RelevanceResult] | None:
    if _is_redirect_stub(cleaned_document) or _is_archive_listing_page(cleaned_document):
        relevance = _build_filtered_relevance_result(cleaned_document, source=source)
        return (
            CleaningDecision(
                state=ArticleState.FILTERED,
                relevance_label=RelevanceLabel.NO.value,
                should_continue=False,
            ),
            relevance,
        )
    if _is_static_inventory_page(cleaned_document):
        relevance = _build_filtered_relevance_result(cleaned_document, source=source)
        return (
            CleaningDecision(
                state=ArticleState.FILTERED,
                relevance_label=RelevanceLabel.NO.value,
                should_continue=False,
            ),
            relevance,
        )
    if _looks_like_keyword_blob(cleaned_document):
        relevance = _build_filtered_relevance_result(cleaned_document, source=source)
        return (
            CleaningDecision(
                state=ArticleState.FILTERED,
                relevance_label=RelevanceLabel.NO.value,
                should_continue=False,
            ),
            relevance,
        )
    return None


def evaluate_cleaning_pipeline(
    cleaned_document: CleanedDocument,
    *,
    source: Source,
    use_llm: bool = True,
) -> tuple[CleaningDecision, RelevanceResult | None]:
    if not _is_clean_text_usable(cleaned_document.clean_text, source):
        return (
            CleaningDecision(
                state=ArticleState.ERROR,
                relevance_label=None,
                should_continue=False,
            ),
            None,
        )

    override = _noise_override_result(cleaned_document, source=source)
    if override is not None:
        return override

    relevance = analyze_relevance(
        text=cleaned_document.clean_text,
        source_tier=SourceTier(
            source.source_tier.value if hasattr(source.source_tier, "value") else source.source_tier
        ),
        fallback_country=source.country,
        use_llm=use_llm,
    )
    should_continue = relevance.label == RelevanceLabel.YES
    next_state = ArticleState.MATCHING if should_continue else ArticleState.FILTERED
    return (
        CleaningDecision(
            state=next_state,
            relevance_label=relevance.label.value,
            should_continue=should_continue,
        ),
        relevance,
    )


def _mark_cleaning_error(
    session: Session,
    *,
    article: CleanedArticle,
    raw_content: RawContent,
    cleaned_document: CleanedDocument,
    reason: str,
) -> CleanArticleResult:
    article.title = cleaned_document.title
    article.clean_text = cleaned_document.clean_text
    article.author = cleaned_document.author
    article.published_at = cleaned_document.published_at
    article.is_relevant = None
    article.relevance_label = None
    article.countries = []
    article.event_type_hint = None
    article.semantic_summary = None
    article.semantic_keywords = []
    article.current_state = ArticleState.ERROR
    session.add(article)
    session.flush()
    record_state_transition(
        session,
        entity_type=EntityType.ARTICLE,
        entity_id=article.id,
        from_state=ArticleState.CLEANING.value,
        to_state=ArticleState.ERROR.value,
        triggered_by="cleaning_worker",
        reason=reason,
        metadata={"raw_content_id": str(raw_content.id)},
    )
    session.commit()
    return CleanArticleResult(
        article_id=str(article.id),
        state=ArticleState.ERROR.value,
        relevance_label=None,
        should_continue=False,
    )


def clean_raw_content_record(session: Session, raw_content_id: UUID) -> CleanArticleResult:
    raw_content = session.get(RawContent, raw_content_id)
    if raw_content is None:
        raise ValueError(f"Raw content not found: {raw_content_id}")

    source = session.get(Source, raw_content.source_id)
    if source is None:
        raise ValueError(f"Source not found for raw content: {raw_content_id}")

    article = get_cleaned_article_by_raw_content(session, raw_content_id)
    if article is None:
        article = CleanedArticle(
            raw_content_id=raw_content.id,
            source_id=source.id,
            source_tier=source.source_tier,
            clean_text="",
            current_state=ArticleState.RAW_QUEUED,
        )
        session.add(article)
        session.flush()

    previous_state = (
        article.current_state.value
        if hasattr(article.current_state, "value")
        else str(article.current_state)
    )
    article.current_state = ArticleState.CLEANING
    session.add(article)
    session.flush()
    record_state_transition(
        session,
        entity_type=EntityType.ARTICLE,
        entity_id=article.id,
        from_state=previous_state,
        to_state=ArticleState.CLEANING.value,
        triggered_by="cleaning_worker",
        reason="Begin content cleaning",
    )

    crawl_metadata = (
        dict(raw_content.crawl_metadata)
        if isinstance(getattr(raw_content, "crawl_metadata", None), dict)
        else {}
    )
    if getattr(raw_content, "url", None) and "url" not in crawl_metadata:
        crawl_metadata["url"] = raw_content.url
    if getattr(raw_content, "canonical_url", None) and "canonical_url" not in crawl_metadata:
        crawl_metadata["canonical_url"] = raw_content.canonical_url
    cleaned_document = extract_cleaned_document(
        raw_content.raw_html,
        source,
        metadata=crawl_metadata,
    )
    decision, relevance = evaluate_cleaning_pipeline(
        cleaned_document,
        source=source,
    )
    if decision.state == ArticleState.ERROR:
        return _mark_cleaning_error(
            session,
            article=article,
            raw_content=raw_content,
            cleaned_document=cleaned_document,
            reason="Content cleaning produced insufficient text",
        )
    if relevance is None:  # pragma: no cover
        raise RuntimeError("Expected relevance result for non-error cleaning decision")

    article.title = cleaned_document.title
    article.clean_text = cleaned_document.clean_text
    article.author = cleaned_document.author
    article.published_at = cleaned_document.published_at
    article.is_relevant = relevance.is_relevant
    article.relevance_label = relevance.label
    article.countries = relevance.countries
    article.event_type_hint = relevance.event_type_hint
    article.semantic_summary = relevance.semantic_summary
    article.semantic_keywords = relevance.semantic_keywords

    next_state = decision.state
    article.current_state = next_state
    session.add(article)
    session.flush()
    record_state_transition(
        session,
        entity_type=EntityType.ARTICLE,
        entity_id=article.id,
        from_state=ArticleState.CLEANING.value,
        to_state=next_state.value,
        triggered_by="cleaning_worker",
        reason="Content cleaned and relevance assessed",
        metadata={"relevance_label": relevance.label.value},
    )

    event_name = (
        CLEANED_ARTICLE_READY_FOR_MATCHING if decision.should_continue else CLEANED_ARTICLE_FILTERED
    )
    enqueue_outbox_event(
        session,
        aggregate_type="cleaned_article",
        aggregate_id=article.id,
        event_name=event_name,
        payload={
            "article_id": str(article.id),
            "raw_content_id": str(raw_content.id),
            "state": next_state.value,
            "relevance_label": relevance.label.value,
        },
        idempotency_key=f"cleaned_article:{article.id}:{next_state.value}",
    )
    session.commit()

    return CleanArticleResult(
        article_id=str(article.id),
        state=next_state.value,
        relevance_label=decision.relevance_label,
        should_continue=decision.should_continue,
    )
