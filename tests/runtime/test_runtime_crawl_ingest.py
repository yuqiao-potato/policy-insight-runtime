from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.domains.crawling.country_attribution import (
    backfill_runtime_article_country_hints,
)
from policy_runtime.domains.crawling.ingest import CrawlItemPayload, ingest_crawl_item
from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models import (
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)


def test_ingest_crawl_item_creates_raw_content_and_article_rows(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/policy-update?ref=home",
            canonical_url="https://example.com/articles/policy-update",
            title="Policy Update",
            raw_html="<html><body><h1>Policy Update</h1><p>Important changes landed.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result.created is True
    assert result.raw_content_id
    assert result.article_id
    assert result.title == "Policy Update"
    assert len(raw_rows) == 1
    assert len(article_rows) == 1
    assert raw_rows[0].source_id == source.id
    assert raw_rows[0].crawl_run_id == crawl_run.id
    assert raw_rows[0].url == "https://example.com/articles/policy-update?ref=home"
    assert raw_rows[0].canonical_url == "https://example.com/articles/policy-update"
    assert raw_rows[0].content_hash
    assert raw_rows[0].raw_html.startswith("<html>")
    assert article_rows[0].raw_content_id == raw_rows[0].id
    assert article_rows[0].source_id == source.id
    assert article_rows[0].title == "Policy Update"
    assert article_rows[0].clean_text == "Policy Update\nImportant changes landed."
    assert raw_rows[0].crawl_metadata_json == "{}"
    assert raw_rows[0].published_at == datetime(2026, 5, 18, 10, 30)
    assert article_rows[0].published_at == datetime(2026, 5, 18, 10, 30)
    assert article_rows[0].is_relevant is True
    assert article_rows[0].relevance_label == "relevant"
    assert article_rows[0].normalization_metadata_json != "{}"
    assert json.loads(article_rows[0].country_hints_json) == []


def test_ingest_crawl_item_returns_duplicate_result_for_same_source_canonical_url_and_html(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)
    first_item = CrawlItemPayload(
        url="https://example.com/articles/policy-update?ref=one",
        canonical_url="https://example.com/articles/policy-update",
        title="Policy Update",
        raw_html="<html><body><p>First body.</p></body></html>",
        published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
    )

    first_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=first_item,
    )
    second_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/policy-update?ref=two",
            canonical_url="https://example.com/articles/policy-update",
            title="Policy Update Again",
            raw_html="<html><body><p>First body.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert first_result.created is True
    assert second_result.created is False
    assert second_result.raw_content_id == first_result.raw_content_id
    assert second_result.article_id == first_result.article_id
    assert len(raw_rows) == 1
    assert len(article_rows) == 1


def test_ingest_crawl_item_backfills_missing_published_at_on_duplicate_raw_content(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    first_item = CrawlItemPayload(
        url="https://example.com/articles/policy-update",
        canonical_url="https://example.com/articles/policy-update",
        title="Policy Update",
        raw_html="<html><body><p>First body.</p></body></html>",
        published_at=None,
    )
    second_item = CrawlItemPayload(
        url="https://example.com/articles/policy-update?ref=dup",
        canonical_url="https://example.com/articles/policy-update",
        title="Policy Update",
        raw_html="<html><body><p>First body.</p></body></html>",
        published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
    )

    first_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=first_item,
    )
    second_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=second_item,
    )

    raw_row = session.get(RuntimeRawContentModel, first_result.raw_content_id)

    assert first_result.created is True
    assert second_result.created is False
    assert raw_row is not None
    assert raw_row.published_at == datetime(2026, 5, 18, 10, 30)


