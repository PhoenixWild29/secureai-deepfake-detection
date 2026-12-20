"""Outbound delivery of Verify enroll and approve links.

No SMS or email vendor is required for local use. ``console`` is
``AUTH_MODE=dev`` only: it returns the link in the API body so a clerk can
copy it, and never logs the URL or bearer token.

``email`` delivers the link only to the enrolled contact's inbox — never in
API responses, Slack replies, inbound-email HTTP bodies, or logs.

Transports (``VERIFY_EMAIL_TRANSPORT``):

* ``gmail_api`` — Gmail API over HTTPS (OAuth refresh token). Works on Railway
  Hobby / Free / Trial, where outbound SMTP ports are blocked.
* ``smtp`` — stdlib ``smtplib`` when SMTP is allowed (local relays, Pro plan).
* ``auto`` (default) — prefer Gmail API when OAuth credentials are set, else
  SMTP when ``VERIFY_SMTP_HOST`` is set.

``twilio`` remains a stub (SMS needs a paid number).
"""

from __future__ import annotations

import base64
import json
import logging
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from secureai_shared.verify_identity import parse_single_mailbox

logger = logging.getLogger("secureai.verify.delivery")

SmtpSendFn = Callable[..., None]
GmailSendFn = Callable[..., None]

DEFAULT_GMAIL_TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_GMAIL_API_BASE = "https://gmail.googleapis.com"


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


