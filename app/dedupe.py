from functools import lru_cache
from typing import Protocol

import redis

from app.config import get_settings

DELIVERY_TTL = 7 * 24 * 3600


class DedupeStore(Protocol):
    def first_time(self, delivery_id: str) -> bool: ...


class RedisDedupeStore:
    def __init__(self, client: redis.Redis):
        self.redis = client

    def first_time(self, delivery_id: str) -> bool:
        return bool(self.redis.set(f"delivery:{delivery_id}", 1, nx=True, ex=DELIVERY_TTL))


@lru_cache
def get_dedupe_store() -> DedupeStore:
    return RedisDedupeStore(redis.Redis.from_url(get_settings().redis_url))
