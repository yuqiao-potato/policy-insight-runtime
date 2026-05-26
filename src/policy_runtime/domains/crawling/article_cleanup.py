from __future__ import annotations

import json

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_runtime.domains.crawling.relevance import evaluate_crawl_relevance
from policy_runtime.infrastructure.db.models import (
    RuntimeArticleModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)

_HARD_REJECT_RELEVANCE_LABELS = {
    "homepage",
    "list_page",
    "static_reference_page",
    "blocked_terms",
    "missing_country_terms",
    "missing_required_terms",
    "missing_published_at",
    "non_daily_insight",
}


def classify_runtime_article_for_cleanup(row: dict) -> str | None:
    semantic_class = str(row.get("source_semantic_class") or "").strip().lower()
    if semantic_class == "signal_only":
        return "signal_only"
    if semantic_class == "reference_inventory":
        return "reference_inventory"
    if row.get("published_at") is None:
        return "missing_published_at"
    recomputed = _recompute_relevance_label(row)
    if recomputed in _HARD_REJECT_RELEVANCE_LABELS:
        return "hard_relevance_reject"
    return None


def build_runtime_article_cleanup_report(session: Session) -> dict[str, object]:
    rows = _candidate_rows(session)
    buckets = {
        "signal_only": [],
        "reference_inventory": [],
        "missing_published_at": [],
        "hard_relevance_reject": [],
    }
    for row in rows:
        reason = classify_runtime_article_for_cleanup(row)
        if reason is not None:
            buckets[reason].append(row)
    delete_candidates = [row for items in buckets.values() for row in items]
    return {
        "totals": {
            "scanned": len(rows),
            "signal_only": len(buckets["signal_only"]),
            "reference_inventory": len(buckets["reference_inventory"]),
            "missing_published_at": len(buckets["missing_published_at"]),
            "hard_relevance_reject": len(buckets["hard_relevance_reject"]),
            "delete_candidates": len(delete_candidates),
        },
        "items": {
            key: [_serialize_row(row) for row in value]
            for key, value in buckets.items()
        },
    }


def execute_runtime_article_cleanup(session: Session) -> int:
    rows = _candidate_rows(session)
    article_ids = [
        str(row["article_id"])
        for row in rows
        if classify_runtime_article_for_cleanup(row) is not None
    ]
    if not article_ids:
        return 0
    session.execute(
        sa.delete(RuntimeArticleModel).where(RuntimeArticleModel.id.in_(article_ids))
    )
    return len(article_ids)


def _candidate_rows(session: Session) -> list[dict]:
    query = (
        sa.select(
            RuntimeArticleModel.id.label("article_id"),
            RuntimeArticleModel.title.label("title"),
            RuntimeArticleModel.clean_text.label("clean_text"),
            RuntimeArticleModel.published_at.label("published_at"),
            RuntimeArticleModel.relevance_label.label("relevance_label"),
            RuntimeRawContentModel.canonical_url.label("canonical_url"),
            RuntimeSourceModel.crawl_config_json.label("crawl_config_json"),
            RuntimeSourceModel.name.label("source_name"),
        )
        .select_from(RuntimeArticleModel)
        .join(RuntimeRawContentModel, RuntimeRawContentModel.id == RuntimeArticleModel.raw_content_id)
        .join(RuntimeSourceModel, RuntimeSourceModel.id == RuntimeArticleModel.source_id)
        .order_by(RuntimeArticleModel.created_at.desc(), RuntimeArticleModel.id.desc())
    )
    rows: list[dict] = []
    for row in session.execute(query).mappings().all():
        item = dict(row)
        item["source_semantic_class"] = _source_semantic_class_from_json(
            str(item.get("crawl_config_json") or "")
        )
        rows.append(item)
    return rows


def _serialize_row(row: dict) -> dict[str, object]:
    serialized = dict(row)
    serialized.pop("crawl_config_json", None)
    published_at = serialized.get("published_at")
    if hasattr(published_at, "isoformat"):
        serialized["published_at"] = published_at.isoformat()
    return serialized


def _source_semantic_class_from_json(raw_value: str) -> str:
    try:
        payload = json.loads(raw_value or "{}")
    except json.JSONDecodeError:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("source_semantic_class") or "").strip().lower()


def _recompute_relevance_label(row: dict) -> str:
    crawl_config = _load_crawl_config(str(row.get("crawl_config_json") or ""))
    decision = evaluate_crawl_relevance(
        url=str(row.get("canonical_url") or ""),
        title=str(row.get("title") or ""),
        clean_text=str(row.get("clean_text") or ""),
        required_terms=_list_of_strings(crawl_config.get("required_terms")),
        country_terms=_list_of_strings(crawl_config.get("country_terms")),
        blocked_terms=_list_of_strings(crawl_config.get("blocked_terms")),
        published_at_present=row.get("published_at") is not None,
    )
    return str(decision.relevance_label or "").strip()


def _load_crawl_config(raw_value: str) -> dict[str, object]:
    try:
        payload = json.loads(raw_value or "{}")
    except json.JSONDecodeError:
        return {}
    if isinstance(payload, dict):
        return payload
    return {}


def _list_of_strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]
