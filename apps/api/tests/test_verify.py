"""SecureAI Verify: tokens, payload binding, expiry, replay, workspace isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.verify_challenges import MemoryChallengeCache
from conftest import make_settings
from secureai_shared.attestation import load_attestation_key
from secureai_shared.billing import MemoryBillingStore
from secureai_shared.queue import MemoryJobQueue
from secureai_shared.storage import FileSystemStorage
from secureai_shared.store import MemoryJobStore
from dataclasses import replace

from secureai_shared.verify_action import (
    ActionOrigin,
    build_payment_action,
    canonical_action_payload,
    parse_action,
    payload_sha256,
)
from secureai_shared.verify_callback import ConsoleCallbackProvider, StubCallbackProvider
from secureai_shared.verify_delivery import ConsoleDeliveryProvider, EmailDeliveryProvider
from secureai_shared.verify_identity import MemberIdentities
from secureai_shared.verify_store import (
    CallbackStatus,
    MAX_CALLBACK_CODE_GUESSES,
    MAX_CALLBACK_TRIGGERS,
    MemoryVerifyStore,
    RequestStatus,
)


class _RecordingEmailSender:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def __call__(self, **kwargs: object) -> None:
        self.calls.append(dict(kwargs))

AUTH = {"Authorization": "Bearer dev"}

_ATTESTATION_PEM = (
    "-----BEGIN PRIVATE KEY-----\n"
    "MC4CAQAwBQYDK2VwBCIEIJ+1q1VqZ7QF8n0mYp0o1vC0m5x8xQJ5n0vC0m5x8xQJ\n"
    "-----END PRIVATE KEY-----\n"
)


def _attestation_pem() -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization

    key = Ed25519PrivateKey.generate()
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


def _stack(tmp_path: Path, *, subject: str = "user_dev"):
    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        dev_subject=subject,
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
    )
    store = MemoryJobStore()
    billing = MemoryBillingStore()
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=store,
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    # Ensure the key loaded (make_settings may not validate PEM the same way).
    app.state.attestation_key = load_attestation_key(pem, "v1")
    return TestClient(app), billing, verify


def _workspace(client: TestClient) -> str:
    created = client.post("/v1/orgs", headers=AUTH, json={"name": "AP Desk"})
    assert created.status_code == 201
    return created.json()["id"]


def _enroll_contact(
    client: TestClient,
    org_id: str,
    verify: MemoryVerifyStore,
    *,
    email: str = "cfo@vendor.example",
    phone: str = "+15551234567",
    display_name: str = "Vendor CFO",
    credential_id: str = "cred_test_001",
) -> tuple[str, str]:
    """Create and enroll a vendor contact (a different person from the requester)."""

    created = client.post(
        "/v1/verify/contacts",
        headers={**AUTH, "X-Org-Id": org_id},
        json={
            "display_name": display_name,
            "email": email,
            "phone": phone,
            "contact_source": "vendor_master",
        },
    )
    assert created.status_code == 201
    contact_id = created.json()["id"]
    link = created.json()["delivery"]["link"]
    token = link.rsplit("/", 1)[-1]
    # Bypass WebAuthn for unit tests: complete enrollment directly on the store.
    verify.complete_enrollment(
        contact_id,
        credential_id=credential_id,
        public_key="dGVzdA==",
        sign_count=0,
        aaguid="00000000-0000-0000-0000-000000000000",
        transports=["internal"],
    )
    return contact_id, token


def _slack_sign(secret: str, body: bytes, *, ts: str | None = None) -> tuple[str, str]:
    import hashlib
    import hmac
    import time

    stamp = ts or str(int(time.time()))
    base = f"v0:{stamp}:".encode("utf-8") + body
    sig = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return stamp, sig


def _email_sign(secret: str, body: bytes, *, ts: str | None = None) -> tuple[str, str]:
    import hashlib
    import hmac
    import time

    stamp = ts or str(int(time.time()))
    material = f"{stamp}\n".encode("utf-8") + body
    digest = hmac.new(secret.encode(), material, hashlib.sha256).hexdigest()
    return stamp, digest


def test_contact_create_rejects_trailing_comma_email(tmp_path: Path) -> None:
    """SMTP would drop a trailing comma and deliver to the requester mailbox."""

    client, _billing, _verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        rejected = client.post(
            "/v1/verify/contacts",
            headers={**AUTH, "X-Org-Id": org_id},
            json={"display_name": "Self", "email": "user_dev@localhost,"},
        )
        assert rejected.status_code == 400
        assert "email" in rejected.json()["detail"].lower()
        listed = client.get("/v1/verify/contacts", headers={**AUTH, "X-Org-Id": org_id})
        assert listed.status_code == 200
        assert listed.json() == []


def test_create_request_returns_console_link_and_isolates_workspaces(tmp_path: Path) -> None:
    client_a, _billing_a, verify_a = _stack(tmp_path, subject="user_a")
    client_b, _billing_b, _verify_b = _stack(tmp_path, subject="user_b")
    # Separate apps do not share memory stores; reuse one app for isolation instead.
    client, billing, verify = _stack(tmp_path)
    with client:
        org_a = _workspace(client)
        org_b = client.post("/v1/orgs", headers=AUTH, json={"name": "Other"}).json()["id"]
        contact_id, _ = _enroll_contact(client, org_a, verify)

        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_a},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "origin": "human",
                "amount": "12500.00",
                "currency": "USD",
                "payee": "ACME Corp",
                "account_number": "12345678901234",
            },
        )
        assert created.status_code == 201
        body = created.json()
        assert body["status"] == "pending"
        assert body["action"]["origin"] == "human"
        assert body["action"]["action_type"] == "payment"
        assert "account_hash" in body["action"]["parameters"]
        assert body["delivery"]["provider"] == "console"
        assert "/v/" in body["delivery"]["link"]
        request_id = body["id"]
        token = body["delivery"]["link"].rsplit("/", 1)[-1]

        foreign = client.get(
            f"/v1/verify/requests/{request_id}",
            headers={**AUTH, "X-Org-Id": org_b},
        )
        assert foreign.status_code == 404

        listed_b = client.get("/v1/verify/requests", headers={**AUTH, "X-Org-Id": org_b})
        assert listed_b.status_code == 200
        assert listed_b.json() == []

        public = client.get(f"/v1/verify/approve/{token}")
        assert public.status_code == 200
        assert public.json()["action"]["display_summary"]
        assert "account_hash" not in public.json()["action"]["parameters"]

    del client_a, client_b, billing, verify_a


def test_deny_consumes_token_and_blocks_replay(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "bank_change",
                "vendor": "ACME Corp",
                "account_number": "9999888877776666",
                "previous_account_last4": "1111",
                "plaid_override": True,
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        denied = client.post(f"/v1/verify/approve/{token}/deny", json={"note": "Reported as fraud"})
        assert denied.status_code == 200
        body = denied.json()
        assert body["status"] == "denied"
        assert body["request_id"] == created.json()["id"]
        assert "org_id" not in body
        assert "requester_user_id" not in body
        assert "account_hash" not in body["action"]["parameters"]
        replay = client.post(f"/v1/verify/approve/{token}/deny", json={})
        assert replay.status_code == 404
        again = client.get(f"/v1/verify/approve/{token}")
        assert again.status_code == 404


def test_expired_token_cannot_approve(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "2222333344445555",
            },
        )
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        verify._requests[request_id] = (  # noqa: SLF001
            row.model_copy(update={"approve_token_expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
            if hasattr(row, "model_copy")
            else __import__("dataclasses").replace(
                row,
                approve_token_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ),
            verify._requests[request_id][1],  # noqa: SLF001
        )
        expired = client.get(f"/v1/verify/approve/{token}")
        assert expired.status_code in {404, 409}


def test_challenge_rejects_mismatched_payload_digest(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "100",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "4444555566667777",
            },
        )
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        other = build_payment_action(
            request_id=request_id,
            initiator_id="user_dev",
            origin=ActionOrigin.human,
            amount="999",
            currency="USD",
            payee="ACME",
            account_number="4444555566667777",
            account_pepper="test-verify-hmac",
        )
        other_digest = payload_sha256(canonical_action_payload(other))
        try:
            verify.set_challenge(request_id, challenge_b64="AAAA", payload_sha256=other_digest)
            raised = False
        except Exception:
            raised = True
        assert raised
        assert other_digest != row.payload_sha256


def test_approve_with_passkey_issues_evidence(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "origin": "agent",
                "amount": "2500.50",
                "currency": "USD",
                "payee": "BuildCo",
                "account_number": "1212121212121212",
            },
        )
        assert created.json()["action"]["origin"] == "agent"
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]

        with patch("app.verify_routes.authentication_options") as options_mock:
            options_mock.return_value = ({"challenge": "abc"}, "challenge_b64_test", "nonce_b64_test")
            options = client.post(f"/v1/verify/approve/{token}/options")
            assert options.status_code == 200

        with patch("app.verify_routes.verify_authentication", return_value=3):
            approved = client.post(
                f"/v1/verify/approve/{token}",
                json={"credential": {"id": "cred_test_001", "type": "public-key", "response": {}}},
            )
        assert approved.status_code == 200
        public_body = approved.json()
        assert public_body["status"] == "approved"
        assert public_body["request_id"] == request_id
        assert "org_id" not in public_body
        assert "has_evidence" not in public_body
        assert "account_hash" not in public_body["action"]["parameters"]

        evidence = client.get(
            f"/v1/verify/requests/{request_id}/evidence",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert evidence.status_code == 200
        body = evidence.json()
        assert body["algorithm"] == "Ed25519"
        assert "secureai.verify.evidence" in body["payload"]
        assert '"origin":"agent"' in body["payload"]

        pdf = client.get(
            f"/v1/verify/requests/{request_id}/evidence.pdf",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert pdf.status_code == 200
        assert pdf.headers["content-type"].startswith("application/pdf")
        assert pdf.content[:4] == b"%PDF"

        replay = client.post(
            f"/v1/verify/approve/{token}",
            json={"credential": {"id": "cred_test_001", "type": "public-key", "response": {}}},
        )
        assert replay.status_code == 404
        assert verify.get_request(request_id).status is RequestStatus.approved


def test_public_enroll_options_rate_path(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        created = client.post(
            "/v1/verify/contacts",
            headers={**AUTH, "X-Org-Id": org_id},
            json={"display_name": "Exec", "email": "exec@example.com"},
        )
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        status = client.get(f"/v1/verify/enroll/{token}")
        assert status.status_code == 200
        assert status.json()["status"] == "pending"
        with patch(
            "app.verify_routes.registration_options",
            return_value=({"challenge": "x"}, "enroll_challenge"),
        ):
            options = client.post(f"/v1/verify/enroll/{token}/options")
        assert options.status_code == 200
        with patch(
            "app.verify_routes.verify_registration",
            return_value=("cred_abc", "dGVzdA==", 0, "aaguid", ["internal"]),
        ):
            done = client.post(
                f"/v1/verify/enroll/{token}",
                json={"credential": {"id": "cred_abc", "response": {"transports": ["internal"]}}},
            )
        assert done.status_code == 200
        assert done.json()["status"] == "enrolled"
        assert verify.get_contact(created.json()["id"]).status.value == "enrolled"


def test_tampered_amount_fails_approve(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "100",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "4444555566667777",
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        with patch("app.verify_routes.authentication_options", return_value=({"challenge": "z"}, "chal_tamper", "nonce_tamper")):
            options = client.post(f"/v1/verify/approve/{token}/options")
            assert options.status_code == 200

        row = verify.get_request(request_id)
        assert row is not None
        # Tamper the live action columns while leaving the frozen digest/challenge alone.
        tampered_action = parse_action(
            {
                **row.action.model_dump(),
                "action_type": row.action.action_type.value,
                "origin": row.action.origin.value,
                "parameters": {**row.action.parameters, "amount": "99999"},
                "display_summary": "Pay ACME 100 USD to account ending 7777",
            }
        )
        verify._requests[request_id] = (  # noqa: SLF001
            replace(row, action=tampered_action),
            verify._requests[request_id][1],  # noqa: SLF001
        )

        with patch("app.verify_routes.verify_authentication", return_value=2):
            approved = client.post(
                f"/v1/verify/approve/{token}",
                json={"credential": {"id": "cred_test_001", "type": "public-key", "response": {}}},
            )
        assert approved.status_code == 409
        assert "integrity" in approved.json()["detail"].lower()
        assert verify.get_request(request_id).status is RequestStatus.pending


def test_revoke_blocks_approve_after_options(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "40",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "5555666677778888",
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        with patch("app.verify_routes.authentication_options", return_value=({"challenge": "z"}, "chal_revoke", "nonce_revoke")):
            options = client.post(f"/v1/verify/approve/{token}/options")
            assert options.status_code == 200
        revoked = client.delete(
            f"/v1/verify/contacts/{contact_id}",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"
        row = verify.get_request(request_id)
        assert row is not None
        assert row.status is RequestStatus.cancelled
        with patch("app.verify_routes.verify_authentication", return_value=1):
            approved = client.post(
                f"/v1/verify/approve/{token}",
                json={"credential": {"id": "cred_test_001", "type": "public-key", "response": {}}},
            )
        assert approved.status_code in {404, 409}


def test_clerk_mode_contact_enrollment_sends_email_without_returning_link(
    tmp_path: Path, caplog
) -> None:
    """AUTH_MODE=clerk can enroll contacts; link goes only to the SMTP sender."""

    import logging

    pem = _attestation_pem()
    sender = _RecordingEmailSender()
    delivery = EmailDeliveryProvider(
        from_address="verify@secureai.example",
        smtp_host="smtp.example.com",
        smtp_username="smtp-user",
        smtp_password="smtp-pass",
        sender=sender,
    )
    settings = make_settings(
        tmp_path,
        auth_mode="clerk",
        clerk_issuer="https://example.clerk.accounts.dev",
        clerk_secret_key="sk_test_clerk",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="email",
        verify_email_from="verify@secureai.example",
        verify_smtp_host="smtp.example.com",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
    )
    store = MemoryJobStore()
    billing = MemoryBillingStore()
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=store,
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=delivery,
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")

    def fake_user():
        from secureai_shared.models import AuthContext

        return AuthContext(subject="user_clerk", mode="clerk")

    from app.auth import require_user

    app.dependency_overrides[require_user] = fake_user
    clerk_identities = MemberIdentities(
        emails=frozenset({"user_clerk@acme.example"}),
        phones=frozenset(),
    )
    client = TestClient(app)
    with client:
        org = client.post("/v1/orgs", json={"name": "Clerk Org"})
        assert org.status_code == 201
        org_id = org.json()["id"]
        with caplog.at_level(logging.INFO):
            contact = client.post(
                "/v1/verify/contacts",
                headers={"X-Org-Id": org_id},
                json={"display_name": "CFO", "email": "cfo@example.com"},
            )
        assert contact.status_code == 201, contact.text
        body = contact.json()
        delivery_view = body.get("delivery") or {}
        assert delivery_view.get("status") == "sent"
        assert delivery_view.get("link") is None
        assert "/enroll/" not in contact.text
        assert "http://localhost:3000/enroll/" not in contact.text
        assert len(sender.calls) == 1
        mailed = str(sender.calls[0]["body"])
        assert "/enroll/" in mailed
        assert "cfo@example.com" == sender.calls[0]["to"]
        log_text = " ".join(record.getMessage() for record in caplog.records)
        assert "/enroll/" not in log_text
        token = mailed.rsplit("/enroll/", 1)[-1].split()[0]
        assert token
        assert token not in contact.text
        assert token not in log_text

        # Approval request under clerk also omits the /v/{token} link.
        verify.complete_enrollment(
            body["id"],
            credential_id="cred_clerk_001",
            public_key="dGVzdA==",
            sign_count=0,
            aaguid="00000000-0000-0000-0000-000000000000",
            transports=["internal"],
        )
        with patch(
            "secureai_shared.verify_identity.fetch_clerk_user_identities",
            return_value=clerk_identities,
        ):
            created = client.post(
                "/v1/verify/requests",
                headers={"X-Org-Id": org_id},
                json={
                    "contact_id": body["id"],
                    "action_type": "payment",
                    "amount": "10",
                    "currency": "USD",
                    "payee": "ACME",
                    "account_number": "1111222233334444",
                },
            )
        assert created.status_code == 201, created.text
        req_delivery = (created.json().get("delivery") or {})
        assert req_delivery.get("status") == "sent"
        assert req_delivery.get("link") is None
        assert "/v/" not in created.text
        assert len(sender.calls) == 2
        assert "/v/" in str(sender.calls[1]["body"])


def _clerk_email_stack(tmp_path: Path):
    pem = _attestation_pem()
    sender = _RecordingEmailSender()
    settings = make_settings(
        tmp_path,
        auth_mode="clerk",
        clerk_issuer="https://example.clerk.accounts.dev",
        clerk_secret_key="sk_test_clerk",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="email",
        verify_email_from="verify@secureai.example",
        verify_smtp_host="smtp.example.com",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=EmailDeliveryProvider(
            from_address="verify@secureai.example",
            smtp_host="smtp.example.com",
            sender=sender,
        ),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    return app, verify, sender


def _assert_clerk_self_approval_blocked(client, verify, org_id: str, sender) -> None:
    identities = MemberIdentities(
        emails=frozenset({"user_clerk@acme.example"}),
        phones=frozenset(),
    )
    control = client.post(
        "/v1/verify/contacts",
        headers={"X-Org-Id": org_id},
        json={"display_name": "Self", "email": "user_clerk@acme.example"},
    )
    assert control.status_code == 201, control.text
    assert control.json()["email"] == "user_clerk@acme.example"
    assert (control.json().get("delivery") or {}).get("link") is None
    assert "/enroll/" not in control.text
    assert sender.calls[-1]["to"] == "user_clerk@acme.example"
    verify.complete_enrollment(
        control.json()["id"],
        credential_id="cred_self_clerk",
        public_key="dGVzdA==",
        sign_count=0,
        aaguid="00000000-0000-0000-0000-000000000000",
        transports=["internal"],
    )
    with patch(
        "secureai_shared.verify_identity.fetch_clerk_user_identities",
        return_value=identities,
    ):
        blocked = client.post(
            "/v1/verify/requests",
            headers={"X-Org-Id": org_id},
            json={
                "contact_id": control.json()["id"],
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
    assert blocked.status_code == 409
    assert "belongs to the requester" in blocked.json()["detail"].lower()
    assert "/v/" not in blocked.text


def _clerk_client_with_user(app):
    def fake_user():
        from secureai_shared.models import AuthContext

        return AuthContext(subject="user_clerk", mode="clerk")

    from app.auth import require_user

    app.dependency_overrides[require_user] = fake_user
    return TestClient(app)


def test_clerk_mode_contact_create_rejects_trailing_comma_email(tmp_path: Path) -> None:
    """AUTH_MODE=clerk: trailing comma is 400; exact requester email still 409."""

    app, verify, sender = _clerk_email_stack(tmp_path)
    client = _clerk_client_with_user(app)
    with client:
        org = client.post("/v1/orgs", json={"name": "Clerk Org"})
        assert org.status_code == 201
        org_id = org.json()["id"]
        before = len(sender.calls)
        rejected = client.post(
            "/v1/verify/contacts",
            headers={"X-Org-Id": org_id},
            json={"display_name": "Bypass", "email": "user_clerk@acme.example,"},
        )
        assert rejected.status_code == 400
        assert "email" in rejected.json()["detail"].lower()
        assert "/enroll/" not in rejected.text
        assert len(sender.calls) == before
        listed = client.get("/v1/verify/contacts", headers={"X-Org-Id": org_id})
        assert listed.json() == []
        _assert_clerk_self_approval_blocked(client, verify, org_id, sender)


def test_clerk_mode_contact_create_rejects_trailing_semicolon_email(
    tmp_path: Path,
) -> None:
    """AUTH_MODE=clerk: trailing semicolon is 400; exact requester email still 409."""

    app, verify, sender = _clerk_email_stack(tmp_path)
    client = _clerk_client_with_user(app)
    with client:
        org = client.post("/v1/orgs", json={"name": "Clerk Org"})
        assert org.status_code == 201
        org_id = org.json()["id"]
        before = len(sender.calls)
        rejected = client.post(
            "/v1/verify/contacts",
            headers={"X-Org-Id": org_id},
            json={"display_name": "Bypass", "email": "user_clerk@acme.example;"},
        )
        assert rejected.status_code == 400
        assert "email" in rejected.json()["detail"].lower()
        assert "/enroll/" not in rejected.text
        assert len(sender.calls) == before
        listed = client.get("/v1/verify/contacts", headers={"X-Org-Id": org_id})
        assert listed.json() == []
        _assert_clerk_self_approval_blocked(client, verify, org_id, sender)


def test_clerk_mode_contact_create_rejects_quoted_local_part_email(
    tmp_path: Path,
) -> None:
    """AUTH_MODE=clerk: quoted local-part is 400; exact requester email still 409."""

    app, verify, sender = _clerk_email_stack(tmp_path)
    client = _clerk_client_with_user(app)
    with client:
        org = client.post("/v1/orgs", json={"name": "Clerk Org"})
        assert org.status_code == 201
        org_id = org.json()["id"]
        for variant in (
            '"user_clerk"@acme.example',
            '"user_clerk"@acme.example ',
        ):
            before = len(sender.calls)
            rejected = client.post(
                "/v1/verify/contacts",
                headers={"X-Org-Id": org_id},
                json={"display_name": "Bypass", "email": variant},
            )
            assert rejected.status_code == 400, variant
            assert "email" in rejected.json()["detail"].lower()
            assert "/enroll/" not in rejected.text
            assert len(sender.calls) == before
        listed = client.get("/v1/verify/contacts", headers={"X-Org-Id": org_id})
        assert listed.json() == []
        _assert_clerk_self_approval_blocked(client, verify, org_id, sender)


def test_clerk_mode_contact_create_rejects_trailing_backslash_email(
    tmp_path: Path,
) -> None:
    """AUTH_MODE=clerk: trailing backslash is 400; exact requester email still 409."""

    app, verify, sender = _clerk_email_stack(tmp_path)
    client = _clerk_client_with_user(app)
    with client:
        org = client.post("/v1/orgs", json={"name": "Clerk Org"})
        assert org.status_code == 201
        org_id = org.json()["id"]
        for variant in (
            "user_clerk@acme.example\\",
            "user_clerk@acme.example\\\\",
        ):
            before = len(sender.calls)
            rejected = client.post(
                "/v1/verify/contacts",
                headers={"X-Org-Id": org_id},
                json={"display_name": "Bypass", "email": variant},
            )
            assert rejected.status_code == 400, variant
            assert "email" in rejected.json()["detail"].lower()
            assert "/enroll/" not in rejected.text
            assert len(sender.calls) == before
        listed = client.get("/v1/verify/contacts", headers={"X-Org-Id": org_id})
        assert listed.json() == []
        _assert_clerk_self_approval_blocked(client, verify, org_id, sender)


def test_clerk_mode_contact_create_requires_clerk_auth(tmp_path: Path) -> None:
    app, _verify, _sender = _clerk_email_stack(tmp_path)
    client = TestClient(app)
    with client:
        missing = client.post(
            "/v1/verify/contacts",
            json={"display_name": "CFO", "email": "cfo@example.com"},
        )
        assert missing.status_code == 401
        dev_bearer = client.post(
            "/v1/verify/contacts",
            headers={"Authorization": "Bearer dev"},
            json={"display_name": "CFO", "email": "cfo@example.com"},
        )
        assert dev_bearer.status_code == 401


def test_approve_evidence_includes_challenge_nonce_and_receipt_verifies(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "88",
                "currency": "USD",
                "payee": "VendorCo",
                "account_number": "9999000011112222",
                "contact_source": "manual_entry",
            },
        )
        # contact_source is on contact create, not request — ignore if rejected
        if created.status_code == 422:
            created = client.post(
                "/v1/verify/requests",
                headers={**AUTH, "X-Org-Id": org_id},
                json={
                    "contact_id": contact_id,
                    "action_type": "payment",
                    "amount": "88",
                    "currency": "USD",
                    "payee": "VendorCo",
                    "account_number": "9999000011112222",
                },
            )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        digest = created.json()["payload_sha256"]
        import base64
        import hashlib

        nonce = b"n" * 16
        nonce_b64 = base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("=")
        challenge = hashlib.sha256(f"{digest}:".encode("utf-8") + nonce).digest()
        challenge_b64 = base64.urlsafe_b64encode(challenge).decode("ascii").rstrip("=")
        contact = verify.get_contact(contact_id)
        assert contact is not None and contact.credential_id
        with patch(
            "app.verify_routes.authentication_options",
            return_value=({"challenge": "abc"}, challenge_b64, nonce_b64),
        ):
            assert client.post(f"/v1/verify/approve/{token}/options").status_code == 200
        with patch("app.verify_routes.verify_authentication", return_value=4):
            approved = client.post(
                f"/v1/verify/approve/{token}",
                json={
                    "credential": {
                        "id": contact.credential_id,
                        "type": "public-key",
                        "response": {
                            "authenticatorData": "AQIDBA",
                            "clientDataJSON": "eyJ0eXBlIjoid2ViYXV0aG4uZ2V0In0",
                        },
                    }
                },
            )
        assert approved.status_code == 200
        evidence = client.get(
            f"/v1/verify/requests/{request_id}/evidence",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert evidence.status_code == 200
        body = evidence.json()
        assert f'"challenge_b64":"{challenge_b64}"' in body["payload"]
        assert f'"challenge_nonce_b64":"{nonce_b64}"' in body["payload"]
        assert '"initiator_mode":"human"' in body["payload"]
        assert f'"credential_id":"{contact.credential_id}"' in body["payload"]
        assert '"authenticator_data_sha256"' in body["payload"]
        assert '"client_data_json_sha256"' in body["payload"]
        assert '"procedure"' in body["payload"]
        assert '"contact_source"' in body["payload"]
        assert "insurer" not in body["payload"].lower()

        checked = client.post(
            "/v1/verify/receipts/verify",
            json={
                "payload": body["payload"],
                "signature": body["signature"],
                "key_id": body["key_id"],
            },
        )
        assert checked.status_code == 200
        assert checked.json()["valid"] is True
        assert checked.json()["algorithm"] == "Ed25519"

        bad = client.post(
            "/v1/verify/receipts/verify",
            json={
                "payload": body["payload"],
                "signature": body["signature"],
                "key_id": "wrong",
            },
        )
        assert bad.status_code == 200
        assert bad.json()["valid"] is False

        jobish = body["payload"].replace(
            '"type":"secureai.verify.evidence"',
            '"type":"secureai.job.attestation"',
            1,
        )
        wrong_type = client.post(
            "/v1/verify/receipts/verify",
            json={"payload": jobish, "signature": body["signature"], "key_id": body["key_id"]},
        )
        assert wrong_type.status_code == 200
        assert wrong_type.json()["valid"] is False
        assert wrong_type.json()["reason"] == "evidence type mismatch"


def test_callback_fallback_after_window(tmp_path: Path) -> None:
    from secureai_shared.verify_callback import ConsoleCallbackProvider

    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="console",
        verify_callback_fallback_seconds=1,
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_callback=ConsoleCallbackProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "250",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "3333444455556666",
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        verify._requests[request_id] = (  # noqa: SLF001
            replace(row, created_at=datetime.now(timezone.utc) - timedelta(minutes=20)),
            verify._requests[request_id][1],  # noqa: SLF001
        )
        early = client.post(f"/v1/verify/approve/{token}/callback/trigger")
        # Window already elapsed because we backdated created_at
        assert early.status_code == 200
        code = early.json()["code"]
        assert code
        assert early.json()["callback_status"] == "triggered"
        completed = client.post(
            f"/v1/verify/approve/{token}/callback",
            json={"code": code},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "approved"
        evidence = client.get(
            f"/v1/verify/requests/{request_id}/evidence",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert evidence.status_code == 200
        assert '"channel":"callback"' in evidence.json()["payload"]
        assert '"callback_fallback"' in evidence.json()["payload"]


def test_approve_get_does_not_trigger_callback(tmp_path: Path) -> None:
    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
        verify_callback_fallback_seconds=1,
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_callback=StubCallbackProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        verify._requests[request_id] = (  # noqa: SLF001
            replace(row, created_at=datetime.now(timezone.utc) - timedelta(minutes=20)),
            verify._requests[request_id][1],  # noqa: SLF001
        )
        status = client.get(f"/v1/verify/approve/{token}")
        assert status.status_code == 200
        refreshed = verify.get_request(request_id)
        assert refreshed is not None
        assert refreshed.callback_status is CallbackStatus.none
        assert refreshed.callback_code_hash is None


def test_stub_callback_marks_skipped_without_code(tmp_path: Path) -> None:
    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
        verify_callback_fallback_seconds=1,
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_callback=StubCallbackProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        verify._requests[request_id] = (  # noqa: SLF001
            replace(row, created_at=datetime.now(timezone.utc) - timedelta(minutes=20)),
            verify._requests[request_id][1],  # noqa: SLF001
        )
        triggered = client.post(f"/v1/verify/approve/{token}/callback/trigger")
        assert triggered.status_code == 200
        body = triggered.json()
        assert body["callback_status"] == "skipped"
        assert body["provider"] == "stub"
        assert body.get("code") in (None, "")
        refreshed = verify.get_request(request_id)
        assert refreshed is not None
        assert refreshed.callback_status is CallbackStatus.skipped
        assert refreshed.callback_code_hash is None
        public = client.get(f"/v1/verify/approve/{token}")
        assert public.status_code == 200
        assert public.json()["callback_status"] == "skipped"
        assert public.json()["callback_provider"] == "stub"
        detail = client.get(
            f"/v1/verify/requests/{request_id}",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert detail.status_code == 200
        assert detail.json()["callback_fallback"]["status"] == "skipped"


def test_callback_wrong_guesses_lock_and_retrigger_cap(tmp_path: Path) -> None:
    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="console",
        verify_callback_fallback_seconds=1,
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_callback=ConsoleCallbackProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 201
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        verify._requests[request_id] = (  # noqa: SLF001
            replace(row, created_at=datetime.now(timezone.utc) - timedelta(minutes=20)),
            verify._requests[request_id][1],  # noqa: SLF001
        )
        first = client.post(f"/v1/verify/approve/{token}/callback/trigger")
        assert first.status_code == 200
        assert first.json()["code"]
        for _ in range(MAX_CALLBACK_CODE_GUESSES - 1):
            bad = client.post(
                f"/v1/verify/approve/{token}/callback",
                json={"code": "000000"},
            )
            assert bad.status_code == 409
            assert "invalid" in bad.json()["detail"].lower()
        locked = client.post(
            f"/v1/verify/approve/{token}/callback",
            json={"code": "000000"},
        )
        assert locked.status_code == 409
        assert "locked" in locked.json()["detail"].lower()
        after_lock = verify.get_request(request_id)
        assert after_lock is not None
        assert after_lock.callback_status is CallbackStatus.failed
        assert after_lock.callback_code_hash is None
        assert after_lock.callback_guess_failures == MAX_CALLBACK_CODE_GUESSES
        # Re-trigger until the per-request arming cap is hit.
        for attempt in range(2, MAX_CALLBACK_TRIGGERS + 1):
            again = client.post(f"/v1/verify/approve/{token}/callback/trigger")
            assert again.status_code == 200, attempt
            assert again.json()["callback_status"] == "triggered"
            for _ in range(MAX_CALLBACK_CODE_GUESSES):
                client.post(
                    f"/v1/verify/approve/{token}/callback",
                    json={"code": "000000"},
                )
        capped = client.post(f"/v1/verify/approve/{token}/callback/trigger")
        assert capped.status_code == 409
        assert "re-trigger" in capped.json()["detail"].lower()
        final = verify.get_request(request_id)
        assert final is not None
        assert final.callback_attempts == MAX_CALLBACK_TRIGGERS


def test_public_rate_limit_uses_forwarded_for_behind_trusted_proxy(tmp_path: Path) -> None:
    from secureai_shared.limits import MemoryRateLimiter

    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        trusted_proxy_ips=("10.0.0.0/8",),
        rate_limit_verify_public=2,
        rate_limit_window_seconds=60,
    )
    verify = MemoryVerifyStore()
    limiter = MemoryRateLimiter({"verify_public": 2, "verify": 100}, 60)
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
        limiter=limiter,
    )
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        created = client.post(
            "/v1/verify/contacts",
            headers={**AUTH, "X-Org-Id": org_id},
            json={"display_name": "Rate", "email": "rate@example.com"},
        )
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        headers = {"X-Forwarded-For": "198.51.100.20"}
        with patch("app.verify_routes._peer_host", return_value="10.0.0.5"):
            assert client.get(f"/v1/verify/enroll/{token}", headers=headers).status_code == 200
            assert client.get(f"/v1/verify/enroll/{token}", headers=headers).status_code == 200
            limited = client.get(f"/v1/verify/enroll/{token}", headers=headers)
            assert limited.status_code == 429
            # A different client IP behind the same proxy gets its own bucket.
            other = client.get(
                f"/v1/verify/enroll/{token}",
                headers={"X-Forwarded-For": "198.51.100.21"},
            )
            assert other.status_code == 200


def test_procedure_upsert_and_request_snapshot(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        procedure = client.put(
            "/v1/verify/procedures",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "title": "AP callback procedure",
                "body": "Call the enrolled vendor contact and confirm amount and payee.",
            },
        )
        assert procedure.status_code == 200
        assert procedure.json()["version"] == 1
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "12",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1212121212121212",
            },
        )
        assert created.status_code == 201
        row = verify.get_request(created.json()["id"])
        assert row is not None
        assert row.procedure_key == "default"
        assert row.procedure_version == 1


def test_confusable_payee_rejected_on_create(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME Cоrp",  # Cyrillic о
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 400


def test_webauthn_rp_uses_public_app_url_only() -> None:
    from app.verify_webauthn import relying_party_from_settings

    rp = relying_party_from_settings(
        public_app_url="https://app.example.com",
        cors_origins=("https://evil.example", "http://localhost:3000"),
    )
    assert rp.id == "app.example.com"
    assert rp.origins == ("https://app.example.com",)


def test_agent_origin_cannot_use_callback_fallback(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "origin": "agent",
                "amount": "50",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 201
        assert created.json()["action"]["origin"] == "agent"
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        request_id = created.json()["id"]
        row = verify.get_request(request_id)
        assert row is not None
        verify._requests[request_id] = (  # noqa: SLF001
            replace(row, created_at=datetime.now(timezone.utc) - timedelta(hours=1)),
            verify._requests[request_id][1],  # noqa: SLF001
        )
        blocked = client.post(f"/v1/verify/approve/{token}/callback/trigger")
        assert blocked.status_code == 409
        assert "passkey" in blocked.json()["detail"].lower()


def test_bank_change_plaid_stub_fails_closed_without_override(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        blocked = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "bank_change",
                "vendor": "ACME Vendor",
                "account_number": "9999888877776666",
            },
        )
        assert blocked.status_code == 409
        assert "plaid" in blocked.json()["detail"].lower()

        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "bank_change",
                "vendor": "ACME Vendor",
                "account_number": "9999888877776666",
                "plaid_override": True,
            },
        )
        assert created.status_code == 201, created.text
        row = verify.get_request(created.json()["id"])
        assert row is not None
        assert row.plaid_ownership_status == "override"
        status = client.get(
            f"/v1/verify/approve/{created.json()['delivery']['link'].rsplit('/', 1)[-1]}"
        )
        assert status.status_code == 200
        assert status.json()["plaid_ownership_status"] == "override"


def test_credential_id_mismatch_rejected(tmp_path: Path) -> None:
    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        with patch(
            "app.verify_routes.authentication_options",
            return_value=({"challenge": "x"}, "chal", "nonce"),
        ):
            assert client.post(f"/v1/verify/approve/{token}/options").status_code == 200
        with patch("app.verify_routes.verify_authentication", return_value=1):
            bad = client.post(
                f"/v1/verify/approve/{token}",
                json={"credential": {"id": "wrong_cred", "type": "public-key", "response": {}}},
            )
        assert bad.status_code == 400
        assert "credential" in bad.json()["detail"].lower()


def test_slack_signed_path_maps_team_and_user(tmp_path: Path) -> None:
    import json as _json

    pem = _attestation_pem()
    verify = MemoryVerifyStore()
    # Build workspace first with default stack, then rebuild with maps.
    bootstrap, billing, _ = _stack(tmp_path / "boot")
    with bootstrap:
        org_id = _workspace(bootstrap)
        contact_id, _ = _enroll_contact(bootstrap, org_id, bootstrap.app.state.verify)
        # Copy enrolled contact into the mapped store below via same verify object.
        verify = bootstrap.app.state.verify
        billing = bootstrap.app.state.billing

    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        slack_signing_secret="slack-secret",
        slack_team_org_map=_json.dumps({"T_HOME": org_id}),
        slack_user_member_map=_json.dumps({"U_MEMBER": "user_dev"}),
        slack_user_contact_map=_json.dumps({"U_MEMBER": contact_id}),
    )
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        body = (
            "command=%2Fverify&team_id=T_HOME&user_id=U_MEMBER&trigger_id=trig_1"
            "&text=pay+100+USD+to+ACME+acct+1111222233334444"
        ).encode()
        ts, sig = _slack_sign("slack-secret", body)
        created = client.post(
            "/v1/verify/integrations/slack/commands",
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": sig,
            },
        )
        assert created.status_code == 200, created.text
        assert "Verify request" in created.json()["text"]
        assert "vrf_" in created.json()["text"]
        # Origin is agent for intake; callback gate applies.
        rows = verify.list_requests(org_id)
        assert len(rows) == 1
        assert rows[0].action.origin is ActionOrigin.agent
        assert rows[0].requester_user_id == "user_dev"

        # Replay same signature/trigger → same text, no second request.
        replay = client.post(
            "/v1/verify/integrations/slack/commands",
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": sig,
            },
        )
        assert replay.status_code == 200
        assert "already recorded" in replay.json()["text"]
        assert len(verify.list_requests(org_id)) == 1

        # Unmapped team / non-member from another Slack workspace.
        foreign = (
            "command=%2Fverify&team_id=T_OTHER_SLACK&user_id=U_NOT_A_MEMBER"
            "&text=pay+100+USD+to+ACME+acct+1111222233334444"
        ).encode()
        ts2, sig2 = _slack_sign("slack-secret", foreign)
        denied = client.post(
            "/v1/verify/integrations/slack/commands",
            content=foreign,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts2,
                "X-Slack-Signature": sig2,
            },
        )
        assert denied.status_code == 200
        assert "not mapped" in denied.json()["text"].lower()


def test_email_inbound_maps_recipient_and_rejects_spoof(tmp_path: Path) -> None:
    import json as _json

    pem = _attestation_pem()
    bootstrap, billing, verify = _stack(tmp_path / "boot")
    with bootstrap:
        org_id = _workspace(bootstrap)
        contact_id, _ = _enroll_contact(bootstrap, org_id, verify)
        verify = bootstrap.app.state.verify
        billing = bootstrap.app.state.billing

    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        email_inbound_webhook_secret="email-secret",
        email_inbound_address_org_map=_json.dumps(
            {"verify+acme@inbound.example": org_id}
        ),
        email_inbound_sender_member_map=_json.dumps(
            {"ap@acme.example": "user_dev"}
        ),
        email_inbound_sender_contact_map=_json.dumps(
            {"ap@acme.example": contact_id}
        ),
    )
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        payload = {
            "to": "verify+acme@inbound.example",
            "from": "ap@acme.example",
            "dkim": "pass",
            "dkim_domain": "acme.example",
            "message_id": "<msg-1@acme.example>",
            "subject": "Please verify",
            "text": "verify: pay 250 USD to VendorCo acct 5555666677778888",
            # Spoofed tenant fields must be ignored:
            "org_id": "org_attacker",
            "requester_user_id": "ceo@victim.example",
            "origin": "human",
            "contact_id": "vct_forged",
        }
        raw = _json.dumps(payload).encode()
        ts, sig = _email_sign("email-secret", raw)
        created = client.post(
            "/v1/verify/integrations/email/inbound",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Email-Timestamp": ts,
                "X-Email-Signature": sig,
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["org_id"] == org_id
        assert body["requester_user_id"] == "user_dev"
        assert body["action"]["origin"] == "agent"
        assert body["action"]["parameters"]["payee"] == "VendorCo"

        # Resent duplicate Message-ID.
        dup = client.post(
            "/v1/verify/integrations/email/inbound",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Email-Timestamp": ts,
                "X-Email-Signature": sig,
            },
        )
        assert dup.status_code == 409

        # Spoofed ceo@ not on allow-list.
        spoof = {
            "to": "verify+acme@inbound.example",
            "from": "ceo@victim.example",
            "dkim": "pass",
            "dkim_domain": "victim.example",
            "message_id": "<msg-spoof@victim.example>",
            "text": "verify: pay 1 USD to X acct 1111222233334444",
        }
        raw2 = _json.dumps(spoof).encode()
        ts2, sig2 = _email_sign("email-secret", raw2)
        denied = client.post(
            "/v1/verify/integrations/email/inbound",
            content=raw2,
            headers={
                "Content-Type": "application/json",
                "X-Email-Timestamp": ts2,
                "X-Email-Signature": sig2,
            },
        )
        assert denied.status_code == 403

        # DKIM pass from attacker's domain with forged From → rejected.
        forged = {
            "to": "verify+acme@inbound.example",
            "from": "ap@acme.example",
            "dkim": "pass",
            "dkim_domain": "evil.example",
            "message_id": "<msg-evil@evil.example>",
            "text": "verify: pay 1 USD to X acct 1111222233334444",
        }
        raw_evil = _json.dumps(forged).encode()
        ts_e, sig_e = _email_sign("email-secret", raw_evil)
        evil = client.post(
            "/v1/verify/integrations/email/inbound",
            content=raw_evil,
            headers={
                "Content-Type": "application/json",
                "X-Email-Timestamp": ts_e,
                "X-Email-Signature": sig_e,
            },
        )
        assert evil.status_code == 403
        assert "dkim" in evil.json()["detail"].lower() or "align" in evil.json()["detail"].lower()

        # Missing acct → 400 (no placeholder).
        no_acct = {
            "to": "verify+acme@inbound.example",
            "from": "ap@acme.example",
            "dkim": "pass",
            "dkim_domain": "acme.example",
            "message_id": "<msg-noacct@acme.example>",
            "text": "verify: pay 9999 USD to ACME",
        }
        raw3 = _json.dumps(no_acct).encode()
        ts3, sig3 = _email_sign("email-secret", raw3)
        bad = client.post(
            "/v1/verify/integrations/email/inbound",
            content=raw3,
            headers={
                "Content-Type": "application/json",
                "X-Email-Timestamp": ts3,
                "X-Email-Signature": sig3,
            },
        )
        assert bad.status_code == 400


def test_api_key_cannot_plaid_override(tmp_path: Path) -> None:
    from secureai_shared.api_keys import MemoryApiKeyStore
    from secureai_shared.billing import MemoryBillingStore, PlanUpdate

    pem = _attestation_pem()
    billing = MemoryBillingStore()
    billing.apply_stripe_event(
        "evt_pro",
        "customer.subscription.updated",
        PlanUpdate(user_id="user_dev", org_id=None, plan="pro", status="active"),
    )
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
        api_keys=MemoryApiKeyStore(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        billing.apply_stripe_event(
            "evt_org_pro",
            "customer.subscription.updated",
            PlanUpdate(user_id=None, org_id=org_id, plan="pro", status="active"),
        )
        contact_id, _ = _enroll_contact(client, org_id, verify)
        minted = client.post(
            "/v1/api-keys",
            headers={**AUTH, "X-Org-Id": org_id},
            json={"name": "agent", "org_id": org_id},
        )
        assert minted.status_code == 201, minted.text
        secret = minted.json()["secret"]
        blocked = client.post(
            "/v1/verify/requests",
            headers={"Authorization": f"Bearer {secret}", "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "bank_change",
                "vendor": "ACME",
                "account_number": "9999888877776666",
                "plaid_override": True,
            },
        )
        assert blocked.status_code == 403
        assert "api key" in blocked.json()["detail"].lower()


def test_api_key_claiming_human_still_gets_agent_origin(tmp_path: Path) -> None:
    from secureai_shared.api_keys import MemoryApiKeyStore
    from secureai_shared.billing import MemoryBillingStore, PlanUpdate

    pem = _attestation_pem()
    billing = MemoryBillingStore()
    billing.apply_stripe_event(
        "evt_pro",
        "customer.subscription.updated",
        PlanUpdate(user_id="user_dev", org_id=None, plan="pro", status="active"),
    )
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
    )
    verify = MemoryVerifyStore()
    api_keys = MemoryApiKeyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
        api_keys=api_keys,
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        billing.apply_stripe_event(
            "evt_org_pro",
            "customer.subscription.updated",
            PlanUpdate(user_id=None, org_id=org_id, plan="pro", status="active"),
        )
        contact_id, _ = _enroll_contact(client, org_id, verify)
        minted = client.post(
            "/v1/api-keys",
            headers={**AUTH, "X-Org-Id": org_id},
            json={"name": "agent", "org_id": org_id},
        )
        assert minted.status_code == 201, minted.text
        secret = minted.json()["secret"]
        created = client.post(
            "/v1/verify/requests",
            headers={"Authorization": f"Bearer {secret}", "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "origin": "human",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["action"]["origin"] == "agent"
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        row = verify.get_request(created.json()["id"])
        assert row is not None
        verify._requests[created.json()["id"]] = (  # noqa: SLF001
            replace(row, created_at=datetime.now(timezone.utc) - timedelta(hours=1)),
            verify._requests[created.json()["id"]][1],  # noqa: SLF001
        )
        blocked = client.post(f"/v1/verify/approve/{token}/callback/trigger")
        assert blocked.status_code == 409


def test_solo_admin_can_create_for_vendor_contact(tmp_path: Path) -> None:
    """AP admin adds a vendor contact (different email) and starts payments."""

    client, _billing, verify = _stack(tmp_path)
    with client:
        org_id = _workspace(client)
        contact_id, _ = _enroll_contact(client, org_id, verify)
        contact = verify.get_contact(contact_id)
        assert contact is not None
        assert contact.created_by == "user_dev"
        assert contact.email == "cfo@vendor.example"
        created = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact_id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert created.status_code == 201, created.text
        token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
        with patch(
            "app.verify_routes.authentication_options",
            return_value=({"challenge": "x"}, "chal", "nonce"),
        ):
            assert client.post(f"/v1/verify/approve/{token}/options").status_code == 200
        with patch("app.verify_routes.verify_authentication", return_value=1):
            approved = client.post(
                f"/v1/verify/approve/{token}",
                json={
                    "credential": {
                        "id": "cred_test_001",
                        "type": "public-key",
                        "response": {},
                    }
                },
            )
        assert approved.status_code == 200, approved.text


def test_self_approve_blocked_when_contact_email_is_requesters(tmp_path: Path) -> None:
    """Bypass: another member adds a contact with the requester's email → refused at create."""

    import json as _json

    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        verify_member_identities=_json.dumps(
            {"user_dev": ["user_dev@acme.example", "+15550001111"]}
        ),
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        org_id = _workspace(client)
        # Simulate another member typing in the contact with the requester's email.
        contact, _token = verify.create_contact(
            org_id=org_id,
            display_name="Fake CFO",
            email="user_dev@acme.example",
            phone="+15559998888",
            created_by="user_other_admin",
        )
        verify.complete_enrollment(
            contact.id,
            credential_id="cred_bypass",
            public_key="dGVzdA==",
            sign_count=0,
            aaguid="00000000-0000-0000-0000-000000000000",
            transports=["internal"],
        )
        blocked = client.post(
            "/v1/verify/requests",
            headers={**AUTH, "X-Org-Id": org_id},
            json={
                "contact_id": contact.id,
                "action_type": "payment",
                "amount": "10",
                "currency": "USD",
                "payee": "ACME",
                "account_number": "1111222233334444",
            },
        )
        assert blocked.status_code == 409
        assert "belongs to the requester" in blocked.json()["detail"].lower()


