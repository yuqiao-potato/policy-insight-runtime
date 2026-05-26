from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from policy_runtime.app.api.router import create_app
from policy_runtime.app.workers import runtime_celery
from policy_runtime.app.workers import tasks
from policy_runtime.domains.crawling import service as crawl_service
from policy_runtime.domains.crawling.source_repository import (
    bootstrap_runtime_crawling,
    bootstrap_runtime_source_seed,
)
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.crawlers import CrawlBatch, CrawlItem
from policy_runtime.infrastructure.db.base import Base
from policy_runtime.infrastructure.db.models import (
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeDispatchLeaseModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)
from policy_runtime.app import cli


def test_bootstrap_runtime_source_seed_is_idempotent(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path)
    seed_records = [
        {
            "name": "Source A",
            "base_url": "https://example.com/a",
            "crawl_method": "web",
            "crawl_interval_hours": 3,
            "country": "US",
            "source_tier": "t1",
            "crawl_config": {"entrypoint_url": "https://example.com/a"},
        },
        {
            "name": "Source B",
            "base_url": "https://example.com/b",
            "crawl_method": "rss",
            "crawl_interval_hours": 3,
            "country": "NG",
            "source_tier": "t1",
            "crawl_config": {"feed_url": "https://example.com/b/feed"},
        },
    ]

    with session_factory() as session:
        first = bootstrap_runtime_source_seed(session, seed_records=seed_records)
        second = bootstrap_runtime_source_seed(session, seed_records=seed_records)
        stored = session.scalars(select(RuntimeSourceModel)).all()

    assert first == {"created_count": 2, "updated_count": 0, "seeded_count": 2}
    assert second == {"created_count": 0, "updated_count": 2, "seeded_count": 2}
    assert len(stored) == 2
    assert {row.base_url for row in stored} == {"https://example.com/a", "https://example.com/b"}
    assert [json.loads(row.crawl_config_json)["source_semantic_class"] for row in stored] == [
        "event_news",
        "event_news",
    ]


def test_bootstrap_runtime_source_seed_preserves_or_infers_source_semantic_class(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path)
    seed_records = [
        {
            "name": "Source A",
            "base_url": "https://example.com/a",
            "crawl_method": "rss",
            "crawl_interval_hours": 3,
            "country": "NG",
            "source_tier": "t1",
            "crawl_config": {
                "feed_url": "https://example.com/a/feed",
                "source_kind": "government_body",
                "institution_role": "regulator",
            },
        },
        {
            "name": "Source B",
            "base_url": "https://example.com/b",
            "crawl_method": "rss",
            "crawl_interval_hours": 3,
            "country": "NG",
            "source_tier": "t3",
            "crawl_config": {
                "feed_url": "https://example.com/b/feed",
                "source_kind": "industry_media",
                "institution_role": "trade_publication",
                "source_semantic_class": "reference_inventory",
            },
        },
    ]

    with session_factory() as session:
        bootstrap_runtime_source_seed(session, seed_records=seed_records)
        stored = session.scalars(select(RuntimeSourceModel)).all()

    assert [json.loads(row.crawl_config_json)["source_semantic_class"] for row in stored] == [
        "event_news",
        "reference_inventory",
    ]


def test_bootstrap_runtime_source_seed_defaults_event_news_for_industry_sources(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path)
    seed_records = [
        {
            "name": "Gambling Insider",
            "base_url": "https://www.gamblinginsider.com/",
            "crawl_method": "rss",
            "country": None,
            "source_tier": "t3",
            "crawl_config": {
                "feed_url": "https://www.gamblinginsider.com/feed",
                "source_kind": "industry_media",
                "institution_role": "trade_publication",
            },
        }
    ]

    with session_factory() as session:
        bootstrap_runtime_source_seed(session, seed_records=seed_records)
        stored = session.scalar(select(RuntimeSourceModel))

    assert stored is not None
    assert json.loads(stored.crawl_config_json)["source_semantic_class"] == "event_news"