def test_ingest_crawl_item_preserves_history_for_same_canonical_url_with_different_html(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    first_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/policy-update?ref=one",
            canonical_url="https://example.com/articles/policy-update",
            title="Policy Update",
            raw_html="<html><body><p>First body.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )
    second_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/policy-update?ref=two",
            canonical_url="https://example.com/articles/policy-update",
            title="Policy Update",
            raw_html="<html><body><p>Second body.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert first_result.created is True
    assert second_result.created is True
    assert second_result.raw_content_id != first_result.raw_content_id
    assert second_result.article_id != first_result.article_id
    assert len(raw_rows) == 2
    assert len(article_rows) == 2


def test_ingest_crawl_item_deduplicates_same_story_when_html_wrapper_changes(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    first_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
                url="https://example.com/articles/policy-update?ref=one",
                canonical_url="https://example.com/articles/policy-update",
                title="Policy Update",
                raw_html="""
                <html>
                  <body>
                    <article>
                      <h1>Policy Update</h1>
                      <p>Important changes landed.</p>
                    </article>
                  </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )
    second_result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
                url="https://example.com/articles/policy-update?ref=two",
                canonical_url="https://example.com/articles/policy-update",
                title="Policy Update",
                raw_html="""
                <html>
                  <body>
                    <article>
                      <h1>Policy Update</h1>
                      <p>Important changes landed.</p>
                    </article>
                  </body>
                </html>
                """,
                published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            ),
    )

    raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert first_result.created is True
    assert second_result.created is False
    assert second_result.raw_content_id == first_result.raw_content_id
    assert second_result.article_id == first_result.article_id
    assert len(raw_rows) == 1
    assert len(article_rows) == 1


def test_ingest_crawl_item_leaves_transaction_boundary_with_caller(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)
    session.begin()

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/rollback-check",
            raw_html="<html><body><p>Rollback me.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    assert session.get(RuntimeRawContentModel, result.raw_content_id) is not None
    assert session.get(RuntimeArticleModel, result.article_id) is not None

    session.rollback()
    session.expunge_all()

    raw_content_id = session.scalar(
        select(RuntimeRawContentModel.id).where(RuntimeRawContentModel.id == result.raw_content_id)
    )
    article_id = session.scalar(
        select(RuntimeArticleModel.id).where(RuntimeArticleModel.id == result.article_id)
    )

    assert raw_content_id is None
    assert article_id is None


def test_ingest_crawl_item_normalizes_html_to_readable_plain_text(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/normalize-me",
            raw_html="""
            <html>
              <body>
                <article>
                  <h1>Normalization Check</h1>
                  <p>Hello <strong>policy</strong> readers.</p>
                  <script>window.ignoreMe = true;</script>
                  <p>Second paragraph.</p>
                </article>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article = session.get(RuntimeArticleModel, result.article_id)

    assert result.created is True
    assert article is not None
    assert article.clean_text == "Normalization Check\nHello policy readers.\nSecond paragraph."


def test_ingest_crawl_item_excludes_head_text_when_body_exists(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/head-body",
            raw_html="""
            <html>
              <head>
                <title>Head Title Should Not Leak</title>
              </head>
              <body>
                <h1>Body Title</h1>
                <p>Body text only.</p>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article = session.get(RuntimeArticleModel, result.article_id)

    assert article is not None
    assert article.clean_text == "Body Title\nBody text only."


def test_ingest_crawl_item_prefers_main_content_container_over_navigation_noise(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/noisy-layout",
            raw_html="""
            <html>
              <body>
                <header>
                  <nav>
                    <ul>
                      <li>Staff Mail</li>
                      <li>MENU</li>
                      <li>Home</li>
                      <li>Events</li>
                    </ul>
                  </nav>
                </header>
                <div class="about-page main-container container-fluid p-3 p-lg-5 bg-white">
                  <div class="row mx-0">
                    <div class="col-xl-8 px-0 my-2 pr-lg-5 page-content">
                      <div class="col-12 px-0 mb-3 pb-2 border-bottom border-3">
                        <h3 class="main-heading">Suspension on Issuance of New Slot Machine/Route Operation Licenses</h3>
                      </div>
                      <div class="row mx-0">
                        <div class="col-12 px-0 border-bottom">
                          <div class="py-3">10 Apr, 2026</div>
                        </div>
                        <div class="col-12 border-top px-0">
                          <div class="rich-text py-3 mt-3">
                            <p>The Gaming Board of Tanzania (GBT) would like to inform the general public that it has temporarily halted issuance of new slot machine licences.</p>
                          </div>
                        </div>
                      </div>
                    </div>
                    <aside class="col-xl-4">
                      <h4>Events</h4>
                      <p>Trade Fair 2026</p>
                      <p>Archive</p>
                    </aside>
                  </div>
                </div>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article = session.get(RuntimeArticleModel, result.article_id)

    assert article is not None
    assert article.clean_text == (
        "Suspension on Issuance of New Slot Machine/Route Operation Licenses\n"
        "10 Apr, 2026\n"
        "The Gaming Board of Tanzania (GBT) would like to inform the general public that it has temporarily halted issuance of new slot machine licences."
    )


def test_ingest_crawl_item_falls_back_to_raw_url_when_canonical_url_is_blank(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="  https://example.com/articles/fallback-url  ",
            canonical_url="   ",
            raw_html="<html><body><p>Fallback URL.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    raw_content = session.get(RuntimeRawContentModel, result.raw_content_id)

    assert raw_content is not None
    assert raw_content.url == "https://example.com/articles/fallback-url"
    assert raw_content.canonical_url == "https://example.com/articles/fallback-url"


def test_ingest_crawl_item_persists_raw_but_skips_article_for_missing_published_at(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/latest-policy",
            raw_html="<html><body><p>Recent policy note.</p></body></html>",
        ),
    )

    raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result.created is True
    assert result.rejected is True
    assert result.rejection_reason == "missing_published_at"
    assert len(raw_rows) == 1
    assert raw_rows[0].published_at is None
    assert article_rows == []


def test_ingest_duplicate_raw_without_article_does_not_backfill_article(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        crawl_config_json=json.dumps(
            {
                "required_terms": ["gaming board"],
                "source_semantic_class": "event_news",
            }
        ),
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    first = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/market-update",
            raw_html="<html><body><p>General market update.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            crawl_metadata={},
        ),
    )

    duplicate = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/market-update",
            raw_html="<html><body><p>General market update.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            crawl_metadata={},
        ),
    )

    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert first.rejected is True
    assert duplicate.created is False
    assert duplicate.article_id == ""
    assert article_rows == []