def test_slack_signature_required_when_secret_configured(tmp_path: Path) -> None:
    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
        slack_signing_secret="slack-secret",
        slack_team_org_map='{"T1":"org_x"}',
        slack_user_member_map='{"U1":"user_dev"}',
    )
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        denied = client.post(
            "/v1/verify/integrations/slack/commands",
            content="text=pay+1+USD+to+A+acct+1111222233334444&team_id=T1&user_id=U1",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert denied.status_code == 401


def test_slack_clerk_mode_creates_with_signed_command(tmp_path: Path) -> None:
    """Signed Slack intake creates in AUTH_MODE=clerk without returning /v/{token}."""

    import json as _json

    pem = _attestation_pem()
    bootstrap, billing, _ = _stack(tmp_path / "boot")
    with bootstrap:
        org_id = _workspace(bootstrap)
        contact_id, _ = _enroll_contact(bootstrap, org_id, bootstrap.app.state.verify)
        verify = bootstrap.app.state.verify
        billing = bootstrap.app.state.billing

    sender = _RecordingEmailSender()
    settings = make_settings(
        tmp_path,
        auth_mode="clerk",
        clerk_issuer="https://example.clerk.accounts.dev",
        clerk_secret_key="sk_test_intake",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="email",
        verify_email_from="verify@secureai.example",
        verify_smtp_host="smtp.example.com",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
        slack_signing_secret="slack-secret",
        slack_team_org_map=_json.dumps({"T_HOME": org_id}),
        slack_user_member_map=_json.dumps({"U_MEMBER": "user_dev"}),
        slack_user_contact_map=_json.dumps({"U_MEMBER": contact_id}),
    )
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=EmailDeliveryProvider(
            from_address="verify@secureai.example",
            smtp_host="smtp.example.com",
            sender=sender,
        ),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")

    def fake_user():
        from secureai_shared.models import AuthContext

        return AuthContext(subject="user_dev", mode="clerk")

    from app.auth import require_user

    app.dependency_overrides[require_user] = fake_user
    clerk_identities = MemberIdentities(
        emails=frozenset({"ap@acme.example"}),
        phones=frozenset(),
    )
    client = TestClient(app)
    with client:
        body = (
            "command=%2Fsecureai-verify&team_id=T_HOME&user_id=U_MEMBER"
            "&trigger_id=trig_clerk_1"
            "&text=pay+100+USD+to+ACME+acct+1111222233334444"
        ).encode()
        ts, sig = _slack_sign("slack-secret", body)
        with patch(
            "secureai_shared.verify_identity.fetch_clerk_user_identities",
            return_value=clerk_identities,
        ):
            created = client.post(
                "/v1/verify/integrations/slack/commands",
                content=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Slack-Request-Timestamp": ts,
                    "X-Slack-Signature": sig,
                },
            )
        assert created.status_code == 200, created.text
        text = created.json()["text"]
        assert "Verify request" in text
        assert "vrf_" in text
        assert "sent to the enrolled contact" in text
        assert "/v/" not in text
        assert "http://" not in text.lower()
        assert "https://" not in text.lower()
        rows = verify.list_requests(org_id)
        assert len(rows) == 1
        assert rows[0].action.origin is ActionOrigin.agent
        assert rows[0].requester_user_id == "user_dev"
        assert len(sender.calls) == 1
        assert "/v/" in str(sender.calls[0]["body"])

        # contact:vct_… in text also works without relying on the contact map alone.
        body_inline = (
            f"command=%2Fsecureai-verify&team_id=T_HOME&user_id=U_MEMBER"
            f"&trigger_id=trig_clerk_2"
            f"&text=pay+50+USD+to+ACME+acct+1111222233334444+contact%3A{contact_id}"
        ).encode()
        ts2, sig2 = _slack_sign("slack-secret", body_inline)
        with patch(
            "secureai_shared.verify_identity.fetch_clerk_user_identities",
            return_value=clerk_identities,
        ):
            inline = client.post(
                "/v1/verify/integrations/slack/commands",
                content=body_inline,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Slack-Request-Timestamp": ts2,
                    "X-Slack-Signature": sig2,
                },
            )
        assert inline.status_code == 200, inline.text
        inline_text = inline.json()["text"]
        assert "Verify request" in inline_text
        assert "/v/" not in inline_text
        assert len(verify.list_requests(org_id)) == 2


