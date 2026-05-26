from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any

from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from policy_runtime.domains.crawling.country_attribution import infer_country_hints
from policy_runtime.domains.crawling.materialization import should_materialize_runtime_article
from policy_runtime.domains.crawling.relevance import evaluate_crawl_relevance
from policy_runtime.domains.crawling.validation import resolve_source_semantic_class
from policy_runtime.infrastructure.db.models import RuntimeArticleModel, RuntimeRawContentModel
from policy_runtime.infrastructure.db.models import RuntimeSourceModel
from policy_insight.services.hash_service import compute_content_hash


@dataclass(slots=True)
class CrawlItemPayload:
    url: str
    raw_html: str
    canonical_url: str | None = None
    title: str = ""
    published_at: datetime | None = None
    collected_at: datetime | None = None
    crawl_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class IngestResult:
    created: bool
    raw_content_id: str
    article_id: str
    title: str
    canonical_url: str
    content_hash: str
    rejected: bool = False
    rejection_reason: str = ""


def ingest_crawl_item(
    session: Session,
    *,
    source_id: str,
    crawl_run_id: str,
    item: CrawlItemPayload,
) -> IngestResult:
    raw_url = item.url.strip()
    canonical_candidate = item.canonical_url.strip() if item.canonical_url is not None else ""
    canonical_url = canonical_candidate or raw_url
    if not canonical_url:
        raise ValueError("canonical_url cannot be blank after fallback")

    title = item.title.strip()
    clean_text = _normalize_text(item.raw_html)
    content_hash = _compute_content_hash(canonical_url, item.raw_html)
    source = session.get(RuntimeSourceModel, source_id)
    if source is None:
        raise ValueError(f"unknown runtime source: {source_id}")

    source_semantic_class = _source_semantic_class(source, item.crawl_metadata)

    existing_raw = _load_existing_raw_content(
        session,
        source_id=source_id,
        canonical_url=canonical_url,
        content_hash=content_hash,
    )
    if existing_raw is not None:
        if _backfill_existing_raw_content_metadata(existing_raw, item):
            session.flush()
        return _build_duplicate_result(
            session,
            existing_raw,
            canonical_url=canonical_url,
            title=item.title.strip(),
            source_id=source_id,
            clean_text=_normalize_text(item.raw_html),
            source_semantic_class=source_semantic_class,
            published_at=item.published_at,
        )

    effective_metadata = _merge_source_rules(source, item.crawl_metadata)
    country_hints = infer_country_hints(
        source_country=source.country,
        title=title,
        clean_text=clean_text,
        url=canonical_url,
        crawl_metadata=effective_metadata,
    )
    relevance = evaluate_crawl_relevance(
        url=canonical_url,
        title=title,
        clean_text=clean_text,
        required_terms=_terms_from_metadata(effective_metadata, "required_terms"),
        country_terms=_terms_from_metadata(effective_metadata, "country_terms"),
        blocked_terms=_terms_from_metadata(effective_metadata, "blocked_terms"),
        published_at_present=item.published_at is not None,
    )
    try:
        normalization_metadata_json = json.dumps(
            {
                "relevance": {
                    "is_relevant": relevance.is_relevant,
                    "relevance_label": relevance.relevance_label,
                    "diagnostics": {
                        "reason_codes": relevance.diagnostics.reason_codes,
                        "matched_required_terms": relevance.diagnostics.matched_required_terms,
                        "matched_blocked_terms": relevance.diagnostics.matched_blocked_terms,
                        "time_semantics": relevance.diagnostics.time_semantics,
                    },
                }
            },
            ensure_ascii=True,
            sort_keys=True,
        )
        raw_content = RuntimeRawContentModel(
            source_id=source_id,
            crawl_run_id=crawl_run_id,
            url=raw_url,
            canonical_url=canonical_url,
            content_hash=content_hash,
            raw_html=item.raw_html,
            title=title,
            published_at=item.published_at,
            collected_at=item.collected_at or datetime.now(UTC),
            crawl_metadata_json=json.dumps(effective_metadata, sort_keys=True),
        )
        session.add(raw_content)
        session.flush()

        if not should_materialize_runtime_article(
            source_semantic_class=source_semantic_class,
            relevance=relevance,
            published_at_present=item.published_at is not None,
        ):
            return IngestResult(
                created=True,
                raw_content_id=raw_content.id,
                article_id="",
                title=title,
                canonical_url=canonical_url,
                content_hash=content_hash,
                rejected=True,
                rejection_reason=_materialization_rejection_reason(
                    source_semantic_class=source_semantic_class,
                    relevance_label=relevance.relevance_label,
                    published_at_present=item.published_at is not None,
                ),
            )

        article = RuntimeArticleModel(
            raw_content_id=raw_content.id,
            source_id=source_id,
            title=title,
            clean_text=clean_text,
            published_at=item.published_at,
            country_hints_json=json.dumps(country_hints, ensure_ascii=True),
            is_relevant=relevance.is_relevant,
            relevance_label=relevance.relevance_label,
            normalization_metadata_json=normalization_metadata_json,
        )
        session.add(article)
        session.flush()
    except IntegrityError:
        existing_raw = _load_existing_raw_content(
            session,
            source_id=source_id,
            canonical_url=canonical_url,
            content_hash=content_hash,
        )
        if existing_raw is not None:
            if _backfill_existing_raw_content_metadata(existing_raw, item):
                session.flush()
            return _build_duplicate_result(
                session,
                existing_raw,
                canonical_url=canonical_url,
                title=item.title.strip(),
                source_id=source_id,
            clean_text=clean_text,
            source_semantic_class=source_semantic_class,
            published_at=item.published_at,
        )
        raise

    return IngestResult(
        created=True,
        rejected=False,
        rejection_reason="",
        raw_content_id=raw_content.id,
        article_id=article.id,
        title=article.title,
        canonical_url=canonical_url,
        content_hash=content_hash,
    )


