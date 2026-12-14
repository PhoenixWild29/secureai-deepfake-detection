"""WebAuthn helpers for SecureAI Verify enroll and approve.

Challenges for approval are bound to the request's payload digest so a
tampered amount cannot satisfy the stored challenge.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import bytes_to_base64url, base64url_to_bytes
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)


class WebAuthnError(ValueError):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class RelyingParty:
    id: str
    name: str
    origins: tuple[str, ...]


def relying_party_from_settings(
    *,
    public_app_url: str,
    cors_origins: tuple[str, ...] = (),
) -> RelyingParty:
    """Build the WebAuthn RP from ``PUBLIC_APP_URL`` only.

    ``cors_origins`` is accepted for call-site compatibility but is not used
    as an allowed WebAuthn origin. Passkey assertions must match the app
    origin / rpId derived from ``PUBLIC_APP_URL``.
    """

    del cors_origins
    parsed = urlparse(public_app_url)
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise WebAuthnError("PUBLIC_APP_URL must include a hostname for WebAuthn")
    origin = public_app_url.rstrip("/")
    return RelyingParty(id=host, name="SecureAI Verify", origins=(origin,))


def bound_challenge(*, payload_sha256: str, nonce: bytes | None = None) -> bytes:
    """32-byte challenge derived from the canonical payload digest and a nonce."""

    material = nonce if nonce is not None else hashlib.sha256(payload_sha256.encode("utf-8")).digest()[:16]
    return hashlib.sha256(f"{payload_sha256}:".encode("utf-8") + material).digest()


def registration_options(
    *,
    rp: RelyingParty,
    user_id: str,
    user_name: str,
    user_display_name: str,
) -> tuple[dict[str, Any], str]:
    options = generate_registration_options(
        rp_id=rp.id,
        rp_name=rp.name,
        user_id=user_id.encode("utf-8"),
        user_name=user_name,
        user_display_name=user_display_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    body = json.loads(options_to_json(options))
    return body, bytes_to_base64url(options.challenge)


def verify_registration(
    *,
    rp: RelyingParty,
    credential: dict[str, Any],
    expected_challenge_b64: str,
) -> tuple[str, str, int, str | None, list[str]]:
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(expected_challenge_b64),
            expected_rp_id=rp.id,
            expected_origin=rp.origins[0] if len(rp.origins) == 1 else list(rp.origins),
            require_user_verification=True,
        )
    except Exception as exc:
        raise WebAuthnError("Passkey registration failed") from exc
    credential_id = bytes_to_base64url(verified.credential_id)
    public_key = base64.b64encode(verified.credential_public_key).decode("ascii")
    raw_transports = credential.get("response", {}).get("transports") if isinstance(credential, dict) else None
    transports: list[str] = []
    if isinstance(raw_transports, list):
        transports = [str(item) for item in raw_transports if item]
    aaguid = verified.aaguid
    return credential_id, public_key, int(verified.sign_count), aaguid, transports


def authentication_options(
    *,
    rp: RelyingParty,
    credential_id_b64: str,
    payload_sha256: str,
) -> tuple[dict[str, Any], str, str]:
    """Return WebAuthn options, challenge_b64, and the raw nonce_b64.

    The nonce is persisted so an auditor can recompute
    ``SHA-256(payload_sha256 || ":" || nonce)`` and match ``challenge_b64``.
    """

    import secrets

    nonce = secrets.token_bytes(16)
    challenge = bound_challenge(payload_sha256=payload_sha256, nonce=nonce)
    options = generate_authentication_options(
        rp_id=rp.id,
        challenge=challenge,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(credential_id_b64)),
        ],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    body = json.loads(options_to_json(options))
    return body, bytes_to_base64url(options.challenge), bytes_to_base64url(nonce)


def verify_authentication(
    *,
    rp: RelyingParty,
    credential: dict[str, Any],
    expected_challenge_b64: str,
    credential_public_key_b64: str,
    credential_current_sign_count: int,
) -> int:
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(expected_challenge_b64),
            expected_rp_id=rp.id,
            expected_origin=rp.origins[0] if len(rp.origins) == 1 else list(rp.origins),
            credential_public_key=base64.b64decode(credential_public_key_b64),
            credential_current_sign_count=credential_current_sign_count,
            require_user_verification=True,
        )
    except Exception as exc:
        raise WebAuthnError("Passkey assertion failed") from exc
    return int(verified.new_sign_count)
