"""Sweep pending Verify requests past the passkey window and trigger callbacks.

Usage (API process environment, Postgres + Redis available):

    PYTHONPATH=apps/api python -m app.verify_callback_cli --once

Does not print one-time codes. Console delivery stays AUTH_MODE=dev only.
"""

from __future__ import annotations

import argparse
import logging
from datetime import timedelta

from secureai_shared.settings import load_settings
from secureai_shared.verify_callback import build_callback_provider, mint_callback_code
from secureai_shared.verify_store import (
    CallbackStatus,
    PostgresVerifyStore,
    hash_token,
    utcnow,
)

logger = logging.getLogger("secureai.verify.callback_cli")


def process_due(*, limit: int = 50) -> int:
    settings = load_settings(role="api")
    store = PostgresVerifyStore(settings.database_url)
    provider = build_callback_provider(settings.verify_callback_provider)
    older_than = utcnow() - timedelta(seconds=settings.verify_callback_fallback_seconds)
    due = store.list_callback_due(older_than=older_than, limit=limit)
    triggered = 0
    for row in due:
        if row.callback_status is not CallbackStatus.none:
            continue
        contact = store.get_contact(row.contact_id)
        params = row.action.parameters
        code = mint_callback_code()
        result = provider.place_callback(
            to=None if contact is None else contact.phone,
            amount=params.get("amount") if isinstance(params, dict) else None,
            payee=params.get("payee") or params.get("vendor") if isinstance(params, dict) else None,
            correlation_id=row.id,
            code=code,
            auth_mode=settings.auth_mode,
        )
        if result.status not in {"triggered", "stubbed"}:
            logger.warning("callback skipped id=%s status=%s", row.id, result.status)
            continue
        store.mark_callback_triggered(row.id, provider=result.provider, code_hash=hash_token(code))
        triggered += 1
        logger.info("callback triggered id=%s provider=%s", row.id, result.provider)
    return triggered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trigger due SecureAI Verify callback fallbacks")
    parser.add_argument("--once", action="store_true", help="Process due requests and exit")
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not args.once:
        parser.error("--once is required in this release")
    count = process_due(limit=args.limit)
    print(f"triggered={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
