from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.models import RuntimeSourceModel
from policy_runtime.infrastructure.db.session import SessionLocal

from policy_runtime.infrastructure.db.models import RuntimeDispatchLeaseModel
from policy_runtime.domains.crawling.validation import validate_runtime_source_crawl_config

_RUNTIME_SOURCE_SEED_PATH = Path(__file__).resolve().parents[2] / "app/bootstrap/default_sources.json"


def load_runtime_source_seed() -> list[dict]:
    return json.loads(_RUNTIME_SOURCE_SEED_PATH.read_text(encoding="utf-8"))


def bootstrap_runtime_source_seed(
    session: Session,
    *,
    seed_records: list[dict] | None = None,
) -> dict[str, int]:
    records = list(seed_records or load_runtime_source_seed())
    created_count = 0
    updated_count = 0

    for record in records:
        base_url = str(record.get("base_url") or "").strip()
        if not base_url:
            continue

        validated = validate_runtime_source_crawl_config(record)
        crawl_config_json = json.dumps(validated.crawl_config, ensure_ascii=True, sort_keys=True)
        crawl_state_json = json.dumps(_as_json_mapping(record.get("crawl_state")), ensure_ascii=True, sort_keys=True)
        now = datetime.now(UTC)
        existing = session.scalar(
            select(RuntimeSourceModel)
            .where(RuntimeSourceModel.base_url == base_url)
            .limit(1)
        )
        if existing is None:
            session.add(
                RuntimeSourceModel(
                    name=str(record.get("name") or base_url).strip(),
                    base_url=base_url,
                    country=str(record.get("country") or "").strip(),
                    source_tier=str(record.get("source_tier") or "").strip(),
                    crawl_method=validated.crawl_method or str(record.get("crawl_method") or "web").strip(),
                    crawl_interval_hours=int(record.get("crawl_interval_hours") or 3),
                    crawl_config_json=crawl_config_json,
                    crawl_state_json=crawl_state_json,
                    is_active=bool(record.get("is_active", True)),
                    updated_at=now,
                )
            )
            created_count += 1
            continue

        existing.name = str(record.get("name") or existing.name).strip()
        existing.country = str(record.get("country") or existing.country).strip()
        existing.source_tier = str(record.get("source_tier") or existing.source_tier).strip()
        existing.crawl_method = validated.crawl_method or str(record.get("crawl_method") or existing.crawl_method).strip()
        existing.crawl_interval_hours = int(
            record.get("crawl_interval_hours") or existing.crawl_interval_hours
        )
        existing.crawl_config_json = crawl_config_json
        if "crawl_state" in record:
            existing.crawl_state_json = crawl_state_json
        if "is_active" in record:
            existing.is_active = bool(record.get("is_active"))
        existing.updated_at = now
        updated_count += 1

    session.commit()
    return {
        "seeded_count": len(records),
        "created_count": created_count,
        "updated_count": updated_count,
    }


def bootstrap_runtime_crawling(
    *,
    settings: RuntimeSettings | None = None,
    session_factory=SessionLocal,
    seed_records: list[dict] | None = None,
) -> dict[str, object]:
    resolved_settings = settings or RuntimeSettings.from_env()
    if not resolved_settings.runtime_crawl_seed_on_bootstrap:
        return {
            "ok": True,
            "skipped": True,
            "reason": "disabled",
            "seeded_count": 0,
            "created_count": 0,
            "updated_count": 0,
        }

    try:
        with session_factory() as session:
            result = bootstrap_runtime_source_seed(session, seed_records=seed_records)
    except ValueError:
        raise
    except Exception as exc:  # pragma: no cover - startup safety net
        return {
            "ok": False,
            "skipped": True,
            "reason": "unavailable",
            "error": str(exc),
            "seeded_count": 0,
            "created_count": 0,
            "updated_count": 0,
        }

    return {"ok": True, **result}


def acquire_dispatch_lease(
    session: Session,
    *,
    lease_key: str,
    owner: str,
    expires_at: datetime,
) -> bool:
    now = datetime.now(UTC)
    normalized_expires_at = _coerce_utc(expires_at)

    updated = session.execute(
        update(RuntimeDispatchLeaseModel)
        .where(RuntimeDispatchLeaseModel.lease_key == lease_key)
        .where(RuntimeDispatchLeaseModel.expires_at <= now)
        .values(
            owner=owner,
            acquired_at=now,
            expires_at=normalized_expires_at,
        )
    )
    if updated.rowcount == 1:
        session.commit()
        return True

    lease = RuntimeDispatchLeaseModel(
        lease_key=lease_key,
        owner=owner,
        acquired_at=now,
        expires_at=normalized_expires_at,
    )
    session.add(lease)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return False
    return True


def _coerce_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _as_json_mapping(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return value
    return {}
