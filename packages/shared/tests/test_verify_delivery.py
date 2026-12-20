"""Unit tests for Verify delivery providers (Gmail API, SMTP, stubs)."""

from __future__ import annotations

import base64
import io
import json
import logging
from email import message_from_bytes
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from secureai_shared.verify_delivery import (
    ConsoleDeliveryProvider,
    EmailDeliveryProvider,
    TwilioDeliveryProvider,
    build_delivery_provider,
    gmail_api_send_message,
    resolve_email_transport,
)


class RecordingSender:
    def __init__(self, *, fail: Exception | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail = fail

    def __call__(self, **kwargs: object) -> None:
        self.calls.append(dict(kwargs))
        if self.fail is not None:
            raise self.fail


class FakeUrlOpen:
    """Minimal urlopen stand-in for Gmail OAuth + send HTTP calls."""

    def __init__(
        self,
        *,
        token_status: int = 200,
        send_status: int = 200,
        access_token: str = "ya29.test-access",
        token_body: bytes | None = None,
    ) -> None:
        self.token_status = token_status
        self.send_status = send_status
        self.access_token = access_token
        self.token_body = token_body
        self.requests: list[Request] = []

    def __call__(self, req: Request, timeout: float = 30):  # noqa: ANN204
        del timeout
        self.requests.append(req)
        url = req.full_url
        if "oauth2.googleapis.com" in url or "token" in url:
            if self.token_status != 200:
                raise HTTPError(
                    url,
                    self.token_status,
                    "token error",
                    hdrs=None,  # type: ignore[arg-type]
                    fp=io.BytesIO(b'{"error":"invalid_grant"}'),
                )
            body = self.token_body
            if body is None:
                body = json.dumps({"access_token": self.access_token}).encode("utf-8")
            return io.BytesIO(body)
        if self.send_status != 200:
            raise HTTPError(
                url,
                self.send_status,
                "send error",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b'{"error":{"code":403}}'),
            )
        return io.BytesIO(b'{"id":"msg_1"}')


def test_console_returns_link_without_logging_it(caplog: pytest.LogCaptureFixture) -> None:
    provider = ConsoleDeliveryProvider()
    with caplog.at_level(logging.INFO, logger="secureai.verify.delivery"):
        result = provider.send_link(
            to="cfo@example.com",
            link="http://localhost:3000/enroll/secret-token",
            purpose="enroll",
            subject="Enroll",
            correlation_id="vct_1",
        )
    assert result.status == "logged"
    assert result.link == "http://localhost:3000/enroll/secret-token"
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "secret-token" not in joined
    assert "/enroll/" not in joined


def test_email_not_configured_without_from_or_transport() -> None:
    missing_from = EmailDeliveryProvider(from_address="")
    result = missing_from.send_link(
        to="cfo@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
        correlation_id="vrf_1",
    )
    assert result.status == "not_configured"
    assert result.link is None

    missing_transport = EmailDeliveryProvider(from_address="verify@example.com")
    result = missing_transport.send_link(
        to="cfo@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
        correlation_id="vrf_1",
    )
    assert result.status == "not_configured"
    assert result.link is None
    assert "VERIFY_GMAIL_" in (result.detail or "") or "VERIFY_SMTP_HOST" in (
        result.detail or ""
    )


def test_email_smtp_send_uses_fake_sender_and_omits_link_from_result_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sender = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
        transport="smtp",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_username="user",
        smtp_password="secret-pass",
        sender=sender,
    )
    link = "http://localhost:3000/enroll/enroll-secret-abc"
    with caplog.at_level(logging.INFO, logger="secureai.verify.delivery"):
        result = provider.send_link(
            to="approver@example.com",
            link=link,
            purpose="enroll",
            subject="Enroll your passkey",
            correlation_id="vct_99",
        )
    assert result.status == "sent"
    assert result.link is None
    assert len(sender.calls) == 1
    call = sender.calls[0]
    assert call["to"] == "approver@example.com"
    assert call["from_address"] == "verify@example.com"
    assert call["host"] == "smtp.example.com"
    assert link in str(call["body"])
    assert "enroll-secret-abc" in str(call["body"])
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "enroll-secret-abc" not in joined
    assert "/enroll/" not in joined
    assert "secret-pass" not in joined


def test_email_smtp_failure_returns_failed_without_link(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sender = RecordingSender(fail=OSError("smtp blocked"))
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
        transport="smtp",
        smtp_host="smtp.example.com",
        sender=sender,
    )
    with caplog.at_level(logging.WARNING, logger="secureai.verify.delivery"):
        result = provider.send_link(
            to="approver@example.com",
            link="http://localhost:3000/v/approve-secret",
            purpose="approve",
            subject="Approve payment",
            correlation_id="vrf_fail",
        )
    assert result.status == "failed"
    assert result.link is None
    assert "OSError" in (result.detail or "")
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "approve-secret" not in joined
    assert "/v/" not in joined
    assert "error_type=OSError" in joined


