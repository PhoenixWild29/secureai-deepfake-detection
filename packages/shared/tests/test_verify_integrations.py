"""Slack and email intake parsers / signatures."""

import hashlib
import hmac
import time

from secureai_shared.verify_integrations import (
    parse_inbound_email,
    parse_slack_command_text,
    verify_email_inbound_signature,
    verify_slack_signature,
)


def test_parse_slack_and_email_payment_lines() -> None:
    parsed = parse_slack_command_text("pay 12500 USD to ACME Corp acct 12345678901234")
    assert parsed.action_type == "payment"
    assert parsed.amount == "12500"
    assert parsed.currency == "USD"
    assert parsed.payee == "ACME Corp"
    assert parsed.account_number == "12345678901234"
    email = parse_inbound_email(
        subject="AP",
        text_body="verify: pay 10 USD to Vendor acct 9999000011112222",
    )
    assert email.payee == "Vendor"


def test_slack_and_email_signatures() -> None:
    secret = "signing-secret"
    body = b"command=%2Fverify&text=hi"
    ts = str(int(time.time()))
    base = f"v0:{ts}:".encode("utf-8") + body
    sig = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    assert verify_slack_signature(
        signing_secret=secret, timestamp=ts, body=body, signature=sig
    )
    assert not verify_slack_signature(
        signing_secret=secret, timestamp=ts, body=body, signature="v0=dead"
    )
    digest = hmac.new(b"email-secret", body, hashlib.sha256).hexdigest()
    assert verify_email_inbound_signature(
        webhook_secret="email-secret", body=body, signature=digest
    )
