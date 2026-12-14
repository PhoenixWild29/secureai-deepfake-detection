"""Slack slash-command and email-intake helpers for SecureAI Verify.

Both paths verify webhook signatures when secrets are configured. Absent
secrets stay stubbed: they refuse outside AUTH_MODE=dev and never log tokens.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

logger = logging.getLogger("secureai.verify.integrations")

_AMOUNT = re.compile(
    r"(?P<amount>\d+(?:\.\d{1,2})?)\s*(?P<currency>[A-Za-z]{3})\s+to\s+(?P<payee>.+?)(?:\s+acct\s*(?P<account>\d{4,}))?$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class IntakeParseResult:
    action_type: str
    amount: str | None
    currency: str | None
    payee: str | None
    vendor: str | None
    account_number: str
    origin: str = "human"


def verify_slack_signature(
    *,
    signing_secret: str,
    timestamp: str,
    body: bytes,
    signature: str,
    now: int | None = None,
    max_age_seconds: int = 60 * 5,
) -> bool:
    """Validate Slack's v0 signing secret (HMAC-SHA256)."""

    if not signing_secret or not signature or not timestamp:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    stamp = int(time.time() if now is None else now)
    if abs(stamp - ts) > max_age_seconds:
        return False
    base = f"v0:{timestamp}:".encode("utf-8") + body
    digest = hmac.new(signing_secret.encode("utf-8"), base, hashlib.sha256).hexdigest()
    expected = f"v0={digest}"
    return hmac.compare_digest(expected, signature.strip())


def verify_email_inbound_signature(
    *,
    webhook_secret: str,
    body: bytes,
    signature: str,
) -> bool:
    """HMAC-SHA256 hex digest of the raw body (generic inbound provider)."""

    if not webhook_secret or not signature:
        return False
    digest = hmac.new(webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    cleaned = signature.strip().lower().removeprefix("sha256=")
    return hmac.compare_digest(digest, cleaned)


def parse_slack_command_text(text: str) -> IntakeParseResult:
    """Parse `/verify pay 12500 USD to ACME acct 12345678901234` style text."""

    cleaned = (text or "").strip()
    if cleaned.lower().startswith("pay "):
        cleaned = cleaned[4:].strip()
    match = _AMOUNT.match(cleaned)
    if match is None:
        raise ValueError(
            "Expected: pay <amount> <currency> to <payee> acct <account_number>"
        )
    account = match.group("account") or "0000111122223333"
    return IntakeParseResult(
        action_type="payment",
        amount=match.group("amount"),
        currency=match.group("currency").upper(),
        payee=match.group("payee").strip(),
        vendor=None,
        account_number=account,
        origin="human",
    )


def parse_inbound_email(
    *,
    subject: str,
    text_body: str,
) -> IntakeParseResult:
    """Parse a simple inbound email into a payment verify request."""

    blob = f"{subject}\n{text_body}".strip()
    # Prefer an explicit line: "verify: pay …"
    for line in blob.splitlines():
        stripped = line.strip()
        lower = stripped.lower()
        if lower.startswith("verify:"):
            return parse_slack_command_text(stripped.split(":", 1)[1].strip())
        if lower.startswith("pay "):
            return parse_slack_command_text(stripped)
    raise ValueError("Inbound email did not contain a recognizable verify payment line")


def parse_slack_form_body(raw: bytes) -> dict[str, str]:
    parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
    return {key: (values[0] if values else "") for key, values in parsed.items()}


def slack_stub_allowed(*, auth_mode: str, signing_secret: str) -> bool:
    """Stub Slack intake is only usable on a private workstation."""

    if signing_secret:
        return True
    return auth_mode == "dev"


def email_stub_allowed(*, auth_mode: str, webhook_secret: str) -> bool:
    if webhook_secret:
        return True
    return auth_mode == "dev"


def intake_log_safe(fields: dict[str, Any]) -> None:
    """Log intake metadata without secrets or full account numbers."""

    safe = {key: value for key, value in fields.items() if key not in {"account_number", "token"}}
    logger.info("verify intake %s", safe)
