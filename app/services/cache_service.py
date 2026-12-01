"""
Thread-safe in-process caching and per-user data-revision tracking.
Automatically isolates entries by database engine identity so isolated test
databases never collide with each other or with production/development caches.
"""

import threading
import time
from collections import OrderedDict


class BoundedTTLCache:
    """Thread-safe LRU cache with per-entry TTL expiration."""

    def __init__(self, maxsize: int = 512, default_ttl: float = 30.0):
        self._maxsize = maxsize
        self._default_ttl = default_ttl
        self._lock = threading.RLock()
        self._data: OrderedDict[tuple, tuple[float, object]] = OrderedDict()

    def get(self, key: tuple, default=None):
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return default
            expires_at, val = entry
            if expires_at < now:
                self._data.pop(key, None)
                return default
            self._data.move_to_end(key)
            return val

    def set(self, key: tuple, value, ttl: float | None = None) -> None:
        expires_at = time.monotonic() + (
            self._default_ttl if ttl is None else ttl
        )
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = (expires_at, value)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def delete_prefix(self, prefix: tuple) -> None:
        n = len(prefix)
        with self._lock:
            keys_to_remove = [k for k in self._data if k[:n] == prefix]
            for k in keys_to_remove:
                self._data.pop(k, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class CacheRegistry:
    """Coordinates query caches, RAG index caches, embedding dedup, and revisions."""

    def __init__(self):
        self._rev_lock = threading.RLock()
        self._revisions: dict[tuple[int, int, str], int] = {}
        self.route_cache = BoundedTTLCache(maxsize=512, default_ttl=15.0)
        self.header_cache = BoundedTTLCache(maxsize=256, default_ttl=10.0)
        self.gmail_cache = BoundedTTLCache(maxsize=256, default_ttl=20.0)
        self.rag_cache = BoundedTTLCache(maxsize=128, default_ttl=120.0)
        self.chat_reply_cache = BoundedTTLCache(maxsize=256, default_ttl=60.0)
        self.embedding_hash_cache = BoundedTTLCache(maxsize=2048, default_ttl=3600.0)

    def get_revision(self, engine_key: int, user_id: int, scope: str = "all") -> int:
        with self._rev_lock:
            return self._revisions.get((engine_key, user_id, scope), 0)

    def bump_revision(self, engine_key: int, user_id: int, scope: str = "all") -> None:
        with self._rev_lock:
            k = (engine_key, user_id, scope)
            self._revisions[k] = self._revisions.get(k, 0) + 1
            if scope != "all":
                all_k = (engine_key, user_id, "all")
                self._revisions[all_k] = self._revisions.get(all_k, 0) + 1
        self.route_cache.delete_prefix((engine_key, user_id))
        self.header_cache.delete_prefix((engine_key, user_id))
        if scope in ("email", "task", "all"):
            self.chat_reply_cache.delete_prefix((engine_key, user_id))
        if scope in ("email", "all"):
            self.rag_cache.delete_prefix((engine_key, user_id))
        if scope in ("gmail", "all"):
            self.gmail_cache.delete_prefix((engine_key, user_id))

    def clear_all(self) -> None:
        with self._rev_lock:
            self._revisions.clear()
        self.route_cache.clear()
        self.header_cache.clear()
        self.gmail_cache.clear()
        self.rag_cache.clear()
        self.chat_reply_cache.clear()


app_cache = CacheRegistry()