def test_email_inbound_clerk_mode_omits_approver_link(tmp_path: Path) -> None:
    """Clerk-mode inbound email must not return delivery.link to the webhook."""

    import json as _json

    pem = _attestation_pem()
    bootstrap, billing, _ = _stack(tmp_path / "boot")
    with bootstrap:
        org_id = _workspace(bootstrap)
        contact_id, _ = _enroll_contact(bootstrap, org_id, bootstrap.app.state.verify)
        verify = bootstrap.app.state.verify
        billing = bootstrap.app.state.billing

    clerk_identities = MemberIdentities(
        emails=frozenset({"ap@acme.example"}),
        phones=frozenset(),
    )

    def _clerk_email_app(*, from_address: str, smtp_host: str, sender=None):
        settings = make_settings(
            tmp_path,
            auth_mode="clerk",
            clerk_issuer="https://example.clerk.accounts.dev",
            clerk_secret_key="sk_test_intake",
            public_app_url="http://localhost:3000",
            attestation_private_key=pem,
            attestation_key_id="v1",
            quota_mode="unlimited",
            verify_delivery_provider="email",
            verify_email_from=from_address,
            verify_smtp_host=smtp_host,
            verify_account_hmac_secret="test-verify-hmac",
            verify_callback_provider="stub",
            email_inbound_webhook_secret="email-secret",
            email_inbound_address_org_map=_json.dumps(
                {"verify+acme@inbound.example": org_id}
            ),
            email_inbound_sender_member_map=_json.dumps(
                {"ap@acme.example": "user_dev"}
            ),
            email_inbound_sender_contact_map=_json.dumps(
                {"ap@acme.example": contact_id}
            ),
        )
        app = create_app(
            settings=settings,
            store=MemoryJobStore(),
            queue=MemoryJobQueue(),
            storage=FileSystemStorage(tmp_path),
            billing=billing,
            verify=verify,
            verify_delivery=EmailDeliveryProvider(
                from_address=from_address,
                smtp_host=smtp_host,
                sender=sender,
            ),
            verify_challenges=MemoryChallengeCache(),
        )
        app.state.attestation_key = load_attestation_key(pem, "v1")
        return TestClient(app)

    cases = (
        (
            "verify@secureai.example",
            "smtp.example.com",
            _RecordingEmailSender(),
            "sent",
            "<msg-clerk-sent@acme.example>",
        ),
        (
            "verify@secureai.example",
            "",
            None,
            "not_configured",
            "<msg-clerk-nosmtp@acme.example>",
        ),
        ("", "", None, "not_configured", "<msg-clerk-none@acme.example>"),
    )
    for from_address, smtp_host, sender, expected_status, message_id in cases:
        payload = {
            "to": "verify+acme@inbound.example",
            "from": "ap@acme.example",
            "dkim": "pass",
            "dkim_domain": "acme.example",
            "message_id": message_id,
            "subject": "Please verify",
            "text": "verify: pay 250 USD to VendorCo acct 5555666677778888",
        }
        raw = _json.dumps(payload).encode()
        ts, sig = _email_sign("email-secret", raw)
        client = _clerk_email_app(
            from_address=from_address, smtp_host=smtp_host, sender=sender
        )
        with client:
            with patch(
                "secureai_shared.verify_identity.fetch_clerk_user_identities",
                return_value=clerk_identities,
            ):
                created = client.post(
                    "/v1/verify/integrations/email/inbound",
                    content=raw,
                    headers={
                        "Content-Type": "application/json",
                        "X-Email-Timestamp": ts,
                        "X-Email-Signature": sig,
                    },
                )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["org_id"] == org_id
        assert body["action"]["origin"] == "agent"
        delivery = body.get("delivery") or {}
        assert delivery.get("link") is None
        assert delivery.get("status") == expected_status
        assert "/v/" not in created.text
        assert "http://localhost:3000/v/" not in created.text
        if sender is not None:
            assert len(sender.calls) == 1
            assert "/v/" in str(sender.calls[0]["body"])


