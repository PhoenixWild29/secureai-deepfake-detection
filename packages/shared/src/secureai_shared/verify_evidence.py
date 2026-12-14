"""Compliance evidence receipts for SecureAI Verify.

Signed receipts embed procedure version, contact source, vendor confirmation,
step timestamps, and enough passkey material for independent assertion checks.
This module never claims insurer acceptance.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Mapping

from secureai_shared.attestation import ALGORITHM, AttestationKey, canonical_json, iso_utc
from secureai_shared.verify_action import VerifyAction, action_dict, payload_sha256

EVIDENCE_TYPE = "secureai.verify.evidence"
EVIDENCE_VERSION = 3
# Accept current and prior Verify evidence versions; never job attestations.
KNOWN_EVIDENCE_VERSIONS = frozenset({2, 3})


def sha256_hex(raw: bytes | str) -> str:
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def assertion_material(credential: Mapping[str, Any]) -> dict[str, str | None]:
    """Extract credential id and hashes needed to audit the passkey step."""

    response = credential.get("response") if isinstance(credential.get("response"), dict) else {}
    authenticator_data = response.get("authenticatorData")
    client_data = response.get("clientDataJSON")
    credential_id = credential.get("id") or credential.get("rawId")
    return {
        "credential_id": str(credential_id) if credential_id else None,
        "authenticator_data_sha256": (
            sha256_hex(_b64url_or_raw(authenticator_data)) if authenticator_data else None
        ),
        "client_data_json_sha256": (
            sha256_hex(_b64url_or_raw(client_data)) if client_data else None
        ),
    }


def _b64url_or_raw(value: object) -> bytes:
    import base64

    if isinstance(value, bytes):
        return value
    text = str(value)
    padded = text + "=" * ((4 - len(text) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        return text.encode("utf-8")


def build_compliance_evidence(
    *,
    request_id: str,
    org_id: str,
    contact_id: str,
    action: VerifyAction,
    action_payload: str,
    decided_at: datetime,
    procedure_key: str | None,
    procedure_version: int | None,
    contact_source: str,
    contact_created_by: str,
    contact_created_at: datetime,
    contact_enrolled_at: datetime | None,
    confirmation_channel: str,
    request_created_at: datetime,
    challenge_issued_at: datetime | None,
    callback_fallback: Mapping[str, Any] | None,
    passkey: Mapping[str, Any] | None,
    rp_id: str | None,
    origin: str | None,
    challenge_b64: str | None = None,
    challenge_nonce_b64: str | None = None,
    plaid_ownership: Mapping[str, Any] | None = None,
    initiator_mode: str | None = None,
) -> str:
    """Build the canonical JSON string that is Ed25519-signed."""

    digest = payload_sha256(action_payload)
    # Server-derived: agent origin ⇒ agent initiator_mode (api_key / intake).
    mode = initiator_mode or (
        "agent" if getattr(action, "origin", None) is not None
        and str(getattr(action.origin, "value", action.origin)) == "agent"
        else "human"
    )
    body: dict[str, Any] = {
        "type": EVIDENCE_TYPE,
        "version": EVIDENCE_VERSION,
        "request_id": request_id,
        "org_id": org_id,
        "contact_id": contact_id,
        "status": "approved",
        "initiator_mode": mode,
        "action": action_dict(action),
        "action_payload_sha256": digest,
        "procedure": {
            "key": procedure_key,
            "version": procedure_version,
        },
        "contact_source": {
            "source": contact_source,
            "enrolled_by": contact_created_by,
            "contact_created_at": iso_utc(contact_created_at),
            "enrolled_at": iso_utc(contact_enrolled_at) if contact_enrolled_at else None,
        },
        "confirmation": {
            "confirmed_by_contact_id": contact_id,
            "requester_user_id": action.initiator_id,
            "channel": confirmation_channel,
            "confirmed_at": iso_utc(decided_at),
        },
        "timestamps": {
            "request_created_at": iso_utc(request_created_at),
            "contact_enrolled_at": iso_utc(contact_enrolled_at) if contact_enrolled_at else None,
            "challenge_issued_at": iso_utc(challenge_issued_at) if challenge_issued_at else None,
            "approved_at": iso_utc(decided_at),
            "callback_triggered_at": (
                callback_fallback.get("triggered_at") if callback_fallback else None
            ),
            "callback_completed_at": (
                callback_fallback.get("completed_at") if callback_fallback else None
            ),
        },
        "passkey": None,
        "callback_fallback": dict(callback_fallback) if callback_fallback else None,
        "plaid_ownership": dict(plaid_ownership) if plaid_ownership else None,
        "approved_at": iso_utc(decided_at),
    }
    if passkey is not None:
        body["passkey"] = {
            "credential_id": passkey.get("credential_id"),
            "challenge_b64": challenge_b64 or passkey.get("challenge_b64"),
            "challenge_nonce_b64": challenge_nonce_b64 or passkey.get("challenge_nonce_b64"),
            "authenticator_data_sha256": passkey.get("authenticator_data_sha256"),
            "client_data_json_sha256": passkey.get("client_data_json_sha256"),
            "rp_id": rp_id,
            "origin": origin,
        }
    return canonical_json(body)


def verify_evidence_signature(
    *,
    key: AttestationKey,
    payload: str,
    signature: str,
    key_id: str | None = None,
) -> bool:
    return key.verify(payload, signature, key_id=key_id)


def validate_evidence_receipt(payload: str) -> tuple[bool, str | None]:
    """Structural checks for a Verify evidence receipt (before signature verify).

    Rejects job attestations and other signed payloads that share the Ed25519
    key. Recomputes ``action_payload_sha256`` from the embedded action object.
    """

    from secureai_shared.verify_action import (
        canonical_action_payload,
        parse_action,
        payload_sha256 as action_digest,
    )

    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return False, "payload is not valid JSON"
    if not isinstance(data, dict):
        return False, "evidence payload must be a JSON object"
    if data.get("type") != EVIDENCE_TYPE:
        return False, "evidence type mismatch"
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        return False, "evidence version unsupported"
    if version not in KNOWN_EVIDENCE_VERSIONS:
        return False, "evidence version unsupported"
    action_raw = data.get("action")
    if not isinstance(action_raw, dict):
        return False, "action object missing"
    try:
        action = parse_action(action_raw)
        expected = action_digest(canonical_action_payload(action))
    except Exception:
        return False, "action object invalid"
    claimed = data.get("action_payload_sha256")
    if not isinstance(claimed, str) or not claimed:
        return False, "action_payload_sha256 missing"
    if not hmac_compare(expected, claimed):
        return False, "action_payload_sha256 mismatch"
    # v3+ embeds the WebAuthn challenge nonce; recompute the bound challenge.
    if version >= 3:
        passkey = data.get("passkey")
        if isinstance(passkey, dict):
            nonce_b64 = passkey.get("challenge_nonce_b64")
            challenge_b64 = passkey.get("challenge_b64")
            if nonce_b64 and challenge_b64:
                if not _challenge_matches_nonce(
                    payload_sha256=expected,
                    nonce_b64=str(nonce_b64),
                    challenge_b64=str(challenge_b64),
                ):
                    return False, "challenge nonce mismatch"
    return True, None


def _challenge_matches_nonce(
    *,
    payload_sha256: str,
    nonce_b64: str,
    challenge_b64: str,
) -> bool:
    """Recompute sha256(f\"{digest}:\" + nonce) and compare to challenge_b64."""

    import base64
    import hmac as _hmac

    try:
        padded = nonce_b64 + "=" * ((4 - len(nonce_b64) % 4) % 4)
        nonce = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        return False
    expected = hashlib.sha256(f"{payload_sha256}:".encode("utf-8") + nonce).digest()
    expected_b64 = base64.urlsafe_b64encode(expected).decode("ascii").rstrip("=")
    return _hmac.compare_digest(expected_b64, challenge_b64.rstrip("="))


def hmac_compare(left: str, right: str) -> bool:
    import hmac as _hmac

    return _hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def parse_evidence_payload(payload: str) -> dict[str, Any]:
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("evidence payload must be a JSON object")
    if data.get("type") != EVIDENCE_TYPE:
        raise ValueError("evidence type mismatch")
    if data.get("version") not in KNOWN_EVIDENCE_VERSIONS:
        raise ValueError("evidence version unsupported")
    return data


def evidence_algorithm() -> str:
    return ALGORITHM
