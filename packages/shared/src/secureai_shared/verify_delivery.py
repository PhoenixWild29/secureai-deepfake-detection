"""Outbound delivery of Verify enroll and approve links.

No SMS or email vendor is required for local use. ``console`` is
``AUTH_MODE=dev`` only: it returns the link in the API body so a clerk can
copy it, and never logs the URL or bearer token.

``email`` sends via SMTP (stdlib ``smtplib``) when ``VERIFY_SMTP_*`` is set.
The link goes only to the enrolled contact's inbox — never in API responses,
Slack replies, inbound-email HTTP bodies, or logs. SMTP needs credentials from
a free-tier or self-hosted relay (for example Resend, Brevo, or Gmail app
password); this module does not purchase or dial anything. ``twilio`` remains
a stub (SMS needs a paid number).
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from secureai_shared.verify_identity import parse_single_mailbox

logger = logging.getLogger("secureai.verify.delivery")

SmtpSendFn = Callable[..., None]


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
    """Stub. Twilio SMS needs a paid From number; this provider never sends."""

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
            detail=f"Twilio SMS to {to or '(missing phone)'} is not implemented "
            "(requires a paid Twilio number).",
        )


def smtp_send_message(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    use_tls: bool,
    use_ssl: bool,
    from_address: str,
    to: str,
    subject: str,
    body: str,
) -> None:
    """Deliver one plain-text message over SMTP. Never logs credentials or the body."""

    message = EmailMessage()
    message["From"] = from_address
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)

    if use_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, timeout=30, context=context) as smtp:
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
        return

    with smtplib.SMTP(host, port, timeout=30) as smtp:
        if use_tls:
            context = ssl.create_default_context()
            smtp.starttls(context=context)
        if username:
            smtp.login(username, password)
        smtp.send_message(message)


class EmailDeliveryProvider:
    """SMTP email delivery. Link is never returned in DeliveryResult.link."""

    name = "email"

    def __init__(
        self,
        *,
        from_address: str,
        smtp_host: str = "",
        smtp_port: int = 587,
        smtp_username: str = "",
        smtp_password: str = "",
        smtp_use_tls: bool = True,
        smtp_use_ssl: bool = False,
        sender: SmtpSendFn | None = None,
    ) -> None:
        self.from_address = from_address
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.smtp_username = smtp_username
        self.smtp_password = smtp_password
        self.smtp_use_tls = smtp_use_tls
        self.smtp_use_ssl = smtp_use_ssl
        self._sender = sender or smtp_send_message

    def _configured(self) -> bool:
        return bool(self.from_address and self.smtp_host)

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
        correlation_id: str | None = None,
    ) -> DeliveryResult:
        logger.info(
            "verify delivery provider=email purpose=%s correlation_id=%s configured=%s",
            purpose,
            correlation_id or "(none)",
            self._configured(),
        )
        if not self.from_address:
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail="Email delivery is not configured. Set VERIFY_EMAIL_FROM "
                "and VERIFY_SMTP_HOST (plus SMTP credentials for your relay).",
            )
        if not self.smtp_host:
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail="Email SMTP is not configured. Set VERIFY_SMTP_HOST "
                "(and VERIFY_SMTP_USERNAME / VERIFY_SMTP_PASSWORD when the relay "
                "requires auth). Free-tier SMTP relays such as Resend or Brevo "
                "work; no paid Twilio number is required.",
            )
        mailbox = parse_single_mailbox(to) if to else None
        if mailbox is None:
            return DeliveryResult(
                provider=self.name,
                status="failed",
                link=None,
                detail="Email delivery needs a single contact email address.",
            )

        purpose_label = "enroll your SecureAI Verify passkey" if purpose == "enroll" else (
            "approve a SecureAI Verify request"
        )
        body = (
            f"SecureAI Verify: please {purpose_label}.\n\n"
            f"Open this single-use link on a device you control:\n{link}\n\n"
            "If you did not expect this message, ignore it.\n"
        )
        try:
            self._sender(
                host=self.smtp_host,
                port=self.smtp_port,
                username=self.smtp_username,
                password=self.smtp_password,
                use_tls=self.smtp_use_tls,
                use_ssl=self.smtp_use_ssl,
                from_address=self.from_address,
                to=mailbox,
                subject=subject,
                body=body,
            )
        except Exception as exc:  # noqa: BLE001 — surface as delivery failure
            logger.warning(
                "verify delivery provider=email correlation_id=%s status=failed "
                "error_type=%s",
                correlation_id or "(none)",
                type(exc).__name__,
            )
            return DeliveryResult(
                provider=self.name,
                status="failed",
                link=None,
                detail=f"Email SMTP send failed ({type(exc).__name__}).",
            )
        return DeliveryResult(
            provider=self.name,
            status="sent",
            link=None,
            detail="Enrollment or approval link emailed to the enrolled contact.",
        )


def build_delivery_provider(
    name: str,
    *,
    twilio_account_sid: str = "",
    twilio_auth_token: str = "",
    twilio_from_number: str = "",
    email_from: str = "",
    smtp_host: str = "",
    smtp_port: int = 587,
    smtp_username: str = "",
    smtp_password: str = "",
    smtp_use_tls: bool = True,
    smtp_use_ssl: bool = False,
    email_sender: SmtpSendFn | None = None,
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
        return EmailDeliveryProvider(
            from_address=email_from,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            smtp_username=smtp_username,
            smtp_password=smtp_password,
            smtp_use_tls=smtp_use_tls,
            smtp_use_ssl=smtp_use_ssl,
            sender=email_sender,
        )
    raise RuntimeError("VERIFY_DELIVERY_PROVIDER must be 'console', 'twilio', or 'email'")