def test_bootstrap_runtime_source_seed_rewrites_existing_industry_source_to_event_news(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path)

    with session_factory() as session:
        session.add(
            RuntimeSourceModel(
                name="SBC News",
                base_url="https://sbcnews.co.uk/",
                country="",
                source_tier="t3",
                crawl_method="rss",
                crawl_interval_hours=6,
                crawl_config_json=json.dumps(
                    {
                        "feed_url": "https://sbcnews.co.uk/feed/",
                        "source_kind": "industry_media",
                        "institution_role": "trade_publication",
                        "source_semantic_class": "signal_only",
                    }
                ),
            )
        )
        session.commit()

        result = bootstrap_runtime_source_seed(
            session,
            seed_records=[
                {
                    "name": "SBC News",
                    "base_url": "https://sbcnews.co.uk/",
                    "crawl_method": "rss",
                    "country": None,
                    "source_tier": "t3",
                    "crawl_interval_hours": 3,
                    "crawl_config": {
                        "feed_url": "https://sbcnews.co.uk/feed/",
                        "source_kind": "industry_media",
                        "institution_role": "trade_publication",
                    },
                }
            ],
        )
        stored = session.scalar(select(RuntimeSourceModel))

    assert result == {"created_count": 0, "updated_count": 1, "seeded_count": 1}
    assert stored is not None
    assert stored.crawl_interval_hours == 3
    assert json.loads(stored.crawl_config_json)["source_semantic_class"] == "event_news"


def test_bootstrap_runtime_default_google_news_sources_have_explicit_timeouts() -> None:
    default_sources = json.loads(
        (Path(__file__).resolve().parents[2] / "src/policy_runtime/app/bootstrap/default_sources.json").read_text()
    )
    google_sources = [
        row
        for row in default_sources
        if "news.google.com/rss/search" in str((row.get("crawl_config") or {}).get("feed_url") or "")
    ]

    assert google_sources
    assert all(
        isinstance((row.get("crawl_config") or {}).get("http_timeout_seconds"), (int, float))
        and float((row.get("crawl_config") or {}).get("http_timeout_seconds")) >= 45.0
        for row in google_sources
    )


def test_bootstrap_runtime_default_sources_all_use_three_hour_interval() -> None:
    default_sources = json.loads(
        (Path(__file__).resolve().parents[2] / "src/policy_runtime/app/bootstrap/default_sources.json").read_text()
    )

    assert default_sources
    assert all(int(row.get("crawl_interval_hours") or 0) == 3 for row in default_sources)


def test_bootstrap_runtime_problem_sources_have_hardened_rules() -> None:
    default_sources = json.loads(
        (Path(__file__).resolve().parents[2] / "src/policy_runtime/app/bootstrap/default_sources.json").read_text()
    )
    by_name = {row["name"]: row for row in default_sources}

    nlgrb = by_name["National Lotteries and Gaming Regulatory Board"]["crawl_config"]
    lagos_house = by_name["Lagos State House of Assembly"]["crawl_config"]
    lslga = by_name["Lagos State Lotteries and Gaming Authority"]["crawl_config"]
    scuml = by_name["Special Control Unit against Money Laundering"]["crawl_config"]

    assert "required_terms" in nlgrb and nlgrb["required_terms"]
    assert "blocked_terms" in nlgrb and "open day" in nlgrb["blocked_terms"]
    assert "ice barcelona" in nlgrb["blocked_terms"]
    assert "assembly" not in lagos_house["required_terms"]
    assert "bill" not in lagos_house["required_terms"]
    assert "tax" not in lagos_house["required_terms"]
    assert "law" not in lagos_house["required_terms"]
    assert "regulation" not in lagos_house["required_terms"]
    assert "endorse" in lagos_house["blocked_terms"]
    assert "award" in lslga["blocked_terms"]
    assert "workshop" in scuml["blocked_terms"]


