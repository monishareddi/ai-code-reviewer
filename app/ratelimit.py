import time
from functools import lru_cache

import redis

from app.config import get_settings


class RateLimiter:
    def __init__(self, client: redis.Redis, limit: int, window_seconds: int = 3600):
        self.redis = client
        self.limit = limit
        self.window = window_seconds

    def allow(self, key: str) -> bool:
        if self.limit <= 0:
            return True
        bucket = int(time.time() // self.window)
        name = f"ratelimit:{key}:{bucket}"
        count = self.redis.incr(name)
        if count == 1:
            self.redis.expire(name, self.window)
        return count <= self.limit


@lru_cache
def get_rate_limiter() -> RateLimiter:
    settings = get_settings()
    return RateLimiter(redis.Redis.from_url(settings.redis_url), settings.reviews_per_hour)