def test_email_gmail_api_send_uses_fake_sender_and_omits_link_from_result_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gmail = RecordingSender()
    smtp = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="hello@secureai.dev",
        transport="gmail_api",
        gmail_client_id="client-id",
        gmail_client_secret="client-secret",
        gmail_refresh_token="refresh-secret",
        smtp_host="smtp.gmail.com",
        sender=smtp,
        gmail_sender=gmail,
    )
    link = "http://localhost:3000/enroll/enroll-secret-gmail"
    with caplog.at_level(logging.INFO, logger="secureai.verify.delivery"):
        result = provider.send_link(
            to="approver@example.com",
            link=link,
            purpose="enroll",
            subject="Enroll your passkey",
            correlation_id="vct_gmail",
        )
    assert result.status == "sent"
    assert result.link is None
    assert smtp.calls == []
    assert len(gmail.calls) == 1
    call = gmail.calls[0]
    assert call["to"] == "approver@example.com"
    assert call["from_address"] == "hello@secureai.dev"
    assert call["client_id"] == "client-id"
    assert link in str(call["body"])
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "enroll-secret-gmail" not in joined
    assert "/enroll/" not in joined
    assert "refresh-secret" not in joined
    assert "client-secret" not in joined
    assert "transport=gmail_api" in joined


def test_email_gmail_api_failure_returns_failed_without_link(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gmail = RecordingSender(fail=RuntimeError("Gmail API send failed (HTTP 403)"))
    provider = EmailDeliveryProvider(
        from_address="hello@secureai.dev",
        transport="gmail_api",
        gmail_client_id="client-id",
        gmail_client_secret="client-secret",
        gmail_refresh_token="refresh-secret",
        gmail_sender=gmail,
    )
    with caplog.at_level(logging.WARNING, logger="secureai.verify.delivery"):
        result = provider.send_link(
            to="approver@example.com",
            link="http://localhost:3000/v/approve-secret-gmail",
            purpose="approve",
            subject="Approve payment",
            correlation_id="vrf_gmail_fail",
        )
    assert result.status == "failed"
    assert result.link is None
    assert "Gmail API" in (result.detail or "")
    assert "RuntimeError" in (result.detail or "")
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "approve-secret-gmail" not in joined
    assert "/v/" not in joined
    assert "refresh-secret" not in joined
    assert "error_type=RuntimeError" in joined


def test_email_auto_prefers_gmail_api_over_smtp() -> None:
    gmail = RecordingSender()
    smtp = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="hello@secureai.dev",
        transport="auto",
        smtp_host="smtp.gmail.com",
        gmail_client_id="client-id",
        gmail_client_secret="client-secret",
        gmail_refresh_token="refresh-secret",
        sender=smtp,
        gmail_sender=gmail,
    )
    result = provider.send_link(
        to="approver@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
    )
    assert result.status == "sent"
    assert len(gmail.calls) == 1
    assert smtp.calls == []


def test_email_gmail_api_not_configured_when_transport_forced() -> None:
    provider = EmailDeliveryProvider(
        from_address="hello@secureai.dev",
        transport="gmail_api",
        smtp_host="smtp.gmail.com",
    )
    result = provider.send_link(
        to="approver@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
    )
    assert result.status == "not_configured"
    assert result.link is None
    assert "VERIFY_GMAIL_CLIENT_ID" in (result.detail or "")


def test_gmail_api_send_message_http_flow_encodes_rfc822_without_logging_secrets() -> None:
    fake = FakeUrlOpen()
    gmail_api_send_message(
        client_id="cid",
        client_secret="csecret",
        refresh_token="rtoken",
        from_address="hello@secureai.dev",
        to="approver@example.com",
        subject="Enroll your passkey",
        body="Open: http://localhost:3000/enroll/secret-raw-token\n",
        urlopen_fn=fake,
    )
    assert len(fake.requests) == 2
    token_req, send_req = fake.requests
    token_body = token_req.data.decode("utf-8")  # type: ignore[union-attr]
    assert "grant_type=refresh_token" in token_body
    assert "client_secret=csecret" in token_body
    assert "refresh_token=rtoken" in token_body
    assert send_req.get_header("Authorization") == "Bearer ya29.test-access"
    payload = json.loads(send_req.data.decode("utf-8"))  # type: ignore[union-attr]
    raw_b64 = payload["raw"]
    padding = "=" * (-len(raw_b64) % 4)
    raw_bytes = base64.urlsafe_b64decode(raw_b64 + padding)
    parsed = message_from_bytes(raw_bytes)
    assert parsed["From"] == "hello@secureai.dev"
    assert parsed["To"] == "approver@example.com"
    payload = parsed.get_payload(decode=True)
    assert payload is not None
    assert b"secret-raw-token" in payload