def test_slack_clerk_mode_rejects_bad_signature(tmp_path: Path) -> None:
    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="clerk",
        clerk_issuer="https://example.clerk.accounts.dev",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="email",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
        slack_signing_secret="slack-secret",
        slack_team_org_map='{"T1":"org_x"}',
        slack_user_member_map='{"U1":"user_dev"}',
        slack_user_contact_map='{"U1":"vct_existing"}',
    )
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=MemoryBillingStore(),
        verify=MemoryVerifyStore(),
        verify_delivery=EmailDeliveryProvider(from_address="verify@secureai.example"),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    client = TestClient(app)
    with client:
        denied = client.post(
            "/v1/verify/integrations/slack/commands",
            content="text=pay+1+USD+to+A+acct+1111222233334444&team_id=T1&user_id=U1",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": "1700000000",
                "X-Slack-Signature": "v0=deadbeef",
            },
        )
        assert denied.status_code == 401


def test_slack_clerk_mode_not_configured_delivery_omits_approver_link(
    tmp_path: Path,
) -> None:
    """Empty VERIFY_EMAIL_FROM is not_configured; Slack still must omit /v/{token}."""

    import json as _json

    pem = _attestation_pem()
    bootstrap, billing, _ = _stack(tmp_path / "boot")
    with bootstrap:
        org_id = _workspace(bootstrap)
        contact_id, _ = _enroll_contact(bootstrap, org_id, bootstrap.app.state.verify)
        verify = bootstrap.app.state.verify
        billing = bootstrap.app.state.billing

    settings = make_settings(
        tmp_path,
        auth_mode="clerk",
        clerk_issuer="https://example.clerk.accounts.dev",
        clerk_secret_key="sk_test_intake",
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="unlimited",
        verify_delivery_provider="email",
        verify_email_from="",
        verify_account_hmac_secret="test-verify-hmac",
        verify_callback_provider="stub",
        slack_signing_secret="slack-secret",
        slack_team_org_map=_json.dumps({"T_HOME": org_id}),
        slack_user_member_map=_json.dumps({"U_MEMBER": "user_dev"}),
        slack_user_contact_map=_json.dumps({"U_MEMBER": contact_id}),
    )
    app = create_app(
        settings=settings,
        store=MemoryJobStore(),
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=EmailDeliveryProvider(from_address=""),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    clerk_identities = MemberIdentities(
        emails=frozenset({"ap@acme.example"}),
        phones=frozenset(),
    )
    client = TestClient(app)
    with client:
        body = (
            "command=%2Fsecureai-verify&team_id=T_HOME&user_id=U_MEMBER"
            "&trigger_id=trig_clerk_none"
            "&text=pay+100+USD+to+ACME+acct+1111222233334444"
        ).encode()
        ts, sig = _slack_sign("slack-secret", body)
        with patch(
            "secureai_shared.verify_identity.fetch_clerk_user_identities",
            return_value=clerk_identities,
        ):
            created = client.post(
                "/v1/verify/integrations/slack/commands",
                content=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Slack-Request-Timestamp": ts,
                    "X-Slack-Signature": sig,
                },
            )
        assert created.status_code == 200, created.text
        text = created.json()["text"]
        assert "Verify request" in text
        assert "not_configured" in text
        assert "/v/" not in text
        assert "http://" not in text.lower()
        assert "https://" not in text.lower()