def _normalize_text(raw_html: str) -> str:
    html_to_parse = _extract_primary_content_html(raw_html)
    parser = _PlainTextHTMLParser()
    parser.feed(html_to_parse)
    parser.close()

    lines: list[str] = []
    for line in "".join(parser.parts).splitlines():
        cleaned = " ".join(line.split())
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _extract_body_html(raw_html: str) -> str:
    body_parser = _BodyHTMLParser()
    body_parser.feed(raw_html)
    body_parser.close()
    if body_parser.parts:
        return "".join(body_parser.parts)
    return raw_html


def _extract_primary_content_html(raw_html: str) -> str:
    body_html = _extract_body_html(raw_html)
    try:
        soup = BeautifulSoup(body_html, "html.parser")
    except Exception:  # pragma: no cover - defensive fallback
        return body_html

    for selector in _PRIMARY_CONTENT_SELECTORS:
        nodes = soup.select(selector)
        best_node = _best_primary_content_node(nodes)
        if best_node is not None:
            return str(best_node)
    return body_html


def _load_existing_raw_content(
    session: Session,
    *,
    source_id: str,
    canonical_url: str,
    content_hash: str,
) -> RuntimeRawContentModel | None:
    return session.scalar(
        select(RuntimeRawContentModel)
        .where(RuntimeRawContentModel.source_id == source_id)
        .where(RuntimeRawContentModel.canonical_url == canonical_url)
        .where(RuntimeRawContentModel.content_hash == content_hash)
        .limit(1)
    )


def _build_duplicate_result(
    session: Session,
    raw_content: RuntimeRawContentModel,
    *,
    canonical_url: str,
    title: str,
    source_id: str,
    clean_text: str,
    source_semantic_class: str,
    published_at: datetime | None,
) -> IngestResult:
    existing_article = session.scalar(
        select(RuntimeArticleModel)
        .where(RuntimeArticleModel.raw_content_id == raw_content.id)
        .limit(1)
    )
    if existing_article is None:
        return IngestResult(
            created=False,
            raw_content_id=raw_content.id,
            article_id="",
            title=raw_content.title,
            canonical_url=canonical_url,
            content_hash=raw_content.content_hash,
            rejected=False,
            rejection_reason="",
        )
    return IngestResult(
        created=False,
        raw_content_id=raw_content.id,
        article_id=existing_article.id,
        title=existing_article.title,
        canonical_url=canonical_url,
        content_hash=raw_content.content_hash,
    )


def _backfill_existing_raw_content_metadata(
    raw_content: RuntimeRawContentModel,
    item: CrawlItemPayload,
) -> bool:
    if raw_content.published_at is None and item.published_at is not None:
        raw_content.published_at = item.published_at
        return True
    return False


def _compute_content_hash(canonical_url: str, raw_html: str) -> str:
    dedup_text = _normalize_text_for_hash(_extract_dedup_text(raw_html))
    normalized_body = dedup_text
    if not normalized_body:
        normalized_body = canonical_url.strip()
    return compute_content_hash(url=canonical_url, body=normalized_body)


