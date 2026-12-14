"""Outbound delivery of Verify enroll and approve links.

No SMS or email vendor is required for local use. ``console`` is
``AUTH_MODE=dev`` only: it returns the link in the API body so a clerk can
copy it, and never logs the URL or bearer token. Twilio and email are stubs
behind env vars for a later PR; they never echo the link in API responses.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("secureai.verify.delivery")


@dataclass(frozen=True)
class DeliveryResult:
    provider: str
    status: str
    link: str | None
    detail: str | None = None


class DeliveryProvider(Protocol):
    name: str

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
        correlation_id: str | None = None,
    ) -> DeliveryResult: ...


class ConsoleDeliveryProvider:
    """Dev provider. Returns the link to the caller; logs only a correlation id."""

    name = "console"

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
        correlation_id: str | None = None,
    ) -> DeliveryResult:
        del to, subject
        logger.info(
            "verify delivery provider=console purpose=%s correlation_id=%s",
            purpose,
            correlation_id or "(none)",
        )
        print(
            f"[secureai-verify] {purpose} correlation_id={correlation_id or '(none)'}",
            flush=True,
        )
        return DeliveryResult(
            provider=self.name,
            status="logged",
            link=link,
            detail="Copy the link from the API response (dev console delivery only).",
        )


class TwilioDeliveryProvider:
    """Stub. Set VERIFY_TWILIO_* in a later release; this PR does not send SMS."""

    name = "twilio"

    def __init__(self, *, account_sid: str, auth_token: str, from_number: str) -> None:
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.from_number = from_number

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
        correlation_id: str | None = None,
    ) -> DeliveryResult:
        del link, purpose, subject
        logger.info(
            "verify delivery provider=twilio correlation_id=%s configured=%s",
            correlation_id or "(none)",
            bool(self.account_sid and self.auth_token and self.from_number),
        )
        if not (self.account_sid and self.auth_token and self.from_number):
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail="Twilio is not configured. Set VERIFY_TWILIO_ACCOUNT_SID, "
                "VERIFY_TWILIO_AUTH_TOKEN, and VERIFY_TWILIO_FROM_NUMBER.",
            )
        return DeliveryResult(
            provider=self.name,
            status="stubbed",
            link=None,
            detail=f"Twilio SMS to {to or '(missing phone)'} is not implemented in this PR.",
        )


class EmailDeliveryProvider:
    """Stub. Set VERIFY_SMTP_* or a vendor key later; this PR does not send mail."""

    name = "email"

    def __init__(self, *, from_address: str) -> None:
        self.from_address = from_address

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
        correlation_id: str | None = None,
    ) -> DeliveryResult:
        del link, purpose, subject
        logger.info(
            "verify delivery provider=email correlation_id=%s configured=%s",
            correlation_id or "(none)",
            bool(self.from_address),
        )
        if not self.from_address:
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail="Email delivery is not configured. Set VERIFY_EMAIL_FROM.",
            )
        return DeliveryResult(
            provider=self.name,
            status="stubbed",
            link=None,
            detail=(
                f"Email to {to or '(missing address)'} from {self.from_address} "
                "is not implemented in this PR."
            ),
        )


def build_delivery_provider(
    name: str,
    *,
    twilio_account_sid: str = "",
    twilio_auth_token: str = "",
    twilio_from_number: str = "",
    email_from: str = "",
) -> DeliveryProvider:
    cleaned = (name or "console").strip().lower() or "console"
    if cleaned == "console":
        return ConsoleDeliveryProvider()
    if cleaned == "twilio":
        return TwilioDeliveryProvider(
            account_sid=twilio_account_sid,
            auth_token=twilio_auth_token,
            from_number=twilio_from_number,
        )
    if cleaned == "email":
        return EmailDeliveryProvider(from_address=email_from)
    raise RuntimeError("VERIFY_DELIVERY_PROVIDER must be 'console', 'twilio', or 'email'")