def test_receipt_malformed_version_is_valid_false(tmp_path: Path) -> None:
    client, _billing, _verify = _stack(tmp_path)
    with client:
        checked = client.post(
            "/v1/verify/receipts/verify",
            json={
                "payload": '{"type":"secureai.verify.evidence","version":[]}',
                "signature": "dead",
                "key_id": "v1",
            },
        )
        assert checked.status_code == 200
        assert checked.json()["valid"] is False
        assert "version" in (checked.json().get("reason") or "")


def _enforce_stack(tmp_path: Path, *, subject: str = "user_dev", billing: MemoryBillingStore | None = None):
    """Quota-enforced stack so free plans hit the evidence 402 gate."""

    from secureai_shared.billing import MemoryBillingStore as Billing

    pem = _attestation_pem()
    settings = make_settings(
        tmp_path,
        auth_mode="dev",
        dev_subject=subject,
        public_app_url="http://localhost:3000",
        attestation_private_key=pem,
        attestation_key_id="v1",
        quota_mode="enforce",
        verify_delivery_provider="console",
        verify_account_hmac_secret="test-verify-hmac",
    )
    store = MemoryJobStore()
    billing = billing or Billing()
    verify = MemoryVerifyStore()
    app = create_app(
        settings=settings,
        store=store,
        queue=MemoryJobQueue(),
        storage=FileSystemStorage(tmp_path),
        billing=billing,
        verify=verify,
        verify_delivery=ConsoleDeliveryProvider(),
        verify_challenges=MemoryChallengeCache(),
    )
    app.state.attestation_key = load_attestation_key(pem, "v1")
    return TestClient(app), billing, verify


