"""Sweep pending Verify requests past the passkey window and trigger callbacks.

Usage (API process environment, Postgres available):

    PYTHONPATH=apps/api python -m app.verify_callback_cli --once

Or from the worker image / virtualenv (same DATABASE_URL and callback settings):

    python -m worker --verify-callbacks-once

Does not print one-time codes. Console delivery stays AUTH_MODE=dev only.
Stub providers mark requests skipped and never store a code.
"""

from __future__ import annotations

import argparse
import logging

from secureai_shared.settings import load_settings
from secureai_shared.verify_callback import build_callback_provider, sweep_due_callbacks
from secureai_shared.verify_store import PostgresVerifyStore

logger = logging.getLogger("secureai.verify.callback_cli")


def process_due(*, limit: int = 50) -> dict[str, int]:
    settings = load_settings(role="api")
    store = PostgresVerifyStore(settings.database_url)
    provider = build_callback_provider(settings.verify_callback_provider)
    return sweep_due_callbacks(
        store,
        provider,
        auth_mode=settings.auth_mode,
        fallback_seconds=settings.verify_callback_fallback_seconds,
        limit=limit,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trigger due SecureAI Verify callback fallbacks")
    parser.add_argument("--once", action="store_true", help="Process due requests and exit")
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not args.once:
        parser.error("--once is required in this release")
    counts = process_due(limit=args.limit)
    print(f"triggered={counts['triggered']} skipped={counts['skipped']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