def test_ingest_crawl_item_persists_raw_but_skips_article_for_signal_only_source(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = RuntimeSourceModel(
        name="Industry Media",
        base_url="https://example.com",
        country="US",
        source_tier="official",
        crawl_method="rss",
        crawl_config_json='{"source_semantic_class":"signal_only"}',
    )
    session.add(source)
    session.commit()
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/signal-item",
            raw_html="<html><body><p>Signal only.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result.created is True
    assert result.rejected is True
    assert result.rejection_reason == "source_semantic_class=signal_only"
    assert len(raw_rows) == 1
    assert raw_rows[0].canonical_url == "https://example.com/articles/signal-item"
    assert article_rows == []


def test_ingest_crawl_item_uses_source_rules_from_crawl_metadata(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/general-market-update",
            raw_html="<html><body><p>General market update without required language.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            crawl_metadata={
                "required_terms": ["illegal gaming", "gaming board"],
                "blocked_terms": ["sports"],
            },
        ),
    )

    raw_content = session.get(RuntimeRawContentModel, result.raw_content_id)
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result.created is True
    assert result.rejected is True
    assert result.rejection_reason == "missing_required_terms"
    assert raw_content is not None
    assert article_rows == []


def test_ingest_crawl_item_falls_back_to_source_rules_when_item_metadata_omits_rules(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        crawl_config_json=json.dumps(
            {
                "required_terms": ["gaming board", "illegal gaming"],
                "blocked_terms": ["award"],
                "source_semantic_class": "event_news",
            }
        ),
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/general-market-update",
            raw_html="<html><body><p>General market update without required language.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            crawl_metadata={"feed_url": "https://example.com/feed"},
        ),
    )

    raw_content = session.get(RuntimeRawContentModel, result.raw_content_id)
    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result.created is True
    assert result.rejected is True
    assert result.rejection_reason == "missing_required_terms"
    assert raw_content is not None
    assert json.loads(raw_content.crawl_metadata_json) == {
        "blocked_terms": ["award"],
        "feed_url": "https://example.com/feed",
        "required_terms": ["gaming board", "illegal gaming"],
        "source_semantic_class": "event_news",
    }
    assert article_rows == []


