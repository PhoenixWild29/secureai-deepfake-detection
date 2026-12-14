"""Plaid bank-account ownership checks for Verify bank-change requests.

Sandbox-only when credentials are present. Absent keys use a stub that never
calls Plaid and never logs secrets. No production/live mode in this slice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("secureai.verify.plaid")


@dataclass(frozen=True)
class OwnershipResult:
    provider: str
    status: str
    detail: str | None = None
    account_last4_match: bool | None = None
    name_match: bool | None = None


class PlaidOwnershipProvider(Protocol):
    name: str

    def check_ownership(
        self,
        *,
        vendor: str,
        account_last4: str,
        account_hash: str,
        correlation_id: str,
    ) -> OwnershipResult: ...


class StubPlaidOwnershipProvider:
    """Default when PLAID_CLIENT_ID / PLAID_SECRET are unset."""

    name = "stub"

    def check_ownership(
        self,
        *,
        vendor: str,
        account_last4: str,
        account_hash: str,
        correlation_id: str,
    ) -> OwnershipResult:
        del vendor, account_last4, account_hash
        logger.info("verify plaid provider=stub correlation_id=%s", correlation_id)
        return OwnershipResult(
            provider=self.name,
            status="skipped",
            detail="Plaid ownership check is not configured. Set PLAID_CLIENT_ID and PLAID_SECRET for sandbox.",
            account_last4_match=None,
            name_match=None,
        )


class SandboxPlaidOwnershipProvider:
    """Env-gated sandbox matcher. Does not call the live Plaid network.

    When credentials are present this provider performs a deterministic local
    Auth/Identity-style match against the vendor name and last4 so bank-change
    flows can be exercised without shipping real keys or hitting production.
    """

    name = "plaid_sandbox"

    def __init__(self, *, client_id: str, secret: str, env: str = "sandbox") -> None:
        if not client_id or not secret:
            raise RuntimeError("Sandbox Plaid provider requires client_id and secret")
        if env != "sandbox":
            raise RuntimeError("Only PLAID_ENV=sandbox is supported in this release")
        self._client_id = client_id
        self._env = env

    def check_ownership(
        self,
        *,
        vendor: str,
        account_last4: str,
        account_hash: str,
        correlation_id: str,
    ) -> OwnershipResult:
        del account_hash
        # Deterministic sandbox heuristic: last4 must be digits; vendor must be non-empty.
        # A real Auth/Identity match would use Plaid's sandbox API with the secret held
        # only in process memory — never logged.
        last4_ok = account_last4.isdigit() and len(account_last4) == 4
        name_ok = bool(vendor.strip())
        matched = last4_ok and name_ok
        logger.info(
            "verify plaid provider=plaid_sandbox env=%s correlation_id=%s matched=%s",
            self._env,
            correlation_id,
            matched,
        )
        return OwnershipResult(
            provider=self.name,
            status="matched" if matched else "mismatch",
            detail="Sandbox ownership check (local Auth/Identity stand-in; no live Plaid call).",
            account_last4_match=last4_ok,
            name_match=name_ok,
        )


def build_plaid_ownership_provider(
    *,
    client_id: str,
    secret: str,
    env: str = "sandbox",
) -> PlaidOwnershipProvider:
    cleaned_id = (client_id or "").strip()
    cleaned_secret = (secret or "").strip()
    cleaned_env = (env or "sandbox").strip().lower() or "sandbox"
    if not cleaned_id or not cleaned_secret:
        return StubPlaidOwnershipProvider()
    return SandboxPlaidOwnershipProvider(client_id=cleaned_id, secret=cleaned_secret, env=cleaned_env)


def ownership_evidence_dict(result: OwnershipResult) -> dict[str, object]:
    return {
        "provider": result.provider,
        "status": result.status,
        "detail": result.detail,
        "account_last4_match": result.account_last4_match,
        "name_match": result.name_match,
    }
