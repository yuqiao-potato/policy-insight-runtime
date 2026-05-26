from __future__ import annotations

import pytest

from policy_runtime.infrastructure.lark.ingress import RedisDedupStore


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expiries: dict[str, int] = {}

    def set(self, name: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and name in self.values:
            return False
        self.values[name] = value
        if ex is not None:
            self.expiries[name] = ex
        return True

    def delete(self, name: str) -> int:
        existed = name in self.values
        self.values.pop(name, None)
        self.expiries.pop(name, None)
        return int(existed)


def test_redis_dedup_store_shares_claims_across_store_instances() -> None:
    redis = FakeRedis()
    first_store = RedisDedupStore(redis_client=redis)
    second_store = RedisDedupStore(redis_client=redis)

    assert first_store.claim("om_same", ttl_seconds=60) is False
    assert second_store.claim("om_same", ttl_seconds=60) is True
    assert redis.expiries["policy_runtime:lark:message_dedup:om_same"] == 60

    first_store.release("om_same")

    assert second_store.claim("om_same", ttl_seconds=60) is False


def test_redis_dedup_store_fails_open_when_redis_is_unavailable() -> None:
    class BrokenRedis:
        def set(self, *args, **kwargs):
            raise RuntimeError("redis unavailable")

    store = RedisDedupStore(redis_client=BrokenRedis())

    assert store.claim("om_same", ttl_seconds=60) is False


def test_redis_dedup_store_requires_positive_ttl() -> None:
    redis = FakeRedis()
    store = RedisDedupStore(redis_client=redis)

    with pytest.raises(ValueError, match="ttl_seconds"):
        store.claim("om_same", ttl_seconds=0)
