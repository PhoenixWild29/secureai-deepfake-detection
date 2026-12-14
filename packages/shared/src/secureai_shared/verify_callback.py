"""Callback fallback after a passkey approval window expires.

Providers place an automated call that reads amount and payee and asks for a
one-time code. This slice ships console (AUTH_MODE=dev only) and a stub that
never dials. No Twilio credentials are required or logged.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from secureai_shared.verify_store import (
    CallbackStatus,
    hash_token,
    utcnow,
)

logger = logging.getLogger("secureai.verify.callback")


@dataclass(frozen=True)
class CallbackResult:
    provider: str
    status: str
    detail: str | None = None
    # Dev console only. Never populate on production/stub paths.
    code: str | None = None


class CallbackProvider(Protocol):
    name: str

    def place_callback(
        self,
        *,
        to: str | None,
        amount: str | None,
        payee: str | None,
        correlation_id: str,
        code: str,
        auth_mode: str,
    ) -> CallbackResult: ...


class ConsoleCallbackProvider:
    """Dev-only console delivery of the one-time code.

    Logs a correlation id only. The code is returned to the API caller in
    ``AUTH_MODE=dev`` so local tests can complete the fallback without SMS.
    """

    name = "console"

    def place_callback(
        self,
        *,
        to: str | None,
        amount: str | None,
        payee: str | None,
        correlation_id: str,
        code: str,
        auth_mode: str,
    ) -> CallbackResult:
        del to, amount, payee
        if auth_mode != "dev":
            logger.error(
                "verify callback provider=console refused outside AUTH_MODE=dev correlation_id=%s",
                correlation_id,
            )
            return CallbackResult(
                provider=self.name,
                status="refused",
                detail="Console callback is only allowed when AUTH_MODE=dev",
                code=None,
            )
        logger.info(
            "verify callback provider=console correlation_id=%s",
            correlation_id,
        )
        print(
            f"[secureai-verify-callback] correlation_id={correlation_id}",
            flush=True,
        )
        return CallbackResult(
            provider=self.name,
            status="triggered",
            detail="Dev console callback. Use the returned code locally; it is never logged.",
            code=code,
        )


class StubCallbackProvider:
    """Non-dialing stub for clerk / production until a real voice provider ships."""

    name = "stub"

    def place_callback(
        self,
        *,
        to: str | None,
        amount: str | None,
        payee: str | None,
        correlation_id: str,
        code: str,
        auth_mode: str,
    ) -> CallbackResult:
        del to, amount, payee, code, auth_mode
        logger.info(
            "verify callback provider=stub correlation_id=%s",
            correlation_id,
        )
        return CallbackResult(
            provider=self.name,
            status="stubbed",
            detail="Voice callback is not configured. Set VERIFY_CALLBACK_PROVIDER=console in AUTH_MODE=dev.",
            code=None,
        )


def mint_callback_code(*, digits: int = 6) -> str:
    upper = 10**digits
    return f"{secrets.randbelow(upper):0{digits}d}"


def build_callback_provider(name: str) -> CallbackProvider:
    cleaned = (name or "stub").strip().lower() or "stub"
    if cleaned == "console":
        return ConsoleCallbackProvider()
    if cleaned == "stub":
        return StubCallbackProvider()
    raise RuntimeError("VERIFY_CALLBACK_PROVIDER must be 'console' or 'stub'")


def sweep_due_callbacks(
    store: object,
    provider: CallbackProvider,
    *,
    auth_mode: str,
    fallback_seconds: int,
    limit: int = 50,
) -> dict[str, int]:
    """Arm due callback fallbacks for the worker / cron entry.

    Stub providers mark the request ``skipped`` and never store a code.
    Console (and future production) providers mark ``triggered`` with a hash.
    """

    older_than = utcnow() - timedelta(seconds=fallback_seconds)
    due = store.list_callback_due(older_than=older_than, limit=limit)  # type: ignore[attr-defined]
    counts = {"triggered": 0, "skipped": 0}
    for row in due:
        if row.callback_status not in {CallbackStatus.none, CallbackStatus.failed}:
            continue
        contact = store.get_contact(row.contact_id)  # type: ignore[attr-defined]
        params = row.action.parameters
        code = mint_callback_code()
        result = provider.place_callback(
            to=None if contact is None else contact.phone,
            amount=params.get("amount") if isinstance(params, dict) else None,
            payee=params.get("payee") or params.get("vendor") if isinstance(params, dict) else None,
            correlation_id=row.id,
            code=code,
            auth_mode=auth_mode,
        )
        if result.status == "stubbed":
            store.mark_callback_skipped(row.id, provider=result.provider)  # type: ignore[attr-defined]
            counts["skipped"] += 1
            logger.info("callback skipped id=%s provider=%s", row.id, result.provider)
            continue
        if result.status != "triggered":
            logger.warning("callback not placed id=%s status=%s", row.id, result.status)
            continue
        store.mark_callback_triggered(  # type: ignore[attr-defined]
            row.id, provider=result.provider, code_hash=hash_token(code)
        )
        counts["triggered"] += 1
        logger.info("callback triggered id=%s provider=%s", row.id, result.provider)
    return counts