def build_email_message(
    *,
    from_address: str,
    to: str,
    subject: str,
    body: str,
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = from_address
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    return message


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

    message = build_email_message(
        from_address=from_address,
        to=to,
        subject=subject,
        body=body,
    )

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


def _gmail_raw_rfc822(*, from_address: str, to: str, subject: str, body: str) -> str:
    message = build_email_message(
        from_address=from_address,
        to=to,
        subject=subject,
        body=body,
    )
    raw = message.as_bytes()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def gmail_api_send_message(
    *,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    from_address: str,
    to: str,
    subject: str,
    body: str,
    token_uri: str = DEFAULT_GMAIL_TOKEN_URI,
    api_base: str = DEFAULT_GMAIL_API_BASE,
    urlopen_fn: Callable[..., object] = urlopen,
) -> None:
    """Send one plain-text message via Gmail API over HTTPS.

    Uses an OAuth refresh token for the mailbox in ``VERIFY_EMAIL_FROM``.
    Never logs tokens, the message body, or the approval/enroll link.
    """

    token_payload = urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    token_req = Request(
        token_uri,
        data=token_payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen_fn(token_req, timeout=30) as token_resp:  # noqa: S310
            token_body = token_resp.read()  # type: ignore[attr-defined]
    except HTTPError as exc:
        # Read and discard error body so sockets close; do not log it (may
        # include provider diagnostics). Surface only the HTTP status class.
        try:
            exc.read()
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"Gmail OAuth token refresh failed (HTTP {exc.code})") from exc

    try:
        token_json = json.loads(token_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Gmail OAuth token refresh returned invalid JSON") from exc
    access_token = str(token_json.get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError("Gmail OAuth token refresh returned no access_token")

    raw = _gmail_raw_rfc822(
        from_address=from_address,
        to=to,
        subject=subject,
        body=body,
    )
    send_url = f"{api_base.rstrip('/')}/gmail/v1/users/me/messages/send"
    send_payload = json.dumps({"raw": raw}).encode("utf-8")
    send_req = Request(
        send_url,
        data=send_payload,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen_fn(send_req, timeout=30) as send_resp:  # noqa: S310
            send_resp.read()  # type: ignore[attr-defined]
    except HTTPError as exc:
        try:
            exc.read()
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"Gmail API send failed (HTTP {exc.code})") from exc


def resolve_email_transport(
    transport: str,
    *,
    smtp_host: str = "",
    gmail_client_id: str = "",
    gmail_client_secret: str = "",
    gmail_refresh_token: str = "",
) -> str | None:
    """Return ``gmail_api``, ``smtp``, or ``None`` when nothing is configured."""

    cleaned = (transport or "auto").strip().lower() or "auto"
    gmail_ok = bool(
        gmail_client_id.strip()
        and gmail_client_secret.strip()
        and gmail_refresh_token.strip()
    )
    smtp_ok = bool(smtp_host.strip())
    if cleaned == "gmail_api":
        return "gmail_api"
    if cleaned == "smtp":
        return "smtp"
    if cleaned == "auto":
        if gmail_ok:
            return "gmail_api"
        if smtp_ok:
            return "smtp"
        return None
    raise RuntimeError(
        "VERIFY_EMAIL_TRANSPORT must be 'auto', 'gmail_api', or 'smtp'"
    )


class EmailDeliveryProvider:
    """Email delivery via Gmail API (HTTPS) or SMTP. Link never in DeliveryResult.link."""

    name = "email"

    def __init__(
        self,
        *,
        from_address: str,
        transport: str = "auto",
        smtp_host: str = "",
        smtp_port: int = 587,
        smtp_username: str = "",
        smtp_password: str = "",
        smtp_use_tls: bool = True,
        smtp_use_ssl: bool = False,
        gmail_client_id: str = "",
        gmail_client_secret: str = "",
        gmail_refresh_token: str = "",
        gmail_token_uri: str = DEFAULT_GMAIL_TOKEN_URI,
        gmail_api_base: str = DEFAULT_GMAIL_API_BASE,
        sender: SmtpSendFn | None = None,
        gmail_sender: GmailSendFn | None = None,
    ) -> None:
        self.from_address = from_address
        self.transport = (transport or "auto").strip().lower() or "auto"
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.smtp_username = smtp_username
        self.smtp_password = smtp_password
        self.smtp_use_tls = smtp_use_tls
        self.smtp_use_ssl = smtp_use_ssl
        self.gmail_client_id = gmail_client_id
        self.gmail_client_secret = gmail_client_secret
        self.gmail_refresh_token = gmail_refresh_token
        self.gmail_token_uri = gmail_token_uri or DEFAULT_GMAIL_TOKEN_URI
        self.gmail_api_base = gmail_api_base or DEFAULT_GMAIL_API_BASE
        self._sender = sender or smtp_send_message
        self._gmail_sender = gmail_sender or gmail_api_send_message

    def _resolved_transport(self) -> str | None:
        return resolve_email_transport(
            self.transport,
            smtp_host=self.smtp_host,
            gmail_client_id=self.gmail_client_id,
            gmail_client_secret=self.gmail_client_secret,
            gmail_refresh_token=self.gmail_refresh_token,
        )

    def _gmail_configured(self) -> bool:
        return bool(
            self.from_address
            and self.gmail_client_id
            and self.gmail_client_secret
            and self.gmail_refresh_token
        )

    def _smtp_configured(self) -> bool:
        return bool(self.from_address and self.smtp_host)

    def _configured(self) -> bool:
        resolved = self._resolved_transport()
        if resolved == "gmail_api":
            return self._gmail_configured()
        if resolved == "smtp":
            return self._smtp_configured()
        return False

    def send_link(
        self,
        *,
        to: str | None,
        link: str,
        purpose: str,
        subject: str,
        correlation_id: str | None = None,
    ) -> DeliveryResult:
        resolved = self._resolved_transport()
        logger.info(
            "verify delivery provider=email transport=%s purpose=%s "
            "correlation_id=%s configured=%s",
            resolved or self.transport,
            purpose,
            correlation_id or "(none)",
            self._configured(),
        )
        if not self.from_address:
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail=(
                    "Email delivery is not configured. Set VERIFY_EMAIL_FROM and "
                    "either VERIFY_GMAIL_CLIENT_ID / VERIFY_GMAIL_CLIENT_SECRET / "
                    "VERIFY_GMAIL_REFRESH_TOKEN (HTTPS Gmail API; required on "
                    "Railway Hobby) or VERIFY_SMTP_HOST (SMTP where allowed)."
                ),
            )
        if resolved is None:
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail=(
                    "Email delivery needs VERIFY_GMAIL_* (Gmail API over HTTPS) "
                    "or VERIFY_SMTP_HOST. Railway Hobby blocks outbound SMTP; "
                    "use Gmail API there."
                ),
            )
        if resolved == "gmail_api" and not self._gmail_configured():
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail=(
                    "Gmail API delivery is not configured. Set "
                    "VERIFY_GMAIL_CLIENT_ID, VERIFY_GMAIL_CLIENT_SECRET, and "
                    "VERIFY_GMAIL_REFRESH_TOKEN for the VERIFY_EMAIL_FROM mailbox."
                ),
            )
        if resolved == "smtp" and not self._smtp_configured():
            return DeliveryResult(
                provider=self.name,
                status="not_configured",
                link=None,
                detail=(
                    "Email SMTP is not configured. Set VERIFY_SMTP_HOST "
                    "(and VERIFY_SMTP_USERNAME / VERIFY_SMTP_PASSWORD when the "
                    "relay requires auth). On Railway Hobby use Gmail API "
                    "instead (VERIFY_EMAIL_TRANSPORT=gmail_api)."
                ),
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
            if resolved == "gmail_api":
                self._gmail_sender(
                    client_id=self.gmail_client_id,
                    client_secret=self.gmail_client_secret,
                    refresh_token=self.gmail_refresh_token,
                    from_address=self.from_address,
                    to=mailbox,
                    subject=subject,
                    body=body,
                    token_uri=self.gmail_token_uri,
                    api_base=self.gmail_api_base,
                )
            else:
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
                "verify delivery provider=email transport=%s correlation_id=%s "
                "status=failed error_type=%s",
                resolved,
                correlation_id or "(none)",
                type(exc).__name__,
            )
            transport_label = "Gmail API" if resolved == "gmail_api" else "SMTP"
            return DeliveryResult(
                provider=self.name,
                status="failed",
                link=None,
                detail=f"Email {transport_label} send failed ({type(exc).__name__}).",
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
    email_transport: str = "auto",
    smtp_host: str = "",
    smtp_port: int = 587,
    smtp_username: str = "",
    smtp_password: str = "",
    smtp_use_tls: bool = True,
    smtp_use_ssl: bool = False,
    gmail_client_id: str = "",
    gmail_client_secret: str = "",
    gmail_refresh_token: str = "",
    gmail_token_uri: str = DEFAULT_GMAIL_TOKEN_URI,
    gmail_api_base: str = DEFAULT_GMAIL_API_BASE,
    email_sender: SmtpSendFn | None = None,
    gmail_sender: GmailSendFn | None = None,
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
            transport=email_transport,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            smtp_username=smtp_username,
            smtp_password=smtp_password,
            smtp_use_tls=smtp_use_tls,
            smtp_use_ssl=smtp_use_ssl,
            gmail_client_id=gmail_client_id,
            gmail_client_secret=gmail_client_secret,
            gmail_refresh_token=gmail_refresh_token,
            gmail_token_uri=gmail_token_uri,
            gmail_api_base=gmail_api_base,
            sender=email_sender,
            gmail_sender=gmail_sender,
        )
    raise RuntimeError("VERIFY_DELIVERY_PROVIDER must be 'console', 'twilio', or 'email'")