def _approve_payment(client: TestClient, org_id: str, verify: MemoryVerifyStore) -> str:
    contact_id, _ = _enroll_contact(client, org_id, verify)
    created = client.post(
        "/v1/verify/requests",
        headers={**AUTH, "X-Org-Id": org_id},
        json={
            "contact_id": contact_id,
            "action_type": "payment",
            "origin": "human",
            "amount": "10",
            "currency": "USD",
            "payee": "ACME",
            "account_number": "1111222233334444",
        },
    )
    assert created.status_code == 201, created.text
    token = created.json()["delivery"]["link"].rsplit("/", 1)[-1]
    request_id = created.json()["id"]
    with patch("app.verify_routes.authentication_options") as options_mock:
        options_mock.return_value = ({"challenge": "abc"}, "challenge_b64_test", "nonce_b64_test")
        assert client.post(f"/v1/verify/approve/{token}/options").status_code == 200
    with patch("app.verify_routes.verify_authentication", return_value=3):
        approved = client.post(
            f"/v1/verify/approve/{token}",
            json={"credential": {"id": "cred_test_001", "type": "public-key", "response": {}}},
        )
    assert approved.status_code == 200, approved.text
    return request_id


def test_free_plan_blocks_verify_evidence(tmp_path: Path) -> None:
    client, _billing, verify = _enforce_stack(tmp_path)
    with client:
        org_id = _workspace(client)
        request_id = _approve_payment(client, org_id, verify)
        headers = {**AUTH, "X-Org-Id": org_id}
        evidence = client.get(f"/v1/verify/requests/{request_id}/evidence", headers=headers)
        assert evidence.status_code == 402
        assert evidence.json()["detail"] == "Verify evidence requires a Pro or Team plan."
        pdf = client.get(f"/v1/verify/requests/{request_id}/evidence.pdf", headers=headers)
        assert pdf.status_code == 402
        assert pdf.json()["detail"] == "Verify evidence requires a Pro or Team plan."


