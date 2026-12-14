"""Slack slash-command and email-intake helpers for SecureAI Verify.

Both paths verify webhook signatures when secrets are configured. Absent
secrets stay stubbed: they refuse outside AUTH_MODE=dev and never log tokens.

When secrets are set, workspace and requester are resolved from server-side
maps (Slack team/user → org/member; email From allow-list → org), never from
caller-supplied org_id / requester / origin fields.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

logger = logging.getLogger("secureai.verify.integrations")

_AMOUNT = re.compile(
    r"(?P<amount>\d+(?:\.\d{1,2})?)\s*(?P<currency>[A-Za-z]{3})\s+to\s+"
    r"(?P<payee>.+?)\s+acct\s*(?P<account>\d{4,})\s*$",
    re.IGNORECASE,
)
_CONTACT = re.compile(r"\bcontact:(?P<contact_id>vct_[A-Za-z0-9]+)\b", re.IGNORECASE)


@dataclass(frozen=True)
class IntakeParseResult:
    action_type: str
    amount: str | None
    currency: str | None
    payee: str | None
    vendor: str | None
    account_number: str
    contact_id: str | None = None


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
    timestamp: str,
    now: int | None = None,
    max_age_seconds: int = 60 * 5,
) -> bool:
    """HMAC-SHA256 of ``{timestamp}\\n`` + raw body (generic inbound provider)."""

    if not webhook_secret or not signature or not timestamp:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    stamp = int(time.time() if now is None else now)
    if abs(stamp - ts) > max_age_seconds:
        return False
    material = f"{timestamp}\n".encode("utf-8") + body
    digest = hmac.new(webhook_secret.encode("utf-8"), material, hashlib.sha256).hexdigest()
    cleaned = signature.strip().lower().removeprefix("sha256=")
    return hmac.compare_digest(digest, cleaned)


def parse_slack_command_text(text: str) -> IntakeParseResult:
    """Parse `/verify pay 12500 USD to ACME acct 12345678901234 contact:vct_…`."""

    cleaned = (text or "").strip()
    contact_id: str | None = None
    contact_match = _CONTACT.search(cleaned)
    if contact_match is not None:
        contact_id = contact_match.group("contact_id")
        cleaned = (_CONTACT.sub("", cleaned)).strip()
    if cleaned.lower().startswith("pay "):
        cleaned = cleaned[4:].strip()
    match = _AMOUNT.match(cleaned)
    if match is None:
        raise ValueError(
            "Expected: pay <amount> <currency> to <payee> acct <account_number> "
            "[contact:vct_…]"
        )
    account = match.group("account")
    if not account or len(account) < 4:
        raise ValueError("acct <account_number> is required")
    return IntakeParseResult(
        action_type="payment",
        amount=match.group("amount"),
        currency=match.group("currency").upper(),
        payee=match.group("payee").strip(),
        vendor=None,
        account_number=account,
        contact_id=contact_id,
    )


def parse_inbound_email(
    *,
    subject: str,
    text_body: str,
) -> IntakeParseResult:
    """Parse a simple inbound email into a payment verify request."""

    blob = f"{subject}\n{text_body}".strip()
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


def parse_slack_user_member_map(raw: str) -> dict[str, str]:
    """Parse ``SLACK_USER_MEMBER_MAP`` JSON object ``{slack_user_id: clerk_subject}``."""

    cleaned = (raw or "").strip()
    if not cleaned:
        return {}
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise RuntimeError("SLACK_USER_MEMBER_MAP must be a JSON object")
    out: dict[str, str] = {}
    for key, value in data.items():
        kid = str(key).strip()
        vid = str(value).strip()
        if kid and vid:
            out[kid] = vid
    return out


def parse_email_allowed_from(raw: str) -> frozenset[str]:
    parts = [part.strip().lower() for part in (raw or "").split(",") if part.strip()]
    return frozenset(parts)


def slack_stub_allowed(*, auth_mode: str, signing_secret: str) -> bool:
    if signing_secret:
        return True
    return auth_mode == "dev"


def email_stub_allowed(*, auth_mode: str, webhook_secret: str) -> bool:
    if webhook_secret:
        return True
    return auth_mode == "dev"


def intake_idempotency_key(*, channel: str, token: str) -> str:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"verify:intake:{channel}:{digest}"


def intake_log_safe(fields: dict[str, Any]) -> None:
    """Log intake metadata without secrets or full account numbers."""

    safe = {
        key: value
        for key, value in fields.items()
        if key not in {"account_number", "token", "signature", "signing_secret"}
    }
    logger.info("verify intake %s", safe)