def _extract_dedup_text(raw_html: str) -> str:
    html_to_parse = _strip_wrapper_noise(raw_html)
    parser = _PlainTextHTMLParser()
    parser.feed(html_to_parse)
    parser.close()

    lines: list[str] = []
    for line in "".join(parser.parts).splitlines():
        cleaned = " ".join(line.split())
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _strip_wrapper_noise(raw_html: str) -> str:
    try:
        soup = BeautifulSoup(raw_html, "html.parser")
    except Exception:  # pragma: no cover - defensive fallback
        return raw_html
    for tag in ("header", "nav", "aside", "footer", "script", "style", "noscript", "form"):
        for node in soup.find_all(tag):
            node.decompose()
    return str(soup)


def _normalize_text_for_hash(value: str) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _terms_from_metadata(metadata: dict[str, Any], key: str) -> list[str]:
    value = metadata.get(key)
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _merge_source_rules(source: RuntimeSourceModel, metadata: dict[str, Any]) -> dict[str, Any]:
    merged = dict(metadata)
    crawl_config = _load_source_crawl_config(source)
    for key in ("required_terms", "blocked_terms", "source_semantic_class", "country_terms"):
        if key in merged and merged.get(key):
            continue
        value = crawl_config.get(key)
        if isinstance(value, list):
            merged[key] = [str(item).strip() for item in value if str(item).strip()]
            continue
        if isinstance(value, str) and value.strip():
            merged[key] = value.strip()
    return merged


def _load_source_crawl_config(source: RuntimeSourceModel) -> dict[str, Any]:
    raw = source.crawl_config_json
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        return parsed
    return {}


def _source_semantic_class(source: RuntimeSourceModel, metadata: dict[str, Any]) -> str:
    metadata_value = str(metadata.get("source_semantic_class") or "").strip().lower()
    if metadata_value:
        return metadata_value
    crawl_config = source.crawl_config_json
    try:
        parsed = json.loads(crawl_config) if crawl_config else {}
    except json.JSONDecodeError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    configured = str(parsed.get("source_semantic_class") or "").strip().lower()
    if configured:
        return configured
    return resolve_source_semantic_class(parsed, {"name": source.name})


def _materialization_rejection_reason(
    *,
    source_semantic_class: str,
    relevance_label: str,
    published_at_present: bool,
) -> str:
    semantic_class = str(source_semantic_class or "").strip().lower()
    if semantic_class != "event_news":
        return f"source_semantic_class={semantic_class}"
    if not published_at_present:
        return "missing_published_at"
    return str(relevance_label or "").strip() or "relevance_rejected"


_PRIMARY_CONTENT_SELECTORS = (
    "article",
    "main",
    ".page-content",
    ".rich-text",
    ".post-content",
    ".entry-content",
    ".article-content",
    ".news-content",
    ".announcement-content",
)


_PRIMARY_CONTENT_BLOCKLIST = (
    "staff mail",
    "menu",
    "home",
    "about us",
    "events calendar",
    "photo gallery",
    "video gallery",
    "contact us",
    "feedback",
    "archive",
)


def _best_primary_content_node(nodes: list[object]) -> object | None:
    best_node = None
    best_score = 0
    for node in nodes:
        if not hasattr(node, "get_text"):
            continue
        text = str(node.get_text(" ", strip=True) or "").strip()
        if not text:
            continue
        score = _primary_content_score(text)
        if score > best_score:
            best_node = node
            best_score = score
    return best_node


def _primary_content_score(text: str) -> int:
    normalized = re.sub(r"\s+", " ", text).strip().casefold()
    if len(normalized) < 80:
        return 0
    score = len(normalized)
    for blocked in _PRIMARY_CONTENT_BLOCKLIST:
        if blocked in normalized:
            score -= 80
    if any(marker in normalized for marker in ("would like to inform", "press release", "announcement", "licence", "license")):
        score += 120
    return score


class _PlainTextHTMLParser(HTMLParser):
    _BLOCK_TAGS = {
        "article",
        "aside",
        "blockquote",
        "br",
        "div",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }
    _SKIP_TAGS = {"noscript", "script", "style"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth == 0 and tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth == 0 and tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self.parts.append(unescape(data))


class _BodyHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self._body_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body":
            self._body_depth += 1
        if self._body_depth > 0:
            self.parts.append(self.get_starttag_text() or f"<{tag}>")

    def handle_endtag(self, tag: str) -> None:
        if self._body_depth > 0:
            self.parts.append(f"</{tag}>")
        if tag == "body" and self._body_depth > 0:
            self._body_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._body_depth > 0:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._body_depth > 0:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._body_depth > 0:
            self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        if self._body_depth > 0:
            self.parts.append(f"<!--{data}-->")
