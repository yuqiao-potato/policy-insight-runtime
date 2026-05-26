from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.url import resolve_database_url


def _resolve_database_url(database_url: str) -> str:
    return resolve_database_url(database_url)


settings = RuntimeSettings.from_env()
engine = create_engine(resolve_database_url(settings.database_url), future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