def test_bootstrap_runtime_default_sources_include_requested_africa_page_sources() -> None:
    default_sources = json.loads(
        (Path(__file__).resolve().parents[2] / "src/policy_runtime/app/bootstrap/default_sources.json").read_text()
    )
    by_name = {row["name"]: row for row in default_sources}
    expected_sources = {
        "iGaming Afrika Nigeria Gambling News": {
            "country": "NG",
            "crawl_method": "web",
            "entrypoint_url": "https://igamingafrika.com/nigeria-gambling-news/",
            "country_term": "nigeria",
            "required_exclusion": "nigeria",
        },
        "iGaming Afrika Ghana Gambling News": {
            "country": "GH",
            "crawl_method": "web",
            "entrypoint_url": "https://igamingafrika.com/ghana-gambling-news/",
            "country_term": "ghana",
            "required_exclusion": "ghana",
            "blocked_terms": ["playing local", "cultural adaptation"],
        },
        "iGaming Afrika Kenya Gambling News": {
            "country": "KE",
            "crawl_method": "web",
            "entrypoint_url": "https://igamingafrika.com/kenya-gambling-news/",
            "country_term": "kenya",
            "required_exclusion": "kenya",
            "blocked_terms": ["capital markets authority", "crypto", "cryptocurrency", "forex", "mmfs"],
        },
        "iGaming Afrika Tanzania Gambling News": {
            "country": "TZ",
            "crawl_method": "web",
            "entrypoint_url": "https://igamingafrika.com/tanzania-gambling-news/",
            "country_term": "tanzania",
            "required_exclusion": "tanzania",
            "blocked_terms": ["interview schedule", "kit donation", "transforming lives"],
        },
        "iGaming Afrika Uganda Gambling News": {
            "country": "UG",
            "crawl_method": "web",
            "entrypoint_url": "https://igamingafrika.com/uganda-gambling-news/",
            "country_term": "uganda",
            "required_exclusion": "uganda",
            "blocked_terms": ["educating over", "students against underage gambling"],
        },
        "iGaming Business Nigeria Search": {
            "country": "NG",
            "crawl_method": "rss",
            "feed_url": "https://igamingbusiness.com/search/nigeria/feed/rss2/",
            "country_term": "nigeria",
            "is_active": False,
        },
    }

    for name, expected in expected_sources.items():
        source = by_name[name]
        crawl_config = source["crawl_config"]
        assert source["country"] == expected["country"]
        assert source["crawl_method"] == expected["crawl_method"]
        assert expected["country_term"] in crawl_config.get("country_terms", [])
        assert "gambling" in crawl_config.get("required_terms", [])
        if expected["crawl_method"] == "web":
            assert crawl_config["entrypoint_url"] == expected["entrypoint_url"]
            assert crawl_config["list_page_urls"] == [expected["entrypoint_url"]]
            assert crawl_config["article_link_selector"] == "ul.posts-items li.post-item h2.post-title a[href]"
            assert expected["required_exclusion"] not in crawl_config.get("required_terms", [])
            for blocked_term in expected.get("blocked_terms", []):
                assert blocked_term in crawl_config.get("blocked_terms", [])
        else:
            assert crawl_config["feed_url"] == expected["feed_url"]
            assert crawl_config["max_items"] == 8
            assert crawl_config["fetch_article_html"] is False
            assert source["is_active"] is expected["is_active"]


def test_bootstrap_runtime_source_seed_rejects_invalid_source_config(tmp_path: Path) -> None:
    session_factory = _build_session_factory(tmp_path)
    seed_records = [
        {
            "name": "Source A",
            "base_url": "https://example.com/a",
            "crawl_method": "web",
            "crawl_config": {"list_page_urls": ["https://example.com/news"]},
        }
    ]

    with session_factory() as session:
        with pytest.raises(ValueError, match="article_link_selector"):
            bootstrap_runtime_source_seed(session, seed_records=seed_records)


def test_bootstrap_runtime_crawling_bubbles_invalid_source_config(tmp_path: Path, monkeypatch) -> None:
    session_factory = _build_session_factory(tmp_path)
    seed_records = [
        {
            "name": "Source A",
            "base_url": "https://example.com/a",
            "crawl_method": "web",
            "crawl_config": {"list_page_urls": ["https://example.com/news"]},
        }
    ]
    settings = RuntimeSettings(runtime_crawl_seed_on_bootstrap=True)

    monkeypatch.setattr(
        "policy_runtime.domains.crawling.source_repository.SessionLocal",
        session_factory,
        raising=False,
    )

    with pytest.raises(ValueError, match="article_link_selector"):
        bootstrap_runtime_crawling(
            settings=settings,
            session_factory=session_factory,
            seed_records=seed_records,
        )


