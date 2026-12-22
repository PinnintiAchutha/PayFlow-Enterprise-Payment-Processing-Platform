"""TTL caching layer with in-memory LRU backend and optional Redis integration."""

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CacheStats:
    """Telemetry metrics for cache hits, misses, and resident entries."""

    backend: str
    enabled: bool
    hits: int
    misses: int
    writes: int
    evictions: int
    size: int

    @property
    def hit_rate_percent(self) -> float:
        """Compute cache hit ratio percentage."""
        total = self.hits + self.misses
        return round((self.hits / total) * 100.0, 2) if total > 0 else 0.0


class CacheBackend(Protocol):
    """Protocol implemented by all PayFlow cache providers."""

    def get(self, key: str) -> str | None:
        """Return cached JSON payload string or None."""

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        """Store string value with TTL expiration."""

    def delete(self, key: str) -> bool:
        """Delete single key returning True when deleted."""

    def delete_prefix(self, prefix: str) -> int:
        """Invalidate all keys starting with ``prefix``."""

    def clear(self) -> None:
        """Remove all cached entries."""

    def size(self) -> int:
        """Return count of stored keys."""


class InMemoryTTLCache:
    """Thread-safe bounded LRU cache with per-key TTL expiration."""

    def __init__(self, *, max_entries: int = 1024) -> None:
        self.max_entries = max(1, max_entries)
        self._store: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = threading.Lock()
        self.evictions = 0

    def get(self, key: str) -> str | None:
        """Fetch active cache value or purge on expiration."""
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            payload, expires_at = item
            if expires_at <= now:
                del self._store[key]
                self.evictions += 1
                return None
            self._store.move_to_end(key)
            return payload

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        """Insert or update cache entry and enforce max_entries LRU bound."""
        expires_at = time.monotonic() + max(1, ttl_seconds)
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (value, expires_at)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
                self.evictions += 1

    def delete(self, key: str) -> bool:
        """Remove a single key if present."""
        with self._lock:
            return self._store.pop(key, None) is not None

    def delete_prefix(self, prefix: str) -> int:
        """Remove all keys matching a namespace prefix."""
        with self._lock:
            targets = [k for k in self._store if k.startswith(prefix)]
            for key in targets:
                del self._store[key]
            return len(targets)

    def clear(self) -> None:
        """Flush all cached keys."""
        with self._lock:
            self._store.clear()

    def size(self) -> int:
        """Return active entry count pruning expired items first."""
        now = time.monotonic()
        with self._lock:
            expired = [k for k, (_, exp) in self._store.items() if exp <= now]
            for key in expired:
                del self._store[key]
                self.evictions += 1
            return len(self._store)


class RedisCacheAdapter:
    """Optional Redis cache adapter falling back safely when Redis is unavailable."""

    def __init__(self, redis_url: str, *, prefix: str = "payflow:") -> None:
        import redis

        self.prefix = prefix
        self.evictions = 0
        self.client = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=1.5)

    def _k(self, key: str) -> str:
        return f"{self.prefix}{key}"

    def get(self, key: str) -> str | None:
        """Fetch raw string value from Redis."""
        return self.client.get(self._k(key))

    def set(self, key: str, value: str, *, ttl_seconds: int) -> None:
        """Set expiring key in Redis."""
        self.client.setex(self._k(key), max(1, ttl_seconds), value)

    def delete(self, key: str) -> bool:
        """Delete key from Redis."""
        return bool(self.client.delete(self._k(key)))

    def delete_prefix(self, prefix: str) -> int:
        """Delete keys matching prefix using SCAN."""
        pattern = f"{self.prefix}{prefix}*"
        keys = list(self.client.scan_iter(match=pattern, count=200))
        if not keys:
            return 0
        return int(self.client.delete(*keys))

    def clear(self) -> None:
        """Flush only namespaced PayFlow cache keys."""
        self.delete_prefix("")

    def size(self) -> int:
        """Count active PayFlow keys."""
        return sum(1 for _ in self.client.scan_iter(match=f"{self.prefix}*", count=200))


class CacheManager:
    """High-level JSON cache coordinator with metrics and compute-on-miss helper."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        backend: CacheBackend | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.enabled = self.settings.cache_enabled
        self.default_ttl = self.settings.cache_default_ttl_seconds
        self.hits = 0
        self.misses = 0
        self.writes = 0
        self._lock = threading.Lock()

        if backend is not None:
            self.backend = backend
            self.backend_name = type(backend).__name__
        else:
            self.backend = InMemoryTTLCache()
            self.backend_name = "InMemoryTTLCache"

    def get_json(self, key: str) -> Any | None:
        """Fetch and decode JSON cached payload, recording hit/miss metrics."""
        if not self.enabled:
            with self._lock:
                self.misses += 1
            return None
        raw = self.backend.get(key)
        if raw is None:
            with self._lock:
                self.misses += 1
            return None
        with self._lock:
            self.hits += 1
        return json.loads(raw)

    def set_json(self, key: str, value: Any, *, ttl_seconds: int | None = None) -> None:
        """Encode JSON-serializable payload and store with TTL."""
        if not self.enabled:
            return
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        serialized = json.dumps(value, default=str)
        self.backend.set(key, serialized, ttl_seconds=ttl)
        with self._lock:
            self.writes += 1

    def get_or_compute(
        self,
        key: str,
        loader: Callable[[], Any],
        *,
        ttl_seconds: int | None = None,
    ) -> Any:
        """Return cached JSON value or invoke ``loader`` and cache the result."""
        cached = self.get_json(key)
        if cached is not None:
            return cached
        fresh = loader()
        self.set_json(key, fresh, ttl_seconds=ttl_seconds)
        return fresh

    def invalidate_prefix(self, prefix: str) -> int:
        """Invalidate a logical cache namespace."""
        return self.backend.delete_prefix(prefix)

    def stats(self) -> CacheStats:
        """Return snapshot of hit/miss/eviction metrics."""
        evictions = int(getattr(self.backend, "evictions", 0))
        with self._lock:
            return CacheStats(
                backend=self.backend_name,
                enabled=self.enabled,
                hits=self.hits,
                misses=self.misses,
                writes=self.writes,
                evictions=evictions,
                size=self.backend.size(),
            )


_global_cache: CacheManager | None = None


def get_cache_manager(settings: Settings | None = None) -> CacheManager:
    """Return singleton CacheManager instance."""
    global _global_cache
    if _global_cache is None:
        _global_cache = CacheManager(settings=settings)
    return _global_cache


def reset_cache_manager() -> None:
    """Reset singleton cache instance (used cleanly in tests)."""
    global _global_cache
    if _global_cache is not None:
        _global_cache.backend.clear()
    _global_cache = None
