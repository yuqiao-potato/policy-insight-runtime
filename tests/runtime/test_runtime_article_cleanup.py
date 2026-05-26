from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.domains.crawling.article_cleanup import (
    build_runtime_article_cleanup_report,
    execute_runtime_article_cleanup,
)
from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models import (
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)


def test_runtime_article_cleanup_dry_run_groups_polluted_rows(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="signal_only",
        title="Signal item",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
    )
    _create_runtime_article_fixture(
        session,
        source_semantic_class="reference_inventory",
        title="Reference page",
        published_at=datetime(2026, 5, 20, 9, 5, tzinfo=UTC),
        relevance_label="relevant",
    )
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Missing published time row",
        published_at=None,
        relevance_label="missing_published_at",
    )
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Clean event row",
        published_at=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
        relevance_label="relevant",
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["scanned"] == 4
    assert report["totals"]["signal_only"] == 1
    assert report["totals"]["reference_inventory"] == 1
    assert report["totals"]["missing_published_at"] == 1
    assert report["totals"]["hard_relevance_reject"] == 0
    assert report["totals"]["delete_candidates"] == 3


def test_runtime_article_cleanup_execute_deletes_only_article_rows(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="signal_only",
        title="Signal item",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
    )
    _create_runtime_article_fixture(
        session,
        source_semantic_class="reference_inventory",
        title="Reference page",
        published_at=datetime(2026, 5, 20, 9, 5, tzinfo=UTC),
        relevance_label="relevant",
    )
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Missing published time row",
        published_at=None,
        relevance_label="missing_published_at",
    )

    deleted = execute_runtime_article_cleanup(session)
    session.commit()

    assert deleted == 3
    assert session.scalars(select(RuntimeArticleModel)).all() == []
    assert len(session.scalars(select(RuntimeRawContentModel)).all()) == 3


def test_runtime_article_cleanup_is_idempotent(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="signal_only",
        title="Signal item",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
    )

    first = execute_runtime_article_cleanup(session)
    session.commit()
    second = execute_runtime_article_cleanup(session)
    session.commit()

    assert first == 1
    assert second == 0


