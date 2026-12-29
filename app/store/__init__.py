from functools import lru_cache

from app.config import get_settings
from app.store.base import ReviewStats, Store
from app.store.memory import MemoryStore


@lru_cache
def get_store() -> Store:
    from app.store.postgres import PostgresStore

    return PostgresStore(get_settings().database_url)


__all__ = ["Store", "ReviewStats", "MemoryStore", "get_store"]
