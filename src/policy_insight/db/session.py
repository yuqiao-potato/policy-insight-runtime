from __future__ import annotations

from collections.abc import Generator
from urllib.parse import urlsplit, urlunsplit

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from policy_insight.core.config import get_settings
from policy_insight.db.base import SCHEMA_NAME

settings = get_settings()


def _normalize_database_url(url: str) -> str:
    normalized = str(url or "").strip()
    if not normalized:
        return normalized
    parsed = urlsplit(normalized)
    if parsed.hostname != "localhost":
        return normalized
    scheme = parsed.scheme
    netloc = parsed.netloc
    if not scheme.startswith("postgresql"):
        return normalized
    if "@localhost" not in netloc and netloc != "localhost" and ":localhost" not in netloc:
        return normalized
    updated_netloc = netloc.replace("@localhost", "@127.0.0.1").replace(":localhost", ":127.0.0.1")
    if updated_netloc == "localhost":
        updated_netloc = "127.0.0.1"
    return urlunsplit((parsed.scheme, updated_netloc, parsed.path, parsed.query, parsed.fragment))


engine = sa.create_engine(
    _normalize_database_url(settings.database_url),
    echo=settings.sqlalchemy_echo,
    pool_pre_ping=True,
    future=True,
)


@event.listens_for(engine, "connect")
def _set_search_path(dbapi_connection, connection_record) -> None:  # noqa: ANN001, ARG001
    cursor = dbapi_connection.cursor()
    cursor.execute(f"SET search_path TO {SCHEMA_NAME}, public")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