def test_runtime_article_cleanup_deletes_articles_flagged_by_non_daily_relevance(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Regulatory Innovation Award",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="non_daily_insight",
    )
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Central Gaming Bill Update",
        published_at=datetime(2026, 5, 20, 9, 5, tzinfo=UTC),
        relevance_label="relevant",
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_re_evaluates_historical_rows_with_current_rules(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Regulatory Innovation Award",
        clean_text="Regulatory Innovation Award",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gaming"],
            "blocked_terms": ["award"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_rejects_house_assembly_tax_bill_rows_without_gaming_terms(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="LAGOS STATE HARMONISED TAXES AND LEVIES BILL SCALE SECOND READING",
        clean_text=(
            "Lagos State House of Assembly committed the harmonised taxes and levies bill "
            "to the finance committee for public hearing and further legislative scrutiny."
        ),
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gaming", "gambling", "betting", "lottery", "license", "licence"],
            "blocked_terms": ["endorse", "appointment", "land", "strike", "demolition"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_rejects_borderline_industry_event_rows(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="NLGRB PARTICIPATES IN ICE BARCELONA 2026",
        clean_text=(
            "The National Lotteries and Gaming Regulatory Board participated in ICE Barcelona 2026, "
            "an international exhibition for the gaming sector."
        ),
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gaming", "regulation", "regulatory"],
            "blocked_terms": ["ice barcelona", "award", "open day"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_rejects_rows_without_matching_country_terms(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Canada market update for gaming operators",
        clean_text="Canadian gaming operators are reviewing a market expansion plan.",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gaming", "betting"],
            "country_terms": ["nigeria", "kenya"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_rejects_tanzania_country_page_noise_with_blocked_terms(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Gaming Board of Tanzania Announces Interview Schedule for Shortlisted Candidates",
        clean_text=(
            "Gaming Board of Tanzania announced an interview schedule for shortlisted candidates "
            "in an internal recruitment process."
        ),
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gaming", "gambling", "betting", "lottery", "license", "licence"],
            "country_terms": ["tanzania", "gaming board of tanzania", "gbt"],
            "blocked_terms": ["interview schedule", "shortlisted candidates"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_rejects_uganda_country_page_public_education_noise(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Uganda's NLGRB Educating Over 10,000 Students Against Underage Gambling!",
        clean_text=(
            "The National Lotteries and Gaming Regulatory Board continued a school outreach program "
            "to educate students against underage gambling."
        ),
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gaming", "gambling", "betting", "lottery", "license", "licence"],
            "country_terms": ["uganda", "kampala", "nlgrb", "lgrb"],
            "blocked_terms": ["educating over", "students against underage gambling"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def test_runtime_article_cleanup_rejects_kenya_country_page_finance_noise(tmp_path: Path) -> None:
    session = _build_cleanup_session(tmp_path)
    _create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="The Capital Markets Authority warns Kenyans against investing in unlicensed MMFs, forex, and crypto",
        clean_text=(
            "The authority warned the public against unlicensed investment products and unregulated schemes."
        ),
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
        source_crawl_config={
            "source_semantic_class": "event_news",
            "required_terms": ["gambling", "gaming", "betting", "lottery", "license", "licence"],
            "country_terms": ["kenya", "nairobi", "bclb", "kra"],
            "blocked_terms": ["capital markets authority", "crypto", "cryptocurrency", "forex", "mmfs"],
        },
    )

    report = build_runtime_article_cleanup_report(session)

    assert report["totals"]["hard_relevance_reject"] == 1
    assert report["totals"]["delete_candidates"] == 1


def _build_cleanup_session(tmp_path: Path) -> Session:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'cleanup.db'}", future=True)
    with engine.begin() as connection:
        connection.exec_driver_sql(f"ATTACH DATABASE '{tmp_path / 'policy_runtime.db'}' AS policy_runtime")
    Base.metadata.create_all(
        engine,
        tables=[
            RuntimeSourceModel.__table__,
            RuntimeCrawlRunModel.__table__,
            RuntimeRawContentModel.__table__,
            RuntimeArticleModel.__table__,
        ],
    )
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)
    return session_factory()


def _create_runtime_article_fixture(
    session: Session,
    *,
    source_semantic_class: str,
    title: str,
    clean_text: str | None = None,
    published_at: datetime | None,
    relevance_label: str,
    source_crawl_config: dict[str, object] | None = None,
) -> None:
    source_config = dict(source_crawl_config or {})
    source_config.setdefault("source_semantic_class", source_semantic_class)
    source = RuntimeSourceModel(
        name=f"Source {title}",
        base_url=f"https://example.com/{title.replace(' ', '-').lower()}",
        country="US",
        source_tier="official",
        crawl_method="rss",
        crawl_config_json=json.dumps(source_config, ensure_ascii=True, sort_keys=True),
    )
    session.add(source)
    session.commit()

    crawl_run = RuntimeCrawlRunModel(
        source_id=source.id,
        run_token=f"run-{title}",
        trigger="manual",
        status="completed",
    )
    session.add(crawl_run)
    session.commit()

    raw = RuntimeRawContentModel(
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        url=f"https://example.com/articles/{title.replace(' ', '-').lower()}",
        canonical_url=f"https://example.com/articles/{title.replace(' ', '-').lower()}",
        content_hash=f"hash-{title}",
        raw_html=f"<html><body><p>{title}</p></body></html>",
        title=title,
        published_at=published_at,
        collected_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
        crawl_metadata_json=f'{{"source_semantic_class":"{source_semantic_class}"}}',
    )
    session.add(raw)
    session.commit()

    article = RuntimeArticleModel(
        raw_content_id=raw.id,
        source_id=source.id,
        title=title,
        clean_text=clean_text or title,
        published_at=published_at,
        is_relevant=relevance_label == "relevant",
        relevance_label=relevance_label,
        normalization_metadata_json="{}",
    )
    session.add(article)
    session.commit()