def test_create_app_bootstraps_runtime_sources_on_startup(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        "policy_runtime.app.api.router.bootstrap_runtime_crawling",
        lambda: calls.append("bootstrap") or {"created_count": 0, "updated_count": 0, "seeded_count": 0},
        raising=False,
    )

    app = create_app()
    with TestClient(app):
        pass

    assert calls == ["bootstrap"]


def test_create_runtime_celery_app_bootstraps_runtime_sources(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        runtime_celery,
        "bootstrap_runtime_crawling",
        lambda **kwargs: calls.append("bootstrap") or {"created_count": 0, "updated_count": 0, "seeded_count": 0},
        raising=False,
    )

    runtime_celery.create_runtime_celery_app()

    assert calls == ["bootstrap"]


def test_cli_crawl_bootstrap_invokes_runtime_bootstrap(monkeypatch, capsys) -> None:
    calls: list[str] = []

    monkeypatch.setattr(
        cli,
        "run_runtime_crawl_bootstrap",
        lambda: calls.append("bootstrap") or {"created_count": 1, "updated_count": 0, "seeded_count": 1},
        raising=False,
    )

    exit_code = cli.main(["crawl-bootstrap"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == ["bootstrap"]
    assert "created_count" in captured.out


def test_crawl_dispatch_to_source_runs_end_to_end(tmp_path: Path, monkeypatch) -> None:
    session_factory = _build_session_factory(tmp_path)
    with session_factory() as session:
        source = RuntimeSourceModel(
            name="Source A",
            base_url="https://example.com/a",
            country="US",
            source_tier="t1",
            crawl_method="web",
            crawl_interval_hours=0,
            crawl_config_json='{"entrypoint_url":"https://example.com/a","required_terms":["hello"],"source_semantic_class":"event_news"}',
        )
        session.add(source)
        session.commit()
        source_id = source.id

    class FakeCrawler:
        def crawl(self, runtime_source):
            return CrawlBatch(
                items=[
                    CrawlItem(
                        url="https://example.com/a/articles/1",
                        canonical_url="https://example.com/a/articles/1",
                        title="Article 1",
                        raw_html="<html><body><p>Hello world.</p></body></html>",
                        published_at=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
                    )
                ],
                crawl_state={"source_id": source_id},
            )

    class FakeTask:
        def delay(self, source_id: str) -> None:
            crawl_service.crawl_runtime_source_now(source_id)

    monkeypatch.setattr(crawl_service, "SessionLocal", session_factory, raising=False)
    monkeypatch.setattr(crawl_service, "crawl_source_task", FakeTask(), raising=False)
    monkeypatch.setattr(
        crawl_service,
        "resolve_runtime_crawler",
        lambda runtime_source: FakeCrawler(),
        raising=False,
    )

    result = crawl_service.dispatch_runtime_due_crawls_native()

    with session_factory() as session:
        source = session.get(RuntimeSourceModel, source_id)
        crawl_runs = session.scalars(select(RuntimeCrawlRunModel)).all()
        raw_rows = session.scalars(select(RuntimeRawContentModel)).all()
        article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert result == {"queued_count": 1, "queued_source_ids": [source_id]}
    assert source is not None
    assert source.last_crawl_status == "completed"
    assert source.last_crawled_at is not None
    assert len(crawl_runs) == 1
    assert len(raw_rows) == 1
    assert len(article_rows) == 1


def _build_session_factory(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'bootstrap.db'}", future=True)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"ATTACH DATABASE '{tmp_path / 'policy_runtime.db'}' AS policy_runtime"
        )
    Base.metadata.create_all(
        engine,
        tables=[
            RuntimeSourceModel.__table__,
            RuntimeCrawlRunModel.__table__,
            RuntimeRawContentModel.__table__,
            RuntimeArticleModel.__table__,
            RuntimeDispatchLeaseModel.__table__,
        ],
    )
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)
