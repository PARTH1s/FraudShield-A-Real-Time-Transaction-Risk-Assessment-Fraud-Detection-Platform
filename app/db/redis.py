import threading
import time
from functools import lru_cache

from redis import Redis

from app.core.config import get_settings


@lru_cache
def get_redis() -> Redis:
    # Short timeouts: Redis is on the hot path and we have a PostgreSQL fallback, so it is
    # better to give up quickly than to make the payment wait.
    return Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
    )


class RedisBreaker:
    """Small circuit breaker, so an outage doesn't cost every request a timeout.

    After a failure, Redis is skipped for `cooldown` seconds. It also remembers that writes
    may have been missed, so the cache is invalidated before it is trusted again. A new
    process starts in that state too, because the previous one may have died mid-outage.
    """

    def __init__(self, cooldown: float = 5.0):
        self.cooldown = cooldown
        self._lock = threading.Lock()
        self._open_until = 0.0
        self._cache_suspect = True

    def is_open(self) -> bool:
        return time.monotonic() < self._open_until

    def record_failure(self) -> None:
        with self._lock:
            self._open_until = time.monotonic() + self.cooldown
            self._cache_suspect = True

    def take_cache_suspect(self) -> bool:
        """True once after each outage. The caller must then invalidate the cache."""
        with self._lock:
            suspect, self._cache_suspect = self._cache_suspect, False
            return suspect

    def reset(self) -> None:
        with self._lock:
            self._open_until = 0.0
            self._cache_suspect = True


redis_breaker = RedisBreaker()
