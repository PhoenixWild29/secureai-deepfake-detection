#!/usr/bin/env python3
"""Rebuild API health entry point for CI and local smoke checks.

Exercises public ``GET /health`` from ``apps/api`` with in-memory backends so
Postgres and Redis are not required. Replaces the legacy
``python main.py --mode=test --action=health`` path, which imports
``video_processing`` (archived in commit 2772651).

Run from the repository root with ``PYTHONPATH=apps/api`` and the rebuild
packages installed (see ``AGENTS.md`` / ``apps/api/requirements-dev.txt``).
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


def main() -> int:
    # Import only after path setup so a missing PYTHONPATH yields a clear error.
    try:
        from fastapi.testclient import TestClient

        from app.main import create_app
        from secureai_shared.queue import MemoryJobQueue
        from secureai_shared.settings import Settings
        from secureai_shared.storage import FileSystemStorage
        from secureai_shared.store import MemoryJobStore
    except ImportError as exc:
        print(
            "api_health_check: rebuild API imports failed. "
            "Install apps/api/requirements-dev.txt and packages/shared, "
            f"and set PYTHONPATH=apps/api. ({exc})",
            file=sys.stderr,
        )
        return 1

    with tempfile.TemporaryDirectory(prefix="secureai-health-") as media_root:
        settings = Settings(
            auth_mode="dev",
            clerk_issuer="",
            clerk_jwks_url="",
            clerk_authorized_parties=(),
            database_url="postgresql+psycopg://unused/unused",
            redis_url="",
            queue_backend="memory",
            queue_key="secureai:jobs",
            storage_backend="filesystem",
            media_root=media_root,
            s3_endpoint="",
            s3_bucket="",
            s3_access_key_id="",
            s3_secret_access_key="",
            s3_region="us-east-1",
            cors_origins=("http://localhost:3000",),
            dev_subject="user_dev",
            max_upload_bytes=50_000_000,
        )
        store = MemoryJobStore()
        queue = MemoryJobQueue()
        storage = FileSystemStorage(Path(media_root))
        app = create_app(
            settings=settings,
            store=store,
            queue=queue,
            storage=storage,
        )
        with TestClient(app) as client:
            response = client.get("/health")

    if response.status_code != 200:
        print(
            f"api_health_check: GET /health returned {response.status_code}: {response.text}",
            file=sys.stderr,
        )
        return 1

    body = response.json()
    if body.get("status") != "ok" or body.get("service") != "secureai-api":
        print(
            f"api_health_check: unexpected health payload: {json.dumps(body)}",
            file=sys.stderr,
        )
        return 1

    print(json.dumps({"health": body, "entry_point": "GET /health (apps/api)"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
