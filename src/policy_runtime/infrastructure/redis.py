from redis import Redis

from policy_runtime.infrastructure.config import RuntimeSettings


def get_redis_client() -> Redis:
    settings = RuntimeSettings.from_env()
    return Redis.from_url(settings.redis_url)
