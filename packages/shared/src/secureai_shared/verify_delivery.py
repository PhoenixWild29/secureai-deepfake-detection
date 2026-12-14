"""Outbound delivery of Verify enroll and approve links.

No SMS or email vendor is required for local use. ``console`` logs the link
and returns it in API responses so a clerk can copy it. Twilio and email are
stubs behind env vars for a later PR.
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
    link: str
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
    ) -> DeliveryResult: ...


class ConsoleDeliveryProvider:
    """Dev provider. Logs the link and echoes it to the caller."""

    name = "console"

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
    ) -> DeliveryResult:
        destination = to or "(no destination)"
        logger.info(
            "verify delivery provider=console purpose=%s to=%s subject=%s link=%s",
            purpose,
            destination,
            subject,
            link,
        )
        print(
            f"[secureai-verify] {purpose} for {destination}: {link}",
            flush=True,
        )
        return DeliveryResult(
            provider=self.name,
            status="logged",
            link=link,
            detail="Copy the link from the API response or the API process log.",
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
    ) -> DeliveryResult:
        del purpose, subject
        if not (self.account_sid and self.auth_token and self.from_number):
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=link,
                detail="Twilio is not configured. Set VERIFY_TWILIO_ACCOUNT_SID, "
                "VERIFY_TWILIO_AUTH_TOKEN, and VERIFY_TWILIO_FROM_NUMBER.",
            )
        return DeliveryResult(
            provider=self.name,
            status="stubbed",
            link=link,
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
    ) -> DeliveryResult:
        del purpose
        if not self.from_address:
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=link,
                detail="Email delivery is not configured. Set VERIFY_EMAIL_FROM.",
            )
        return DeliveryResult(
            provider=self.name,
            status="stubbed",
            link=link,
            detail=(
                f"Email to {to or '(missing address)'} from {self.from_address} "
                f"({subject}) is not implemented in this PR."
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
