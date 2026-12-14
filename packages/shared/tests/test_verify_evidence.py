"""Compliance evidence receipts include procedure, contact source, and passkey material."""

from datetime import datetime, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from secureai_shared.attestation import load_attestation_key
from secureai_shared.verify_action import ActionOrigin, build_payment_action, canonical_action_payload
from secureai_shared.verify_evidence import (
    assertion_material,
    build_compliance_evidence,
    parse_evidence_payload,
    verify_evidence_signature,
)


def _pem() -> str:
    key = Ed25519PrivateKey.generate()
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


def test_compliance_evidence_embeds_required_fields_and_challenge_nonce() -> None:
    action = build_payment_action(
        request_id="vrf_evidence001",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="100",
        currency="USD",
        payee="ACME",
        account_number="12345678901234",
        account_pepper="pepper",
    )
    payload = canonical_action_payload(action)
    stamp = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    evidence = build_compliance_evidence(
        request_id=action.request_id,
        org_id="org_test",
        contact_id="vct_test",
        action=action,
        action_payload=payload,
        decided_at=stamp,
        procedure_key="default",
        procedure_version=1,
        contact_source="vendor_master",
        contact_created_by="user_admin",
        contact_created_at=stamp,
        contact_enrolled_at=stamp,
        confirmation_channel="passkey",
        request_created_at=stamp,
        challenge_issued_at=stamp,
        callback_fallback=None,
        passkey={
            "credential_id": "cred_abc",
            "authenticator_data_sha256": "a" * 64,
            "client_data_json_sha256": "b" * 64,
        },
        rp_id="localhost",
        origin="http://localhost:3000",
        challenge_b64="challenge_nonce_b64",
    )
    body = parse_evidence_payload(evidence)
    assert body["version"] == 3
    assert body["procedure"] == {"key": "default", "version": 1}
    assert body["contact_source"]["source"] == "vendor_master"
    assert body["contact_source"]["enrolled_by"] == "user_admin"
    assert body["confirmation"]["channel"] == "passkey"
    assert body["passkey"]["credential_id"] == "cred_abc"
    assert body["passkey"]["challenge_b64"] == "challenge_nonce_b64"
    assert body["passkey"]["authenticator_data_sha256"] == "a" * 64
    assert body["passkey"]["client_data_json_sha256"] == "b" * 64
    assert body["passkey"]["rp_id"] == "localhost"
    assert body["passkey"]["origin"] == "http://localhost:3000"
    assert "insurer" not in evidence.lower()

    key = load_attestation_key(_pem(), "v1")
    signature = key.sign(evidence)
    assert verify_evidence_signature(key=key, payload=evidence, signature=signature, key_id="v1")
    assert not verify_evidence_signature(key=key, payload=evidence, signature=signature, key_id="other")
    from secureai_shared.verify_evidence import validate_evidence_receipt

    ok, reason = validate_evidence_receipt(evidence)
    assert ok and reason is None


def test_validate_evidence_receipt_rejects_non_int_version() -> None:
    from secureai_shared.attestation import canonical_json
    from secureai_shared.verify_evidence import validate_evidence_receipt

    ok, reason = validate_evidence_receipt(
        canonical_json({"type": "secureai.verify.evidence", "version": []})
    )
    assert ok is False
    assert reason == "evidence version unsupported"


def test_validate_evidence_receipt_rejects_job_attestation_type() -> None:
    from secureai_shared.attestation import canonical_json
    from secureai_shared.verify_evidence import validate_evidence_receipt

    jobish = canonical_json(
        {
            "type": "secureai.job.attestation",
            "version": 1,
            "job_id": "job_1",
            "action": {
                "version": 1,
                "action_type": "payment",
                "origin": "human",
                "initiator_id": "u",
                "request_id": "vrf_x",
                "parameters": {
                    "amount": "1",
                    "currency": "USD",
                    "payee": "A",
                    "account_last4": "1234",
                    "account_hash": "a" * 64,
                },
                "display_summary": "Pay A 1 USD to account ending 1234",
            },
            "action_payload_sha256": "b" * 64,
        }
    )
    ok, reason = validate_evidence_receipt(jobish)
    assert ok is False
    assert reason == "evidence type mismatch"


def test_validate_evidence_receipt_rejects_action_hash_mismatch() -> None:
    from secureai_shared.verify_evidence import validate_evidence_receipt

    action = build_payment_action(
        request_id="vrf_evidence002",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="100",
        currency="USD",
        payee="ACME",
        account_number="12345678901234",
        account_pepper="pepper",
    )
    stamp = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    evidence = build_compliance_evidence(
        request_id=action.request_id,
        org_id="org_test",
        contact_id="vct_test",
        action=action,
        action_payload=canonical_action_payload(action),
        decided_at=stamp,
        procedure_key="default",
        procedure_version=1,
        contact_source="manual_entry",
        contact_created_by="user_admin",
        contact_created_at=stamp,
        contact_enrolled_at=stamp,
        confirmation_channel="passkey",
        request_created_at=stamp,
        challenge_issued_at=stamp,
        callback_fallback=None,
        passkey=None,
        rp_id=None,
        origin=None,
    )
    tampered = evidence.replace('"amount":"100"', '"amount":"999"', 1)
    ok, reason = validate_evidence_receipt(tampered)
    assert ok is False
    assert reason == "action_payload_sha256 mismatch"


def test_assertion_material_hashes_response_fields() -> None:
    material = assertion_material(
        {
            "id": "cred_1",
            "response": {
                "authenticatorData": "AQID",
                "clientDataJSON": "BQYH",
            },
        }
    )
    assert material["credential_id"] == "cred_1"
    assert material["authenticator_data_sha256"]
    assert material["client_data_json_sha256"]
    assert material["authenticator_data_sha256"] != material["client_data_json_sha256"]
