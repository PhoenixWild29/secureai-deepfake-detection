"""Unit tests for Verify delivery providers (SMTP email + stubs)."""

from __future__ import annotations

import logging

import pytest

from secureai_shared.verify_delivery import (
    ConsoleDeliveryProvider,
    EmailDeliveryProvider,
    TwilioDeliveryProvider,
    build_delivery_provider,
)


class RecordingSender:
    def __init__(self, *, fail: Exception | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail = fail

    def __call__(self, **kwargs: object) -> None:
        self.calls.append(dict(kwargs))
        if self.fail is not None:
            raise self.fail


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


def test_email_not_configured_without_from_or_host() -> None:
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

    missing_host = EmailDeliveryProvider(from_address="verify@example.com", smtp_host="")
    result = missing_host.send_link(
        to="cfo@example.com",
        link="http://localhost:3000/v/tok",
        purpose="approve",
        subject="Approve",
        correlation_id="vrf_1",
    )
    assert result.status == "not_configured"
    assert result.link is None
    assert "VERIFY_SMTP_HOST" in (result.detail or "")


def test_email_smtp_send_uses_fake_sender_and_omits_link_from_result_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sender = RecordingSender()
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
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
    sender = RecordingSender(fail=RuntimeError("boom"))
    provider = EmailDeliveryProvider(
        from_address="verify@example.com",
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
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "approve-secret" not in joined
    assert "/v/" not in joined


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