def test_personal_pro_unlocks_verify_evidence_in_workspace(tmp_path: Path) -> None:
    from secureai_shared.billing import PlanUpdate

    billing = MemoryBillingStore()
    billing.apply_stripe_event(
        "evt_pro",
        "customer.subscription.updated",
        PlanUpdate(user_id="user_dev", org_id=None, plan="pro", status="active"),
    )
    client, billing, verify = _enforce_stack(tmp_path, billing=billing)
    with client:
        org_id = _workspace(client)
        # Workspace stays free; Pro lives on the personal account.
        summary = billing.org_summary(org_id, user_id="user_dev")
        assert summary is not None
        assert summary.plan == "free"
        request_id = _approve_payment(client, org_id, verify)
        headers = {**AUTH, "X-Org-Id": org_id}
        evidence = client.get(f"/v1/verify/requests/{request_id}/evidence", headers=headers)
        assert evidence.status_code == 200, evidence.text
        assert "secureai.verify.evidence" in evidence.json()["payload"]
        pdf = client.get(f"/v1/verify/requests/{request_id}/evidence.pdf", headers=headers)
        assert pdf.status_code == 200
        assert pdf.content[:4] == b"%PDF"


def test_workspace_team_unlocks_verify_evidence(tmp_path: Path) -> None:
    from secureai_shared.billing import PlanUpdate

    client, billing, verify = _enforce_stack(tmp_path)
    with client:
        org_id = _workspace(client)
        request_id = _approve_payment(client, org_id, verify)
        headers = {**AUTH, "X-Org-Id": org_id}
        blocked = client.get(f"/v1/verify/requests/{request_id}/evidence", headers=headers)
        assert blocked.status_code == 402
        billing.apply_stripe_event(
            "evt_team",
            "customer.subscription.updated",
            PlanUpdate(user_id=None, org_id=org_id, plan="team", status="active"),
        )
        evidence = client.get(f"/v1/verify/requests/{request_id}/evidence", headers=headers)
        assert evidence.status_code == 200, evidence.text
        pdf = client.get(f"/v1/verify/requests/{request_id}/evidence.pdf", headers=headers)
        assert pdf.status_code == 200
        assert pdf.content[:4] == b"%PDF"


