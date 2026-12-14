"""Short-lived WebAuthn challenge storage and intake replay dedupe."""

from __future__ import annotations

import threading
import time
from typing import Protocol


class ChallengeCache(Protocol):
    def put(self, key: str, value: str, *, ttl_seconds: int) -> None: ...

    def pop(self, key: str) -> str | None: ...

    def get(self, key: str) -> str | None: ...

    def claim(self, key: str, value: str, *, ttl_seconds: int) -> bool:
        """Store ``value`` only if ``key`` is absent. True when newly claimed."""

        ...


class MemoryChallengeCache:
    def __init__(self) -> None:
        self._rows: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def put(self, key: str, value: str, *, ttl_seconds: int) -> None:
        expires = time.time() + max(1, ttl_seconds)
        with self._lock:
            self._rows[key] = (value, expires)

    def get(self, key: str) -> str | None:
        now = time.time()
        with self._lock:
            item = self._rows.get(key)
            if item is None:
                return None
            value, expires = item
            if expires <= now:
                self._rows.pop(key, None)
                return None
            return value

    def claim(self, key: str, value: str, *, ttl_seconds: int) -> bool:
        expires = time.time() + max(1, ttl_seconds)
        now = time.time()
        with self._lock:
            existing = self._rows.get(key)
            if existing is not None:
                _old, old_expires = existing
                if old_expires > now:
                    return False
            self._rows[key] = (value, expires)
            return True

    def pop(self, key: str) -> str | None:
        now = time.time()
        with self._lock:
            item = self._rows.pop(key, None)
            if item is None:
                return None
            value, expires = item
            if expires <= now:
                return None
            return value


class RedisChallengeCache:
    def __init__(self, client: object, *, prefix: str) -> None:
        self.redis = client
        self.prefix = prefix

    def put(self, key: str, value: str, *, ttl_seconds: int) -> None:
        self.redis.set(f"{self.prefix}:{key}", value, ex=max(1, ttl_seconds))  # type: ignore[attr-defined]

    def get(self, key: str) -> str | None:
        value = self.redis.get(f"{self.prefix}:{key}")  # type: ignore[attr-defined]
        if value is None:
            return None
        if isinstance(value, bytes):
            return value.decode("utf-8")
        return str(value)

    def claim(self, key: str, value: str, *, ttl_seconds: int) -> bool:
        # SET NX EX — first writer wins for Slack/email replay windows.
        ok = self.redis.set(  # type: ignore[attr-defined]
            f"{self.prefix}:{key}",
            value,
            nx=True,
            ex=max(1, ttl_seconds),
        )
        return bool(ok)

    def pop(self, key: str) -> str | None:
        full = f"{self.prefix}:{key}"
        getdel = getattr(self.redis, "getdel", None)
        if callable(getdel):
            value = getdel(full)
        else:
            value = self.redis.execute_command("GETDEL", full)  # type: ignore[attr-defined]
        if value is None:
            return None
        if isinstance(value, bytes):
            return value.decode("utf-8")
        return str(value)


def build_challenge_cache(*, redis_url: str, queue_backend: str, queue_key: str) -> ChallengeCache:
    if queue_backend == "redis" and redis_url:
        import redis

        client = redis.Redis.from_url(redis_url, decode_responses=True)
        return RedisChallengeCache(client, prefix=f"{queue_key}:verify:chal")
    return MemoryChallengeCache()
