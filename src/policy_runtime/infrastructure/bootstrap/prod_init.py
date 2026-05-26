from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from policy_runtime.infrastructure.db.session import _resolve_database_url


@dataclass(frozen=True)
class ProdInitManifest:
    package_version: str
    exported_at: str | None
    git_commit: str
    expected_alembic_revision: str
    dump_file: str
    source_database: str | None
    include_schemas: tuple[str, ...]
    include_tables: tuple[str, ...]
    exclude_tables: tuple[str, ...]


def load_prod_init_manifest(path: str | Path) -> ProdInitManifest:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return ProdInitManifest(
        package_version=str(payload["package_version"]),
        exported_at=(
            None if payload.get("exported_at") is None else str(payload["exported_at"])
        ),
        git_commit=str(payload["git_commit"]),
        expected_alembic_revision=str(payload["expected_alembic_revision"]),
        dump_file=str(payload["dump_file"]),
        source_database=(
            None
            if payload.get("source_database") is None
            else str(payload["source_database"])
        ),
        include_schemas=tuple(payload.get("include", {}).get("schemas", [])),
        include_tables=tuple(payload.get("include", {}).get("tables", [])),
        exclude_tables=tuple(payload.get("exclude", {}).get("tables", [])),
    )


def inspect_database_objects(database_url: str) -> dict[str, object]:
    engine = create_engine(_resolve_database_url(database_url), future=True)
    try:
        inspector = inspect(engine)
        schemas = set(inspector.get_schema_names())
        tables: set[tuple[str, str]] = set()
        for schema in schemas:
            for table_name in inspector.get_table_names(schema=schema):
                tables.add((schema, table_name))
        return {"schemas": schemas, "tables": tables}
    finally:
        engine.dispose()


def check_target_database_is_empty(
    database_url: str,
    *,
    required_schemas: list[str],
    required_tables: list[tuple[str, str]],
) -> dict[str, object]:
    inspected = inspect_database_objects(database_url)
    schemas = inspected["schemas"]
    tables = inspected["tables"]
    found_schemas = sorted(schema for schema in required_schemas if schema in schemas)
    found_tables = sorted(table for table in required_tables if table in tables)
    return {
        "ok": not found_schemas and not found_tables,
        "found_schemas": found_schemas,
        "found_tables": found_tables,
    }


def collect_post_restore_stats(database_url: str) -> dict[str, object]:
    engine = create_engine(_resolve_database_url(database_url), future=True)
    try:
        with engine.connect() as conn:
            alembic_revision = conn.execute(text("select version_num from alembic_version")).scalar()
            policy_events = conn.execute(text("select count(*) from policy_insight.policy_events")).scalar()
            knowledge_base = conn.execute(text("select count(*) from policy_insight.knowledge_base")).scalar()
            runtime_sources = conn.execute(text("select count(*) from policy_runtime.runtime_sources")).scalar()
            runtime_articles = conn.execute(text("select count(*) from policy_runtime.runtime_articles")).scalar()
            latest_articles = conn.execute(
                text(
                    """
                    select title, published_at
                    from policy_runtime.runtime_articles
                    order by published_at desc nulls last, id desc
                    limit 5
                    """
                )
            ).mappings().all()
        return {
            "alembic_version": alembic_revision,
            "policy_events_count": int(policy_events or 0),
            "knowledge_base_count": int(knowledge_base or 0),
            "runtime_sources_count": int(runtime_sources or 0),
            "runtime_articles_count": int(runtime_articles or 0),
            "latest_runtime_articles": [_json_safe_row(dict(row)) for row in latest_articles],
        }
    finally:
        engine.dispose()


def _json_safe_row(row: dict[str, object]) -> dict[str, object]:
    payload: dict[str, object] = {}
    for key, value in row.items():
        if isinstance(value, (date, datetime)):
            payload[key] = value.isoformat()
        else:
            payload[key] = value
    return payload