def test_teammate_without_pro_stays_blocked_when_owner_has_pro(tmp_path: Path) -> None:
    from secureai_shared.billing import PlanUpdate

    billing = MemoryBillingStore()
    billing.apply_stripe_event(
        "evt_owner_pro",
        "customer.subscription.updated",
        PlanUpdate(user_id="user_dev", org_id=None, plan="pro", status="active"),
    )
    owner, billing, verify = _enforce_stack(tmp_path, billing=billing)
    member, _, _ = _enforce_stack(tmp_path / "member", subject="user_member", billing=billing)
    with owner, member:
        org_id = _workspace(owner)
        added = owner.post(
            f"/v1/orgs/{org_id}/members",
            headers=AUTH,
            json={"user_id": "user_member"},
        )
        assert added.status_code == 201, added.text
        request_id = _approve_payment(owner, org_id, verify)
        headers = {**AUTH, "X-Org-Id": org_id}
        assert owner.get(f"/v1/verify/requests/{request_id}/evidence", headers=headers).status_code == 200
        blocked = member.get(f"/v1/verify/requests/{request_id}/evidence", headers=headers)
        assert blocked.status_code == 402
        assert blocked.json()["detail"] == "Verify evidence requires a Pro or Team plan."


def test_canceled_personal_pro_blocks_verify_evidence(tmp_path: Path) -> None:
    from secureai_shared.billing import PlanUpdate

    billing = MemoryBillingStore()
    billing.apply_stripe_event(
        "evt_pro",
        "customer.subscription.updated",
        PlanUpdate(user_id="user_dev", org_id=None, plan="pro", status="active"),
    )
    billing.apply_stripe_event(
        "evt_cancel",
        "customer.subscription.updated",
        PlanUpdate(user_id="user_dev", org_id=None, plan="free", status="canceled"),
    )
    client, _billing, verify = _enforce_stack(tmp_path, billing=billing)
    with client:
        org_id = _workspace(client)
        request_id = _approve_payment(client, org_id, verify)
        blocked = client.get(
            f"/v1/verify/requests/{request_id}/evidence",
            headers={**AUTH, "X-Org-Id": org_id},
        )
        assert blocked.status_code == 402
