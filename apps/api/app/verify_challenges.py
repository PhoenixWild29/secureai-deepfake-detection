"""Short-lived WebAuthn challenge storage for enroll options."""

from __future__ import annotations

import threading
import time
from typing import Protocol


class ChallengeCache(Protocol):
    def put(self, key: str, value: str, *, ttl_seconds: int) -> None: ...

    def pop(self, key: str) -> str | None: ...


class MemoryChallengeCache:
    def __init__(self) -> None:
        self._rows: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def put(self, key: str, value: str, *, ttl_seconds: int) -> None:
        expires = time.time() + max(1, ttl_seconds)
        with self._lock:
            self._rows[key] = (value, expires)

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

    def pop(self, key: str) -> str | None:
        full = f"{self.prefix}:{key}"
        # Atomic get-and-delete so two enroll completes cannot share a challenge.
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
