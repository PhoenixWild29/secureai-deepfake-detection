"""Real integration checks against CI postgres/redis (and Flask health).

The Continuous Integration "Integration Tests" job used to no-op when
tests/integration/ was missing. These tests require the service containers
that job already starts. Set REQUIRE_SERVICES=1 in CI so a missing service
fails instead of skipping.
"""

from __future__ import annotations

import os

import pytest


def _require_or_fail(reason: str) -> None:
    if os.environ.get("REQUIRE_SERVICES") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


def _libpq_url(database_url: str) -> str:
    """Strip SQLAlchemy driver suffixes so psycopg.connect accepts the URL."""
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1).replace(
        "postgresql+psycopg2://", "postgresql://", 1
    )


def test_postgres_accepts_select_1() -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        _require_or_fail("DATABASE_URL is not set")
    row = None
    try:
        import psycopg

        with psycopg.connect(_libpq_url(database_url)) as conn:
            row = conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001 — connection/driver errors only
        _require_or_fail(f"postgres unavailable: {exc}")
    assert row == (1,)


def test_redis_ping() -> None:
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        _require_or_fail("REDIS_URL is not set")
    pong = None
    try:
        import redis

        pong = redis.Redis.from_url(redis_url, decode_responses=True).ping()
    except Exception as exc:  # noqa: BLE001
        _require_or_fail(f"redis unavailable: {exc}")
    assert pong is True


def test_flask_health_endpoint() -> None:
    """Offline health check via Flask test_client (no live server required)."""
    from api import app

    client = app.test_client()
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload is not None
    assert payload.get("status") == "healthy"