def test_gmail_api_send_message_token_http_error() -> None:
    fake = FakeUrlOpen(token_status=400)
    with pytest.raises(RuntimeError, match="token refresh failed"):
        gmail_api_send_message(
            client_id="cid",
            client_secret="csecret",
            refresh_token="rtoken",
            from_address="hello@secureai.dev",
            to="approver@example.com",
            subject="S",
            body="body",
            urlopen_fn=fake,
        )


def test_gmail_api_send_message_send_http_error() -> None:
    fake = FakeUrlOpen(send_status=403)
    with pytest.raises(RuntimeError, match="Gmail API send failed"):
        gmail_api_send_message(
            client_id="cid",
            client_secret="csecret",
            refresh_token="rtoken",
            from_address="hello@secureai.dev",
            to="approver@example.com",
            subject="S",
            body="body",
            urlopen_fn=fake,
        )


def test_resolve_email_transport_auto_and_explicit() -> None:
    assert (
        resolve_email_transport(
            "auto",
            gmail_client_id="a",
            gmail_client_secret="b",
            gmail_refresh_token="c",
            smtp_host="smtp.example.com",
        )
        == "gmail_api"
    )
    assert (
        resolve_email_transport("auto", smtp_host="smtp.example.com") == "smtp"
    )
    assert resolve_email_transport("auto") is None
    assert resolve_email_transport("smtp") == "smtp"
    assert resolve_email_transport("gmail_api") == "gmail_api"
    with pytest.raises(RuntimeError, match="VERIFY_EMAIL_TRANSPORT"):
        resolve_email_transport("ses")


def test_email_requires_recipient_address() -> None:
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
        smtp_host="smtp.example.com",
        sender=RecordingSender(),
    )
    result = provider.send_link(
        to="+15551234567",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
    )
    assert result.status == "failed"
    assert result.link is None


def test_email_rejects_trailing_backslash_without_sending() -> None:
    sender = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
        smtp_host="smtp.example.com",
        sender=sender,
    )
    result = provider.send_link(
        to="requester@example.com\\",
        link="http://localhost:3000/enroll/secret-token",
        purpose="enroll",
        subject="Enroll",
    )
    assert result.status == "failed"
    assert result.link is None
    assert sender.calls == []


def test_email_rejects_quoted_local_part_without_sending() -> None:
    sender = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
        smtp_host="smtp.example.com",
        sender=sender,
    )
    result = provider.send_link(
        to='"requester"@example.com',
        link="http://localhost:3000/enroll/secret-token",
        purpose="enroll",
        subject="Enroll",
    )
    assert result.status == "failed"
    assert result.link is None
    assert sender.calls == []


def test_email_rejects_trailing_comma_recipient_without_sending() -> None:
    sender = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
        smtp_host="smtp.example.com",
        sender=sender,
    )
    result = provider.send_link(
        to="requester@example.com,",
        link="http://localhost:3000/enroll/secret-token",
        purpose="enroll",
        subject="Enroll",
    )
    assert result.status == "failed"
    assert result.link is None
    assert sender.calls == []


def test_twilio_remains_stub() -> None:
    missing = TwilioDeliveryProvider(account_sid="", auth_token="", from_number="")
    assert missing.send_link(
        to="+15551234567",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
    ).status == "not_configured"

    configured = TwilioDeliveryProvider(
        account_sid="ACxxx",
        auth_token="token",
        from_number="+15550001111",
    )
    result = configured.send_link(
        to="+15551234567",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
    )
    assert result.status == "stubbed"
    assert result.link is None


def test_build_delivery_provider_wires_smtp() -> None:
    sender = RecordingSender()
    provider = build_delivery_provider(
        "email",
        email_from="verify@example.com",
        email_transport="smtp",
        smtp_host="smtp.example.com",
        smtp_port=2525,
        smtp_username="u",
        smtp_password="p",
        email_sender=sender,
    )
    assert isinstance(provider, EmailDeliveryProvider)
    result = provider.send_link(
        to="a@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="S",
    )
    assert result.status == "sent"
    assert sender.calls[0]["port"] == 2525


def test_build_delivery_provider_wires_gmail_api() -> None:
    gmail = RecordingSender()
    provider = build_delivery_provider(
        "email",
        email_from="hello@secureai.dev",
        email_transport="gmail_api",
        gmail_client_id="cid",
        gmail_client_secret="csec",
        gmail_refresh_token="rtok",
        gmail_sender=gmail,
    )
    assert isinstance(provider, EmailDeliveryProvider)
    result = provider.send_link(
        to="a@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="S",
    )
    assert result.status == "sent"
    assert gmail.calls[0]["client_id"] == "cid"
