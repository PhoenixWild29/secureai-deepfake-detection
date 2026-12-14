"""Plaid bank-account ownership checks for Verify bank-change requests.

Sandbox stand-in is AUTH_MODE=dev only and never claims a real Auth/Identity
match. Absent keys use a stub that returns ``skipped``. No live Plaid calls
and no secrets logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("secureai.verify.plaid")

# Statuses that may appear on evidence. ``simulated`` is never a real match.
OWNERSHIP_OK_STATUSES = frozenset({"matched", "simulated", "override"})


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
    """Default when PLAID_CLIENT_ID / PLAID_SECRET are unset (or outside AUTH_MODE=dev)."""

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
            detail=(
                "Plaid ownership check is not configured. Set PLAID_CLIENT_ID and "
                "PLAID_SECRET with AUTH_MODE=dev for simulated sandbox checks, or "
                "pass plaid_override=true (recorded on the receipt)."
            ),
            account_last4_match=None,
            name_match=None,
        )


class SandboxPlaidOwnershipProvider:
    """Dev-only local stand-in. Labels results ``simulated``, never ``matched``.

    A real ``matched`` status requires a live Plaid Auth/Identity owner-name
    comparison against the payee/vendor. This class never performs that.
    """

    name = "plaid_sandbox"
    _ALLOWED = frozenset({"sandbox", "development"})

    def __init__(self, *, client_id: str, secret: str, env: str = "sandbox") -> None:
        if not client_id or not secret:
            raise RuntimeError("Sandbox Plaid provider requires client_id and secret")
        cleaned = (env or "sandbox").strip().lower() or "sandbox"
        if cleaned not in self._ALLOWED:
            raise RuntimeError(
                "SandboxPlaidOwnershipProvider only runs with PLAID_ENV=sandbox or "
                "development; production needs a live Plaid provider"
            )
        self._env = cleaned

    def check_ownership(
        self,
        *,
        vendor: str,
        account_last4: str,
        account_hash: str,
        correlation_id: str,
    ) -> OwnershipResult:
        del account_hash
        last4_ok = account_last4.isdigit() and len(account_last4) == 4
        name_ok = bool(vendor.strip())
        ok = last4_ok and name_ok
        logger.info(
            "verify plaid provider=plaid_sandbox env=%s correlation_id=%s simulated_ok=%s",
            self._env,
            correlation_id,
            ok,
        )
        return OwnershipResult(
            provider=self.name,
            status="simulated" if ok else "mismatch",
            detail=(
                "Sandbox/development stand-in only (AUTH_MODE=dev). Not a live Plaid "
                "Auth/Identity owner-name match; signed evidence uses simulated, "
                "never matched."
            ),
            account_last4_match=last4_ok,
            name_match=name_ok,
        )


def build_plaid_ownership_provider(
    *,
    client_id: str,
    secret: str,
    env: str = "sandbox",
    auth_mode: str = "clerk",
) -> PlaidOwnershipProvider:
    cleaned_id = (client_id or "").strip()
    cleaned_secret = (secret or "").strip()
    cleaned_env = (env or "sandbox").strip().lower() or "sandbox"
    if not cleaned_id or not cleaned_secret:
        return StubPlaidOwnershipProvider()
    # Live Auth/Identity is not shipped. production (or clerk mode) stays on the
    # stub so a local heuristic can never appear as ``matched`` on a receipt.
    if auth_mode != "dev" or cleaned_env == "production":
        logger.warning(
            "Plaid keys present but live ownership is not enabled "
            "(auth_mode=%s plaid_env=%s); using stub",
            auth_mode,
            cleaned_env,
        )
        return StubPlaidOwnershipProvider()
    return SandboxPlaidOwnershipProvider(
        client_id=cleaned_id, secret=cleaned_secret, env=cleaned_env
    )


def ownership_allows_create(status: str, *, override: bool) -> bool:
    if status in {"matched", "simulated"}:
        return True
    return override and status in {"skipped", "mismatch"}


def ownership_evidence_dict(result: OwnershipResult) -> dict[str, object]:
    return {
        "provider": result.provider,
        "status": result.status,
        "detail": result.detail,
        "account_last4_match": result.account_last4_match,
        "name_match": result.name_match,
    }
