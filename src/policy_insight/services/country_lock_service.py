from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from uuid import uuid4

from redis.exceptions import RedisError

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.core.metrics import (
    record_normalization_country_lock_acquire,
    set_normalization_country_lock_held,
)
from policy_insight.domain.enums import CountryCode
from policy_insight.integrations.redis import get_redis_client

logger = get_logger(__name__)

_LOCK_PREFIX = "policy_insight:normalization:country_lock:"
_RELEASE_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
  return redis.call("del", KEYS[1])
end
return 0
"""


class CountryLockTimeoutError(RuntimeError):
    """Raised when normalization country locks cannot be acquired in time."""


def _country_value(value: CountryCode | str | None) -> str | None:
    if value is None:
        return None
    scalar = value.value if hasattr(value, "value") else value
    if not isinstance(scalar, str):
        return None
    normalized = scalar.strip().upper()
    return normalized or None


def _lock_countries(countries: Iterable[CountryCode | str | None]) -> list[str]:
    normalized = [
        country for country in (_country_value(value) for value in countries) if country is not None
    ]
    if not normalized:
        return ["UNKNOWN"]
    return sorted(set(normalized))


def _lock_key(country: str) -> str:
    return f"{_LOCK_PREFIX}{country}"


def _release_lock(*, key: str, token: str) -> None:
    client = get_redis_client()
    try:
        client.eval(_RELEASE_SCRIPT, 1, key, token)
    except RedisError as exc:  # pragma: no cover
        logger.warning("country_lock.release_failed", key=key, error=str(exc))


@contextmanager
def normalization_country_lock(
    countries: Iterable[CountryCode | str | None],
) -> Iterator[list[str]]:
    settings = get_settings()
    normalized_countries = _lock_countries(countries)
    if not getattr(settings, "normalization_country_lock_enabled", True):
        yield normalized_countries
        return

    token = str(uuid4())
    acquired_keys: list[tuple[str, str]] = []
    deadline = time.monotonic() + max(0.1, float(settings.normalization_country_lock_wait_seconds))
    ttl_seconds = max(1, int(settings.normalization_country_lock_ttl_seconds))
    retry_interval_seconds = max(
        0.01,
        float(settings.normalization_country_lock_retry_interval_seconds),
    )
    client = get_redis_client()

    try:
        for country in normalized_countries:
            key = _lock_key(country)
            while True:
                try:
                    acquired = bool(client.set(key, token, nx=True, ex=ttl_seconds))
                except RedisError as exc:
                    record_normalization_country_lock_acquire(
                        country=country,
                        outcome="backend_error",
                    )
                    raise RuntimeError(
                        f"Failed to acquire normalization country lock for {country}"
                    ) from exc

                if acquired:
                    acquired_keys.append((country, key))
                    record_normalization_country_lock_acquire(country=country, outcome="acquired")
                    set_normalization_country_lock_held(country=country, is_held=True)
                    break

                if time.monotonic() >= deadline:
                    record_normalization_country_lock_acquire(country=country, outcome="timeout")
                    raise CountryLockTimeoutError(
                        f"Timed out acquiring normalization country lock for {country}"
                    )
                time.sleep(retry_interval_seconds)

        logger.info("country_lock.acquired", countries=normalized_countries)
        yield normalized_countries
    finally:
        for country, key in reversed(acquired_keys):
            _release_lock(key=key, token=token)
            set_normalization_country_lock_held(country=country, is_held=False)


__all__ = ["CountryLockTimeoutError", "normalization_country_lock"]
