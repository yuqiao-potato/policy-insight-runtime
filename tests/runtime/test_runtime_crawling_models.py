from pathlib import Path

from policy_runtime.infrastructure.db.models import (
    NotificationReceiptStateModel,
    NotificationSendModel,
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeDispatchLeaseModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)


def test_runtime_crawling_models_expose_expected_table_names() -> None:
    assert RuntimeSourceModel.__tablename__ == "runtime_sources"
    assert RuntimeCrawlRunModel.__tablename__ == "runtime_crawl_runs"
    assert RuntimeRawContentModel.__tablename__ == "runtime_raw_contents"
    assert RuntimeArticleModel.__tablename__ == "runtime_articles"
    assert RuntimeDispatchLeaseModel.__tablename__ == "runtime_dispatch_leases"
    assert RuntimeSourceModel.__table__.schema == "policy_runtime"
    assert RuntimeCrawlRunModel.__table__.schema == "policy_runtime"
    assert RuntimeRawContentModel.__table__.schema == "policy_runtime"
    assert RuntimeArticleModel.__table__.schema == "policy_runtime"
    assert RuntimeDispatchLeaseModel.__table__.schema == "policy_runtime"


def test_runtime_source_model_exposes_crawl_state_json_column() -> None:
    assert hasattr(RuntimeSourceModel, "crawl_state_json")


def test_notification_models_use_legacy_policy_insight_schema() -> None:
    assert NotificationSendModel.__tablename__ == "notification_sends"
    assert NotificationReceiptStateModel.__tablename__ == "notification_receipt_states"
    assert NotificationSendModel.__table__.schema == "policy_insight"
    assert NotificationReceiptStateModel.__table__.schema == "policy_insight"


def test_runtime_crawling_models_define_runtime_ingest_uniqueness_constraints() -> None:
    raw_unique_constraints = {constraint.name for constraint in RuntimeRawContentModel.__table__.constraints}
    article_unique_constraints = {constraint.name for constraint in RuntimeArticleModel.__table__.constraints}

    assert "uq_runtime_raw_contents_source_canonical_hash" in raw_unique_constraints
    assert "uq_runtime_articles_raw_content_id" in article_unique_constraints


def test_runtime_raw_contents_migration_adds_runtime_ingest_uniqueness_constraints() -> None:
    migration = Path(
        "src/policy_runtime/infrastructure/db/alembic/versions/20260518_01_runtime_crawl_ingest_constraints.py"
    ).read_text(encoding="utf-8")

    assert "uq_runtime_raw_contents_source_canonical_hash" in migration
    assert '"runtime_raw_contents"' in migration
    assert '"source_id", "canonical_url", "content_hash"' in migration
    assert "uq_runtime_articles_raw_content_id" in migration


def test_runtime_migrations_use_postgres_safe_boolean_defaults() -> None:
    notification_migration = Path(
        "src/policy_runtime/infrastructure/db/alembic/versions/20260516_01_notification_tables.py"
    ).read_text(encoding="utf-8")
    notification_bridge = Path(
        "src/policy_runtime/infrastructure/db/alembic/versions/20260522_01_notification_schema_bridge.py"
    ).read_text(encoding="utf-8")
    crawling_migration = Path(
        "src/policy_runtime/infrastructure/db/alembic/versions/20260517_01_runtime_crawling_tables.py"
    ).read_text(encoding="utf-8")

    assert 'server_default=sa.text("false")' in notification_migration
    assert 'server_default=sa.text("true")' in crawling_migration
    assert 'server_default=sa.text("0")' not in notification_migration
    assert 'server_default=sa.text("1")' not in crawling_migration
    assert 'NOTIFICATION_SCHEMA = "policy_insight"' not in notification_migration
    assert 'NOTIFICATION_SCHEMA = "policy_insight"' in notification_bridge
    assert 'LEGACY_NOTIFICATION_SCHEMA = "public"' in notification_bridge
    assert "ALTER TABLE public.notification_sends SET SCHEMA policy_insight" in notification_bridge
    assert (
        "ALTER TABLE public.notification_receipt_states SET SCHEMA policy_insight"
        in notification_bridge
    )


def test_runtime_crawling_migration_widens_alembic_version_for_long_revision_ids() -> None:
    migration = Path(
        "src/policy_runtime/infrastructure/db/alembic/versions/20260517_01_runtime_crawling_tables.py"
    ).read_text(encoding="utf-8")

    assert "ALTER TABLE alembic_version ALTER COLUMN version_num TYPE TEXT" in migration