def test_ingest_crawl_item_rejects_trade_article_when_country_terms_do_not_match(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        country="",
        crawl_config_json=json.dumps(
            {
                "required_terms": ["gaming", "betting"],
                "country_terms": ["nigeria", "kenya"],
                "source_semantic_class": "event_news",
            }
        ),
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/canada-market-update",
            title="Canada market update for gaming operators",
            raw_html="""
            <html>
              <body>
                <article>
                  <p>Canadian gaming operators are reviewing a market expansion plan.</p>
                </article>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result.created is True
    assert result.rejected is True
    assert result.rejection_reason == "missing_country_terms"
    assert article_rows == []


def test_ingest_crawl_item_accepts_trade_article_when_country_terms_match(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        country="",
        crawl_config_json=json.dumps(
            {
                "required_terms": ["gaming", "betting"],
                "country_terms": ["nigeria", "kenya"],
                "source_semantic_class": "event_news",
            }
        ),
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/lagos-market-update",
            title="Nigeria market update for gaming operators",
            raw_html="""
            <html>
              <body>
                <article>
                  <p>Lagos gaming operators are reviewing a market expansion plan.</p>
                </article>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article = session.get(RuntimeArticleModel, result.article_id)

    assert result.created is True
    assert result.rejected is False
    assert article is not None
    assert json.loads(article.country_hints_json) == ["NG"]


def test_ingest_crawl_item_persists_country_hint_from_source_country(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session, country="TZ")
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/licensing-update",
            title="Licensing Update",
            raw_html="<html><body><p>Updated licensing window for slot machine operators.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article = session.get(RuntimeArticleModel, result.article_id)

    assert article is not None
    assert json.loads(article.country_hints_json) == ["TZ"]


def test_ingest_crawl_item_infers_country_hint_from_article_content_when_source_country_missing(
    tmp_path: Path,
) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session, country="")
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/lagos-tax-update",
            title="Lagos tax update for betting operators",
            raw_html="""
            <html>
              <body>
                <article>
                  <p>The Lagos State government in Nigeria is reviewing betting taxes.</p>
                </article>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )

    article = session.get(RuntimeArticleModel, result.article_id)

    assert article is not None
    assert json.loads(article.country_hints_json) == ["NG"]


def test_backfill_runtime_article_country_hints_updates_existing_articles(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session, country="")
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/gbt-notice",
            title="GBT notice to slot machine operators",
            raw_html="""
            <html>
              <body>
                <article>
                  <p>The Gaming Board of Tanzania (GBT) issued a notice to licensed operators.</p>
                </article>
              </body>
            </html>
            """,
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
        ),
    )
    article = session.get(RuntimeArticleModel, result.article_id)
    assert article is not None
    article.country_hints_json = "[]"
    session.flush()

    report = backfill_runtime_article_country_hints(session)

    session.flush()
    refreshed_article = session.get(RuntimeArticleModel, result.article_id)

    assert report["scanned"] == 1
    assert report["updated"] == 1
    assert refreshed_article is not None
    assert json.loads(refreshed_article.country_hints_json) == ["TZ"]


def test_ingest_crawl_item_raises_for_blank_effective_url(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(session)
    crawl_run = _create_crawl_run(session, source_id=source.id)

    with pytest.raises(ValueError, match="canonical_url"):
        ingest_crawl_item(
            session=session,
            source_id=source.id,
            crawl_run_id=crawl_run.id,
            item=CrawlItemPayload(
                url="   ",
                canonical_url=" ",
                raw_html="<html><body><p>No URL.</p></body></html>",
            ),
        )


def _build_crawl_session(tmp_path: Path) -> Session:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'crawl_ingest.db'}", future=True)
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


def _create_source(
    session: Session,
    *,
    crawl_config_json: str = "{}",
    country: str = "US",
) -> RuntimeSourceModel:
    source = RuntimeSourceModel(
        name="Example Source",
        base_url="https://example.com",
        country=country,
        source_tier="official",
        crawl_method="web",
        crawl_config_json=crawl_config_json,
    )
    session.add(source)
    session.commit()
    return source


def _create_crawl_run(session: Session, *, source_id: str) -> RuntimeCrawlRunModel:
    crawl_run = RuntimeCrawlRunModel(
        source_id=source_id,
        run_token="run-token-1",
        trigger="manual",
        status="running",
    )
    session.add(crawl_run)
    session.commit()
    return crawl_run
