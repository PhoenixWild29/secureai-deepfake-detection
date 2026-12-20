"""SecureAI Verify: enroll contacts, request approvals, issue evidence."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.responses import Response as FastAPIResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.auth import require_user
from app.tenancy import active_org, ensure_api_key_org
from app.verify_pdf import render_verify_evidence_pdf
from app.verify_webauthn import (
    WebAuthnError,
    authentication_options,
    registration_options,
    relying_party_from_settings,
    verify_authentication,
    verify_registration,
)
from secureai_shared.attestation import (
    ALGORITHM,
    NOT_CONFIGURED,
    AttestationKey,
    may_issue_attestation,
)
from secureai_shared.billing import effective_plan
from secureai_shared.models import AuthContext
from secureai_shared.proxy import client_ip_from_headers, parse_trusted_proxies
from secureai_shared.verify_action import (
    ActionOrigin,
    ActionType,
    VerifyActionError,
    build_bank_change_action,
    build_payment_action,
    canonical_action_payload,
    parse_action,
    payload_sha256,
)
from secureai_shared.verify_callback import mint_callback_code
from secureai_shared.verify_evidence import (
    assertion_material,
    build_compliance_evidence,
    validate_evidence_receipt,
    verify_evidence_signature,
)
from secureai_shared.verify_store import (
    CallbackStatus,
    ContactSource,
    ContactStatus,
    RequestStatus,
    VerifyConflict,
    VerifyNotFound,
    hash_token,
    new_request_id,
    public_action,
    utcnow,
)

logger = logging.getLogger("secureai.api.verify")

router = APIRouter()

_MANAGERS = frozenset({"owner", "admin"})
_NAME = re.compile(r"^[\w .,'-]{1,120}$", re.UNICODE)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+?[0-9][0-9\s.-]{6,30}$")


class DeliveryView(BaseModel):
    provider: str
    status: str
    link: str | None = None
    detail: str | None = None


class ContactCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    contact_source: Literal["vendor_master", "prior_invoice", "manual_entry", "other"] = "manual_entry"


class ContactView(BaseModel):
    id: str
    org_id: str
    display_name: str
    email: str | None
    phone: str | None
    status: str
    contact_source: str
    enrolled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    delivery: DeliveryView | None = None


class ProcedureUpsert(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20_000)
    procedure_key: str = Field(default="default", min_length=1, max_length=64)


class ProcedureView(BaseModel):
    id: str
    org_id: str
    procedure_key: str
    version: int
    title: str
    body: str
    created_by: str
    created_at: datetime


class ReceiptVerifyBody(BaseModel):
    payload: str = Field(min_length=1, max_length=200_000)
    signature: str = Field(min_length=1, max_length=512)
    key_id: str | None = Field(default=None, max_length=64)


class ReceiptVerifyResult(BaseModel):
    valid: bool
    reason: str | None = None
    key_id: str | None = None
    algorithm: str | None = None
    public_key: str | None = None


class CallbackTriggerView(BaseModel):
    request_id: str
    status: str
    callback_status: str
    provider: str | None = None
    detail: str | None = None
    # Dev console only.
    code: str | None = None


class CallbackCompleteBody(BaseModel):
    code: str = Field(min_length=4, max_length=12)


class RequestCreate(BaseModel):
    contact_id: str = Field(min_length=1, max_length=32)
    action_type: Literal["payment", "bank_change"]
    # Client may request agent labeling; api_key credentials always become agent
    # on the server. Clients cannot force human when the credential is an agent.
    origin: Literal["human", "agent"] = "human"
    amount: str | None = Field(default=None, max_length=32)
    currency: str | None = Field(default=None, max_length=3)
    payee: str | None = Field(default=None, max_length=200)
    vendor: str | None = Field(default=None, max_length=200)
    account_number: str = Field(min_length=4, max_length=64)
    previous_account_last4: str | None = Field(default=None, min_length=4, max_length=4)
    plaid_override: bool = False


def _server_action_origin(user: AuthContext, claimed: str) -> ActionOrigin:
    """Derive action origin from the credential, never trust agent→human claims.

    API keys are always ``agent``. Session/dev/clerk subjects may label a request
    ``agent`` (stricter); a claimed ``human`` is honored only for non-api_key
    credentials. Intake always forces ``agent`` at the intake handlers.
    """

    if user.mode == "api_key":
        return ActionOrigin.agent
    if claimed == ActionOrigin.agent.value:
        return ActionOrigin.agent
    return ActionOrigin.human


def _member_identity_map(request: Request) -> dict:
    from secureai_shared.verify_identity import parse_member_identities

    raw = getattr(request.app.state.settings, "verify_member_identities", "") or ""
    try:
        return parse_member_identities(raw)
    except (RuntimeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=503, detail="VERIFY_MEMBER_IDENTITIES is invalid"
        ) from exc


def _resolve_identities_for_create(
    request: Request, *, subject: str
):
    """Fail-closed identity resolution at request create (Clerk or AUTH_MODE=dev)."""

    from secureai_shared.verify_identity import (
        IdentityResolutionError,
        resolve_requester_identities_for_create,
    )

    settings = request.app.state.settings
    try:
        return resolve_requester_identities_for_create(
            subject=subject,
            auth_mode=settings.auth_mode,
            clerk_secret_key=getattr(settings, "clerk_secret_key", "") or "",
            configured=_member_identity_map(request),
        )
    except IdentityResolutionError as exc:
        raise HTTPException(status_code=503, detail=exc.detail) from exc


def _identities_from_request_snapshot(row: object):
    from secureai_shared.verify_identity import MemberIdentities

    raw = getattr(row, "requester_identities_json", None)
    identities = MemberIdentities.from_json(raw if isinstance(raw, str) else None)
    if identities.is_empty():
        raise HTTPException(
            status_code=409,
            detail=(
                "This request has no requester identity snapshot; "
                "self-approval cannot be checked fail-closed"
            ),
        )
    return identities


def _refuse_self_approve(
    request: Request,
    *,
    contact: object,
    identities: object,
    org_id: str | None = None,
) -> None:
    """Refuse when the contact's identity belongs to the requester snapshot."""

    from secureai_shared.verify_identity import contact_matches_requester

    org_contacts = None
    if org_id:
        org_contacts = request.app.state.verify.list_contacts(org_id)
    if contact_matches_requester(
        contact=contact, identities=identities, org_contacts=org_contacts
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "This contact's email, phone, or passkey belongs to the requester. "
                "Choose a vendor contact that is a different person."
            ),
        )


def _org_known_latin_names(request: Request, *, org_id: str) -> frozenset[str]:
    """Latin tokens from org contacts and recent payees/vendors for confusable checks."""

    from secureai_shared.verify_action import latin_name_tokens

    names: set[str] = set()
    store = request.app.state.verify
    for contact in store.list_contacts(org_id):
        names |= set(latin_name_tokens(getattr(contact, "display_name", "") or ""))
    for row in store.list_requests(org_id, limit=100):
        params = getattr(getattr(row, "action", None), "parameters", None) or {}
        for key in ("payee", "vendor"):
            value = params.get(key)
            if isinstance(value, str):
                names |= set(latin_name_tokens(value))
    return frozenset(names)


def _limit_intake(
    request: Request, *, bucket: str, workspace: str | None = None
) -> None:
    """Rate-limit intake by workspace (primary) and client IP (secondary)."""

    host = _client_host(request)
    if workspace:
        key = f"intake:{bucket}:org:{workspace}"
        if not request.app.state.limiter.allow("verify", key):
            raise HTTPException(status_code=429, detail="Too many requests")
    if not request.app.state.limiter.allow("verify", f"intake:{bucket}:ip:{host}"):
        raise HTTPException(status_code=429, detail="Too many requests")


def _require_plaid_override_actor(
    request: Request, user: AuthContext, org_id: str, *, role: str
) -> str:
    """Plaid override is owner/admin session only — never an API key."""

    if user.mode == "api_key":
        raise HTTPException(
            status_code=403,
            detail="Plaid override requires a signed-in owner or admin session, not an API key",
        )
    if role not in _MANAGERS:
        raise HTTPException(
            status_code=403,
            detail="Plaid override requires an owner or admin session",
        )
    return user.subject


class ActionView(BaseModel):
    version: int
    action_type: str
    origin: str
    initiator_id: str
    request_id: str
    parameters: dict[str, Any]
    display_summary: str


class CallbackFallbackView(BaseModel):
    provider: str | None = None
    status: str
    triggered_at: datetime | None = None
    completed_at: datetime | None = None
    attempts: int = 0
    guess_failures: int = 0


class RequestView(BaseModel):
    id: str
    org_id: str
    contact_id: str
    requester_user_id: str
    status: str
    action: ActionView
    payload_sha256: str
    approve_token_expires_at: datetime
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
    delivery: DeliveryView | None = None
    has_evidence: bool = False
    callback_fallback: CallbackFallbackView | None = None


class EvidenceView(BaseModel):
    request_id: str
    org_id: str
    status: str
    action: ActionView
    payload: str
    payload_sha256: str
    signature: str
    key_id: str
    algorithm: str
    decided_at: datetime | None
    created_at: datetime


class PublicApproveView(BaseModel):
    request_id: str
    status: str
    action: ActionView
    expires_at: datetime
    contact_name: str
    callback_status: str = CallbackStatus.none.value
    callback_provider: str | None = None
    plaid_ownership_status: str | None = None
    plaid_ownership_detail: str | None = None


class PublicEnrollView(BaseModel):
    contact_id: str
    display_name: str
    status: str
    expires_at: datetime | None


class PublicDecisionView(BaseModel):
    """Scrubbed approve/deny response for the token holder."""

    request_id: str
    status: str
    action: ActionView
    decided_at: datetime | None


class DenyBody(BaseModel):
    note: str | None = Field(default=None, max_length=400)


class CredentialBody(BaseModel):
    credential: dict[str, Any]


def _peer_host(request: Request) -> str:
    client = request.client
    if client is None or not client.host:
        return "unknown"
    return client.host


def _client_host(request: Request) -> str:
    """Public rate-limit identity: real client IP behind a trusted proxy."""

    settings = request.app.state.settings
    trusted = parse_trusted_proxies(settings.trusted_proxy_ips)
    return client_ip_from_headers(
        peer=_peer_host(request),
        forwarded_for=request.headers.get("x-forwarded-for"),
        trusted_proxies=trusted,
    )


def _public_rate_key(request: Request, token: str | None = None) -> str:
    ip = _client_host(request)
    if token:
        return f"{ip}:{hash_token(token)[:12]}"
    return ip


def _limit_public(request: Request, token: str | None = None) -> None:
    if not request.app.state.limiter.allow("verify_public", _public_rate_key(request, token)):
        raise HTTPException(status_code=429, detail="Too many requests")


def _limit_authed(request: Request, user: AuthContext) -> None:
    if not request.app.state.limiter.allow("verify", user.subject):
        raise HTTPException(status_code=429, detail="Too many requests")


def _require_workspace(request: Request, user: AuthContext) -> tuple[str, str]:
    org_id = active_org(request, user)
    if org_id is None:
        raise HTTPException(
            status_code=400,
            detail="Select a workspace. Verify belongs to a workspace, not a personal account.",
        )
    ensure_api_key_org(user, org_id)
    role = request.app.state.billing.membership(org_id, user.subject)
    if role is None:
        raise HTTPException(status_code=403, detail="Not a member of this workspace")
    return org_id, role


def _clean_name(value: str) -> str:
    cleaned = value.strip()
    if _NAME.fullmatch(cleaned) is None:
        raise HTTPException(status_code=400, detail="display_name must be 1 to 120 characters")
    return cleaned


def _clean_email(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if _EMAIL.fullmatch(cleaned) is None or len(cleaned) > 255:
        raise HTTPException(status_code=400, detail="email is invalid")
    return cleaned


def _clean_phone(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if _PHONE.fullmatch(cleaned) is None:
        raise HTTPException(status_code=400, detail="phone is invalid")
    return cleaned


def _rp(request: Request):
    settings = request.app.state.settings
    try:
        return relying_party_from_settings(public_app_url=settings.public_app_url)
    except WebAuthnError as exc:
        raise HTTPException(status_code=503, detail=exc.detail) from exc


def _require_dev_console_delivery(request: Request) -> None:
    """Authenticated Verify create is local-only until a real delivery provider ships.

    Slack/email intake uses ``_require_intake_create_allowed`` instead so a signed
    production command can create while AUTH_MODE stays clerk.
    """

    settings = request.app.state.settings
    if settings.auth_mode == "dev" and settings.verify_delivery_provider == "console":
        return
    raise HTTPException(
        status_code=503,
        detail=(
            "Verify create requires AUTH_MODE=dev and VERIFY_DELIVERY_PROVIDER=console "
            "until a production delivery provider is configured"
        ),
    )


def _require_intake_create_allowed(request: Request) -> None:
    """Allow signed Slack/email intake create under clerk + email/twilio stubs.

    Console delivery remains AUTH_MODE=dev only. Authenticated
    ``POST /v1/verify/contacts`` and ``POST /v1/verify/requests`` keep the
    stricter ``_require_dev_console_delivery`` gate.
    """

    settings = request.app.state.settings
    if settings.auth_mode == "dev" and settings.verify_delivery_provider == "console":
        return
    if settings.verify_delivery_provider in {"email", "twilio"}:
        return
    raise HTTPException(
        status_code=503,
        detail=(
            "Verify intake create requires AUTH_MODE=dev with console delivery, "
            "or VERIFY_DELIVERY_PROVIDER=email|twilio while AUTH_MODE=clerk"
        ),
    )


def _delivery_view(request: Request, result: object) -> DeliveryView:
    settings = request.app.state.settings
    allow_link = settings.auth_mode == "dev" and settings.verify_delivery_provider == "console"
    raw_link = getattr(result, "link", None)
    return DeliveryView(
        provider=getattr(result, "provider"),
        status=getattr(result, "status"),
        link=raw_link if allow_link else None,
        detail=getattr(result, "detail"),
    )


def _intake_delivery_view(request: Request, result: object) -> DeliveryView:
    """Intake may surface the approve link when outbound delivery is only stubbed.

    Authenticated create paths keep stripping links in clerk mode. Signed Slack
    ephemeral replies need the URL until a real email/SMS provider ships.
    """

    settings = request.app.state.settings
    status = getattr(result, "status", "") or ""
    allow_link = (
        settings.auth_mode == "dev" and settings.verify_delivery_provider == "console"
    ) or status in {"stubbed", "not_configured"}
    raw_link = getattr(result, "link", None)
    return DeliveryView(
        provider=getattr(result, "provider"),
        status=status,
        link=raw_link if allow_link else None,
        detail=getattr(result, "detail"),
    )


def _assert_payload_integrity(row: object, *, require_challenge: bool = False) -> str:
    """Recompute digests so a tampered amount/account cannot ride an old challenge."""

    action = row.action  # type: ignore[attr-defined]
    recomputed = payload_sha256(canonical_action_payload(action))
    from_canonical = payload_sha256(row.canonical_payload)  # type: ignore[attr-defined]
    stored = row.payload_sha256  # type: ignore[attr-defined]
    if recomputed != stored or from_canonical != stored:
        raise HTTPException(status_code=409, detail="Request payload integrity check failed")
    if require_challenge:
        challenge_digest = row.challenge_payload_sha256  # type: ignore[attr-defined]
        if challenge_digest != stored:
            raise HTTPException(status_code=409, detail="Challenge is not bound to this request payload")
    return stored


def _contact_view(contact: object, delivery: DeliveryView | None = None) -> ContactView:
    source = getattr(contact, "contact_source", ContactSource.manual_entry)
    source_value = source.value if hasattr(source, "value") else str(source)
    return ContactView(
        id=contact.id,  # type: ignore[attr-defined]
        org_id=contact.org_id,  # type: ignore[attr-defined]
        display_name=contact.display_name,  # type: ignore[attr-defined]
        email=contact.email,  # type: ignore[attr-defined]
        phone=contact.phone,  # type: ignore[attr-defined]
        status=contact.status.value,  # type: ignore[attr-defined]
        contact_source=source_value,
        enrolled_at=contact.enrolled_at,  # type: ignore[attr-defined]
        created_at=contact.created_at,  # type: ignore[attr-defined]
        updated_at=contact.updated_at,  # type: ignore[attr-defined]
        delivery=delivery,
    )


def _procedure_view(row: object) -> ProcedureView:
    return ProcedureView(
        id=row.id,  # type: ignore[attr-defined]
        org_id=row.org_id,  # type: ignore[attr-defined]
        procedure_key=row.procedure_key,  # type: ignore[attr-defined]
        version=row.version,  # type: ignore[attr-defined]
        title=row.title,  # type: ignore[attr-defined]
        body=row.body,  # type: ignore[attr-defined]
        created_by=row.created_by,  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
    )


def _action_view(action: object, *, public: bool = False) -> ActionView:
    body = public_action(action) if public else {  # type: ignore[arg-type]
        "version": action.version,  # type: ignore[attr-defined]
        "action_type": action.action_type.value,  # type: ignore[attr-defined]
        "origin": action.origin.value,  # type: ignore[attr-defined]
        "initiator_id": action.initiator_id,  # type: ignore[attr-defined]
        "request_id": action.request_id,  # type: ignore[attr-defined]
        "parameters": action.parameters,  # type: ignore[attr-defined]
        "display_summary": action.display_summary,  # type: ignore[attr-defined]
    }
    return ActionView(**body)


def _request_view(row: object, delivery: DeliveryView | None = None) -> RequestView:
    return RequestView(
        id=row.id,  # type: ignore[attr-defined]
        org_id=row.org_id,  # type: ignore[attr-defined]
        contact_id=row.contact_id,  # type: ignore[attr-defined]
        requester_user_id=row.requester_user_id,  # type: ignore[attr-defined]
        status=row.status.value,  # type: ignore[attr-defined]
        action=_action_view(row.action),  # type: ignore[attr-defined]
        payload_sha256=row.payload_sha256,  # type: ignore[attr-defined]
        approve_token_expires_at=row.approve_token_expires_at,  # type: ignore[attr-defined]
        decided_at=row.decided_at,  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
        updated_at=row.updated_at,  # type: ignore[attr-defined]
        delivery=delivery,
        has_evidence=bool(row.evidence_signature),  # type: ignore[attr-defined]
        callback_fallback=_callback_fallback_view(row),
    )


def _public_decision_view(row: object) -> PublicDecisionView:
    return PublicDecisionView(
        request_id=row.id,  # type: ignore[attr-defined]
        status=row.status.value,  # type: ignore[attr-defined]
        action=_action_view(row.action, public=True),  # type: ignore[attr-defined]
        decided_at=row.decided_at,  # type: ignore[attr-defined]
    )


def _account_pepper(request: Request) -> str:
    return request.app.state.settings.verify_account_hmac_secret


def _attestation_key(request: Request) -> AttestationKey:
    key = request.app.state.attestation_key
    if not isinstance(key, AttestationKey):
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return key


def _require_evidence_plan(request: Request, user: AuthContext, org_id: str) -> None:
    settings = request.app.state.settings
    summary = request.app.state.billing.org_summary(org_id, user_id=user.subject)
    if summary is None:
        raise HTTPException(status_code=403, detail="Not a member of this workspace")
    plan = effective_plan(summary.plan, summary.subscription_status)
    if may_issue_attestation(auth_mode=settings.auth_mode, quota_mode=settings.quota_mode, plan=plan):
        return
    raise HTTPException(status_code=402, detail="Verify evidence requires a Pro or Team plan.")


def _callback_fallback_view(request_row: object) -> CallbackFallbackView | None:
    status = getattr(request_row, "callback_status", CallbackStatus.none)
    status_value = status.value if hasattr(status, "value") else str(status)
    if status_value == CallbackStatus.none.value:
        return None
    return CallbackFallbackView(
        provider=getattr(request_row, "callback_provider", None),
        status=status_value,
        triggered_at=getattr(request_row, "callback_triggered_at", None),
        completed_at=getattr(request_row, "callback_completed_at", None),
        attempts=int(getattr(request_row, "callback_attempts", 0) or 0),
        guess_failures=int(getattr(request_row, "callback_guess_failures", 0) or 0),
    )


def _callback_fallback_dict(request_row: object) -> dict[str, Any] | None:
    view = _callback_fallback_view(request_row)
    if view is None:
        return None
    from secureai_shared.attestation import iso_utc as _iso

    return {
        "provider": view.provider,
        "status": view.status,
        "triggered_at": _iso(view.triggered_at) if view.triggered_at else None,
        "completed_at": _iso(view.completed_at) if view.completed_at else None,
        "attempts": view.attempts,
        "guess_failures": view.guess_failures,
    }


def _plaid_ownership_dict(request_row: object) -> dict[str, Any] | None:
    status = getattr(request_row, "plaid_ownership_status", None)
    if not status:
        return None
    detail = getattr(request_row, "plaid_ownership_detail", None)
    out: dict[str, Any] = {
        "status": status,
        "detail": detail,
    }
    # Optional structured override metadata embedded in detail JSON prefix.
    if isinstance(detail, str) and detail.startswith("{"):
        try:
            meta = json.loads(detail)
            if isinstance(meta, dict):
                if meta.get("override_by"):
                    out["override_by"] = meta.get("override_by")
                if meta.get("override_at"):
                    out["override_at"] = meta.get("override_at")
                if meta.get("detail"):
                    out["detail"] = meta.get("detail")
        except json.JSONDecodeError:
            pass
    return out


def _evidence_payload(
    *,
    request_row: object,
    contact: object,
    decided_at: datetime,
    confirmation_channel: str,
    passkey: dict[str, Any] | None,
    rp_id: str | None,
    origin: str | None,
    challenge_b64: str | None = None,
    challenge_nonce_b64: str | None = None,
) -> str:
    action = parse_action(json.loads(request_row.canonical_payload))  # type: ignore[attr-defined]
    source = getattr(contact, "contact_source", ContactSource.manual_entry)
    source_value = source.value if hasattr(source, "value") else str(source)
    return build_compliance_evidence(
        request_id=request_row.id,  # type: ignore[attr-defined]
        org_id=request_row.org_id,  # type: ignore[attr-defined]
        contact_id=request_row.contact_id,  # type: ignore[attr-defined]
        action=action,
        action_payload=request_row.canonical_payload,  # type: ignore[attr-defined]
        decided_at=decided_at,
        procedure_key=getattr(request_row, "procedure_key", None),
        procedure_version=getattr(request_row, "procedure_version", None),
        contact_source=source_value,
        contact_created_by=contact.created_by,  # type: ignore[attr-defined]
        contact_created_at=contact.created_at,  # type: ignore[attr-defined]
        contact_enrolled_at=contact.enrolled_at,  # type: ignore[attr-defined]
        confirmation_channel=confirmation_channel,
        request_created_at=request_row.created_at,  # type: ignore[attr-defined]
        challenge_issued_at=getattr(request_row, "challenge_issued_at", None),
        callback_fallback=_callback_fallback_dict(request_row),
        passkey=passkey,
        rp_id=rp_id,
        origin=origin,
        challenge_b64=challenge_b64,
        challenge_nonce_b64=challenge_nonce_b64
        or getattr(request_row, "challenge_nonce_b64", None),
        plaid_ownership=_plaid_ownership_dict(request_row),
    )


def _maybe_expire(store: object, row: object) -> object:
    if row.status is not RequestStatus.pending:  # type: ignore[attr-defined]
        return row
    if row.approve_token_expires_at > utcnow():  # type: ignore[attr-defined]
        return row
    return store.expire_request(row.id)  # type: ignore[attr-defined]


@router.post("/v1/verify/contacts", response_model=ContactView, status_code=201)
def create_contact(
    body: ContactCreate,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> ContactView:
    _limit_authed(request, user)
    _require_dev_console_delivery(request)
    org_id, role = _require_workspace(request, user)
    if role not in _MANAGERS:
        raise HTTPException(status_code=403, detail="Only owners and admins can enroll contacts")
    store = request.app.state.verify
    contact, token = store.create_contact(
        org_id=org_id,
        display_name=_clean_name(body.display_name),
        email=_clean_email(body.email),
        phone=_clean_phone(body.phone),
        created_by=user.subject,
        contact_source=ContactSource(body.contact_source),
    )
    link = f"{request.app.state.settings.public_app_url.rstrip('/')}/enroll/{token}"
    destination = contact.email or contact.phone
    delivery = request.app.state.verify_delivery.send_link(
        to=destination,
        link=link,
        purpose="enroll",
        subject=f"Enroll your SecureAI Verify passkey ({contact.display_name})",
        correlation_id=contact.id,
    )
    logger.info("verify contact created id=%s org_id=%s", contact.id, org_id)
    return _contact_view(contact, _delivery_view(request, delivery))


@router.get("/v1/verify/contacts", response_model=list[ContactView])
def list_contacts(
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> list[ContactView]:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    return [_contact_view(row) for row in request.app.state.verify.list_contacts(org_id)]


@router.get("/v1/verify/contacts/{contact_id}", response_model=ContactView)
def get_contact(
    contact_id: str,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> ContactView:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    contact = request.app.state.verify.get_contact(contact_id, org_id=org_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return _contact_view(contact)


@router.delete("/v1/verify/contacts/{contact_id}", response_model=ContactView)
def revoke_contact(
    contact_id: str,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> ContactView:
    _limit_authed(request, user)
    org_id, role = _require_workspace(request, user)
    if role not in _MANAGERS:
        raise HTTPException(status_code=403, detail="Only owners and admins can revoke contacts")
    try:
        contact, cancelled = request.app.state.verify.revoke_contact(contact_id, org_id=org_id)
    except VerifyNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.detail) from exc
    logger.info(
        "verify contact revoked id=%s org_id=%s cancelled_requests=%s",
        contact.id,
        org_id,
        cancelled,
    )
    return _contact_view(contact)


@router.get("/v1/verify/procedures/active", response_model=ProcedureView)
def get_active_procedure(
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> ProcedureView:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    store = request.app.state.verify
    procedure = store.ensure_default_procedure(org_id=org_id, created_by=user.subject)
    return _procedure_view(procedure)


@router.put("/v1/verify/procedures", response_model=ProcedureView)
def upsert_procedure(
    body: ProcedureUpsert,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> ProcedureView:
    _limit_authed(request, user)
    org_id, role = _require_workspace(request, user)
    if role not in _MANAGERS:
        raise HTTPException(status_code=403, detail="Only owners and admins can update verification procedures")
    key = body.procedure_key.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key):
        raise HTTPException(status_code=400, detail="procedure_key is invalid")
    procedure = request.app.state.verify.upsert_procedure(
        org_id=org_id,
        created_by=user.subject,
        title=body.title.strip(),
        body=body.body.strip(),
        procedure_key=key,
    )
    return _procedure_view(procedure)


@router.post("/v1/verify/receipts/verify", response_model=ReceiptVerifyResult)
def verify_receipt(body: ReceiptVerifyBody, request: Request) -> ReceiptVerifyResult:
    """Check an evidence receipt signature. Public; rate-limited by client IP.

    Requires ``type == secureai.verify.evidence``, a known version, and a
    recomputed ``action_payload_sha256``. Job attestations that share the
    Ed25519 key are rejected.
    """

    _limit_public(request)
    key = request.app.state.attestation_key
    if not isinstance(key, AttestationKey):
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    try:
        structure_ok, reason = validate_evidence_receipt(body.payload)
    except Exception:
        return ReceiptVerifyResult(valid=False, reason="evidence payload invalid")
    if not structure_ok:
        return ReceiptVerifyResult(valid=False, reason=reason)
    valid = verify_evidence_signature(
        key=key,
        payload=body.payload,
        signature=body.signature,
        key_id=body.key_id,
    )
    if not valid:
        return ReceiptVerifyResult(valid=False, reason="signature invalid")
    return ReceiptVerifyResult(
        valid=True,
        key_id=key.key_id,
        algorithm=ALGORITHM,
        public_key=key.public_pem,
    )


@router.get("/v1/verify/enroll/{token}", response_model=PublicEnrollView)
def public_enroll_status(token: str, request: Request) -> PublicEnrollView:
    _limit_public(request, token)
    contact = request.app.state.verify.get_contact_by_enroll_token(token)
    if contact is None:
        raise HTTPException(status_code=404, detail="Enrollment link is invalid or expired")
    return PublicEnrollView(
        contact_id=contact.id,
        display_name=contact.display_name,
        status=contact.status.value,
        expires_at=contact.enroll_token_expires_at,
    )


@router.post("/v1/verify/enroll/{token}/options")
def public_enroll_options(token: str, request: Request) -> dict[str, Any]:
    _limit_public(request, token)
    contact = request.app.state.verify.get_contact_by_enroll_token(token)
    if contact is None:
        raise HTTPException(status_code=404, detail="Enrollment link is invalid or expired")
    options, challenge_b64 = registration_options(
        rp=_rp(request),
        user_id=contact.id,
        user_name=contact.email or contact.id,
        user_display_name=contact.display_name,
    )
    request.app.state.verify_challenges.put(
        f"enroll:{contact.id}",
        challenge_b64,
        ttl_seconds=300,
    )
    return options


@router.post("/v1/verify/enroll/{token}", response_model=PublicEnrollView)
def public_enroll_complete(token: str, body: CredentialBody, request: Request) -> PublicEnrollView:
    _limit_public(request, token)
    contact = request.app.state.verify.get_contact_by_enroll_token(token)
    if contact is None:
        raise HTTPException(status_code=404, detail="Enrollment link is invalid or expired")
    expected = request.app.state.verify_challenges.pop(f"enroll:{contact.id}")
    if expected is None:
        raise HTTPException(status_code=400, detail="Enrollment challenge expired. Request new options.")
    try:
        credential_id, public_key, sign_count, aaguid, transports = verify_registration(
            rp=_rp(request),
            credential=body.credential,
            expected_challenge_b64=expected,
        )
        updated = request.app.state.verify.complete_enrollment(
            contact.id,
            credential_id=credential_id,
            public_key=public_key,
            sign_count=sign_count,
            aaguid=aaguid,
            transports=transports,
        )
    except WebAuthnError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    return PublicEnrollView(
        contact_id=updated.id,
        display_name=updated.display_name,
        status=updated.status.value,
        expires_at=None,
    )


@router.post("/v1/verify/requests", response_model=RequestView, status_code=201)
def create_request(
    body: RequestCreate,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> RequestView:
    _limit_authed(request, user)
    _require_dev_console_delivery(request)
    org_id, role = _require_workspace(request, user)
    store = request.app.state.verify
    contact = store.get_contact(body.contact_id, org_id=org_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    identities = _resolve_identities_for_create(request, subject=user.subject)
    _refuse_self_approve(
        request,
        contact=contact,
        identities=identities,
        org_id=org_id,
    )
    request_id = new_request_id()
    origin = _server_action_origin(user, body.origin)
    try:
        pepper = _account_pepper(request)
        if not pepper:
            raise HTTPException(
                status_code=503,
                detail="VERIFY_ACCOUNT_HMAC_SECRET (or ATTESTATION_PRIVATE_KEY) is required for Verify",
            )
        known_names = _org_known_latin_names(request, org_id=org_id)
        if body.action_type == ActionType.payment.value:
            if not (body.amount and body.currency and body.payee):
                raise VerifyActionError("payment requires amount, currency, and payee")
            action = build_payment_action(
                request_id=request_id,
                initiator_id=user.subject,
                origin=origin,
                amount=body.amount,
                currency=body.currency,
                payee=body.payee,
                account_number=body.account_number,
                account_pepper=pepper,
                known_names=known_names,
            )
        else:
            if not body.vendor:
                raise VerifyActionError("bank_change requires vendor")
            action = build_bank_change_action(
                request_id=request_id,
                initiator_id=user.subject,
                origin=origin,
                vendor=body.vendor,
                account_number=body.account_number,
                account_pepper=pepper,
                previous_account_last4=body.previous_account_last4,
                known_names=known_names,
            )
    except VerifyActionError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    plaid_status: str | None = None
    plaid_detail: str | None = None
    if action.action_type is ActionType.bank_change:
        from secureai_shared.attestation import iso_utc
        from secureai_shared.verify_plaid import ownership_allows_create

        params = action.parameters
        plaid = request.app.state.verify_plaid.check_ownership(
            vendor=str(params.get("vendor") or ""),
            account_last4=str(params.get("account_last4") or ""),
            account_hash=str(params.get("account_hash") or ""),
            correlation_id=request_id,
        )
        plaid_status = plaid.status
        plaid_detail = plaid.detail
        if not ownership_allows_create(plaid.status, override=body.plaid_override):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Plaid ownership check did not pass "
                    f"(status={plaid.status}). Pass plaid_override=true to proceed; "
                    "the override is recorded on the receipt."
                ),
            )
        if body.plaid_override and plaid.status not in {"matched", "simulated"}:
            override_by = _require_plaid_override_actor(
                request, user, org_id, role=role
            )
            plaid_status = "override"
            plaid_detail = json.dumps(
                {
                    "override_by": override_by,
                    "override_at": iso_utc(utcnow()),
                    "detail": (
                        f"Requester override after Plaid status={plaid.status}. "
                        f"{plaid.detail or ''}"
                    ).strip(),
                },
                separators=(",", ":"),
            )

    try:
        row, token = store.create_request(
            org_id=org_id,
            contact_id=body.contact_id,
            requester_user_id=user.subject,
            action=action,
            requester_identities_json=identities.to_json(),
        )
    except VerifyNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.detail) from exc
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc

    if plaid_status is not None:
        row = store.set_plaid_ownership(
            row.id,
            status=plaid_status,
            detail=plaid_detail,
        )

    link = f"{request.app.state.settings.public_app_url.rstrip('/')}/v/{token}"
    destination = contact.email or contact.phone
    delivery = request.app.state.verify_delivery.send_link(
        to=destination,
        link=link,
        purpose="approve",
        subject=row.action.display_summary,
        correlation_id=row.id,
    )
    logger.info(
        "verify request created id=%s org_id=%s type=%s origin=%s",
        row.id,
        org_id,
        row.action.action_type.value,
        row.action.origin.value,
    )
    return _request_view(row, _delivery_view(request, delivery))


@router.get("/v1/verify/requests", response_model=list[RequestView])
def list_requests(
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> list[RequestView]:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    store = request.app.state.verify
    rows = []
    for row in store.list_requests(org_id):
        rows.append(_request_view(_maybe_expire(store, row)))
    return rows


@router.get("/v1/verify/requests/{request_id}", response_model=RequestView)
def get_request(
    request_id: str,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> RequestView:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    store = request.app.state.verify
    row = store.get_request(request_id, org_id=org_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    return _request_view(_maybe_expire(store, row))


@router.get("/v1/verify/requests/{request_id}/evidence", response_model=EvidenceView)
def get_evidence(
    request_id: str,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> EvidenceView:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    _require_evidence_plan(request, user, org_id)
    row = request.app.state.verify.get_request(request_id, org_id=org_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    if row.status is not RequestStatus.approved or not row.evidence_signature:
        raise HTTPException(status_code=409, detail="Evidence is only available for approved requests")
    assert row.evidence_payload and row.evidence_key_id and row.evidence_algorithm
    return EvidenceView(
        request_id=row.id,
        org_id=row.org_id,
        status=row.status.value,
        action=_action_view(row.action),
        payload=row.evidence_payload,
        payload_sha256=row.payload_sha256,
        signature=row.evidence_signature,
        key_id=row.evidence_key_id,
        algorithm=row.evidence_algorithm,
        decided_at=row.decided_at,
        created_at=row.created_at,
    )


@router.get("/v1/verify/requests/{request_id}/evidence.pdf")
def get_evidence_pdf(
    request_id: str,
    request: Request,
    user: Annotated[AuthContext, Depends(require_user)],
) -> FastAPIResponse:
    _limit_authed(request, user)
    org_id, _role = _require_workspace(request, user)
    _require_evidence_plan(request, user, org_id)
    row = request.app.state.verify.get_request(request_id, org_id=org_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    if row.status is not RequestStatus.approved or not row.evidence_signature:
        raise HTTPException(status_code=409, detail="Evidence is only available for approved requests")
    pdf = render_verify_evidence_pdf(
        request_id=row.id,
        org_id=row.org_id,
        status=row.status.value,
        display_summary=row.action.display_summary,
        action={
            "action_type": row.action.action_type.value,
            "origin": row.action.origin.value,
            "initiator_id": row.action.initiator_id,
            "parameters": row.action.parameters,
        },
        payload_sha256=row.payload_sha256,
        signature=row.evidence_signature,
        key_id=row.evidence_key_id,
        algorithm=row.evidence_algorithm,
        decided_at=row.decided_at,
        created_at=row.created_at,
    )
    return FastAPIResponse(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="verify-{row.id}.pdf"'},
    )


@router.get("/v1/verify/approve/{token}", response_model=PublicApproveView)
def public_approve_status(token: str, request: Request) -> PublicApproveView:
    """Read-only approve page status. Does not arm callback fallback.

    Callbacks are started by ``POST …/callback/trigger``, the scheduled
    ``verify_callback_cli`` / ``worker --verify-callbacks-once`` sweep, or a
    future production dialer — never as a side effect of this GET.
    """

    _limit_public(request, token)
    store = request.app.state.verify
    row = store.get_request_by_approve_token(token)
    if row is None:
        # Distinguish used/expired slightly without leaking other orgs' data.
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    contact = store.get_contact(row.contact_id)
    callback_status = getattr(row, "callback_status", CallbackStatus.none)
    status_value = callback_status.value if hasattr(callback_status, "value") else str(callback_status)
    return PublicApproveView(
        request_id=row.id,
        status=row.status.value,
        action=_action_view(row.action, public=True),
        expires_at=row.approve_token_expires_at,
        contact_name=contact.display_name if contact else "Contact",
        callback_status=status_value,
        callback_provider=getattr(row, "callback_provider", None),
        plaid_ownership_status=getattr(row, "plaid_ownership_status", None),
        plaid_ownership_detail=getattr(row, "plaid_ownership_detail", None),
    )


@router.post("/v1/verify/approve/{token}/options")
def public_approve_options(token: str, request: Request) -> dict[str, Any]:
    _limit_public(request, token)
    store = request.app.state.verify
    row = store.get_request_by_approve_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    digest = _assert_payload_integrity(row)
    contact = store.get_contact(row.contact_id)
    if contact is None or contact.status is not ContactStatus.enrolled or not contact.credential_id:
        raise HTTPException(status_code=409, detail="Contact passkey is not enrolled")
    options, challenge_b64, challenge_nonce_b64 = authentication_options(
        rp=_rp(request),
        credential_id_b64=contact.credential_id,
        payload_sha256=digest,
    )
    try:
        store.set_challenge(
            row.id,
            challenge_b64=challenge_b64,
            payload_sha256=digest,
            challenge_nonce_b64=challenge_nonce_b64,
        )
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    return options


@router.post("/v1/verify/approve/{token}", response_model=PublicDecisionView)
def public_approve(token: str, body: CredentialBody, request: Request) -> PublicDecisionView:
    _limit_public(request, token)
    store = request.app.state.verify
    row = store.get_request_by_approve_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    if not row.challenge_b64 or not row.challenge_payload_sha256 or not row.challenge_expires_at:
        raise HTTPException(status_code=400, detail="Request new passkey options before approving")
    if row.challenge_expires_at <= utcnow():
        store.clear_challenge(row.id)
        raise HTTPException(status_code=400, detail="Passkey challenge expired. Request new options.")
    try:
        _assert_payload_integrity(row, require_challenge=True)
    except HTTPException:
        store.clear_challenge(row.id)
        raise

    contact = store.get_contact(row.contact_id)
    if (
        contact is None
        or contact.status is not ContactStatus.enrolled
        or not contact.public_key
        or not contact.credential_id
    ):
        raise HTTPException(status_code=409, detail="Contact passkey is not enrolled")
    _refuse_self_approve(
        request,
        contact=contact,
        identities=_identities_from_request_snapshot(row),
        org_id=row.org_id,
    )

    challenge_b64 = row.challenge_b64
    rp = _rp(request)
    try:
        new_sign_count = verify_authentication(
            rp=rp,
            credential=body.credential,
            expected_challenge_b64=challenge_b64,
            credential_public_key_b64=contact.public_key,
            credential_current_sign_count=contact.sign_count,
        )
    except WebAuthnError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc

    key = _attestation_key(request)
    decided_at = utcnow()
    passkey = assertion_material(body.credential)
    asserted_id = passkey.get("credential_id")
    if asserted_id and asserted_id != contact.credential_id:
        raise HTTPException(status_code=400, detail="Passkey credential does not match the enrolled contact")
    # Evidence always records the stored contact credential, never a client-supplied id.
    passkey["credential_id"] = contact.credential_id
    passkey["challenge_b64"] = challenge_b64
    passkey["challenge_nonce_b64"] = getattr(row, "challenge_nonce_b64", None)
    evidence = _evidence_payload(
        request_row=row,
        contact=contact,
        decided_at=decided_at,
        confirmation_channel="passkey",
        passkey=passkey,
        rp_id=rp.id,
        origin=rp.origins[0] if rp.origins else None,
        challenge_b64=challenge_b64,
        challenge_nonce_b64=getattr(row, "challenge_nonce_b64", None),
    )
    signature = key.sign(evidence)
    try:
        updated, _event = store.approve_request(
            row.id,
            assertion_json=json.dumps(body.credential, separators=(",", ":")),
            evidence_payload=evidence,
            evidence_signature=signature,
            evidence_key_id=key.key_id,
            evidence_algorithm=ALGORITHM,
            expected_challenge_b64=challenge_b64,
            contact_sign_count=new_sign_count,
            now=decided_at,
        )
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    logger.info("verify request approved id=%s", updated.id)
    return _public_decision_view(updated)


@router.post("/v1/verify/approve/{token}/callback/trigger", response_model=CallbackTriggerView)
def public_callback_trigger(token: str, request: Request) -> CallbackTriggerView:
    """Trigger callback fallback when the passkey window has elapsed."""

    _limit_public(request, token)
    store = request.app.state.verify
    settings = request.app.state.settings
    row = store.get_request_by_approve_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    if row.action.origin is ActionOrigin.agent:
        raise HTTPException(
            status_code=409,
            detail="Agent-originated requests require human passkey approval and cannot use callback fallback",
        )
    if row.callback_status is CallbackStatus.triggered:
        return CallbackTriggerView(
            request_id=row.id,
            status=row.status.value,
            callback_status=row.callback_status.value,
            provider=row.callback_provider,
            detail="Callback already triggered",
        )
    if row.callback_status is CallbackStatus.skipped:
        return CallbackTriggerView(
            request_id=row.id,
            status=row.status.value,
            callback_status=row.callback_status.value,
            provider=row.callback_provider,
            detail="Callback provider is stubbed; no code was issued",
        )
    window = timedelta(seconds=settings.verify_callback_fallback_seconds)
    if row.created_at + window > utcnow():
        raise HTTPException(
            status_code=409,
            detail="Callback fallback is not available until the passkey window elapses",
        )
    contact = store.get_contact(row.contact_id)
    params = row.action.parameters
    code = mint_callback_code()
    result = request.app.state.verify_callback.place_callback(
        to=None if contact is None else contact.phone,
        amount=params.get("amount") if isinstance(params, dict) else None,
        payee=params.get("payee") or params.get("vendor") if isinstance(params, dict) else None,
        correlation_id=row.id,
        code=code,
        auth_mode=settings.auth_mode,
    )
    if result.status == "refused":
        raise HTTPException(status_code=503, detail=result.detail or "Callback provider refused")
    if result.status == "stubbed":
        try:
            updated = store.mark_callback_skipped(row.id, provider=result.provider)
        except VerifyConflict as exc:
            raise HTTPException(status_code=409, detail=exc.detail) from exc
        return CallbackTriggerView(
            request_id=updated.id,
            status=updated.status.value,
            callback_status=updated.callback_status.value,
            provider=updated.callback_provider,
            detail=result.detail,
            code=None,
        )
    if result.status != "triggered":
        raise HTTPException(status_code=503, detail=result.detail or "Callback provider did not trigger")
    try:
        updated = store.mark_callback_triggered(
            row.id,
            provider=result.provider,
            code_hash=hash_token(code),
        )
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    allow_code = settings.auth_mode == "dev" and result.provider == "console"
    return CallbackTriggerView(
        request_id=updated.id,
        status=updated.status.value,
        callback_status=updated.callback_status.value,
        provider=updated.callback_provider,
        detail=result.detail,
        code=result.code if allow_code else None,
    )


@router.post("/v1/verify/approve/{token}/callback", response_model=PublicDecisionView)
def public_callback_complete(
    token: str, body: CallbackCompleteBody, request: Request
) -> PublicDecisionView:
    _limit_public(request, token)
    store = request.app.state.verify
    row = store.get_request_by_approve_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    if row.action.origin is ActionOrigin.agent:
        raise HTTPException(
            status_code=409,
            detail="Agent-originated requests require human passkey approval and cannot self-approve via callback",
        )
    if row.callback_status is not CallbackStatus.triggered:
        raise HTTPException(status_code=409, detail="Callback has not been triggered")
    contact = store.get_contact(row.contact_id)
    if contact is None or contact.status is not ContactStatus.enrolled:
        raise HTTPException(status_code=409, detail="Contact passkey is not enrolled")
    _refuse_self_approve(
        request,
        contact=contact,
        identities=_identities_from_request_snapshot(row),
        org_id=row.org_id,
    )
    try:
        _assert_payload_integrity(row)
    except HTTPException:
        raise
    key = _attestation_key(request)
    decided_at = utcnow()
    # Mark completed fields onto a copy used for evidence before the store clears the code hash.
    from dataclasses import replace as _replace

    evidence_row = _replace(
        row,
        callback_status=CallbackStatus.completed,
        callback_completed_at=decided_at,
    )
    evidence = _evidence_payload(
        request_row=evidence_row,
        contact=contact,
        decided_at=decided_at,
        confirmation_channel="callback",
        passkey=None,
        rp_id=None,
        origin=None,
    )
    signature = key.sign(evidence)
    try:
        updated, _event = store.complete_callback_approval(
            row.id,
            code_hash=hash_token(body.code.strip()),
            evidence_payload=evidence,
            evidence_signature=signature,
            evidence_key_id=key.key_id,
            evidence_algorithm=ALGORITHM,
            now=decided_at,
        )
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    logger.info("verify request approved via callback id=%s", updated.id)
    return _public_decision_view(updated)


@router.post("/v1/verify/approve/{token}/deny", response_model=PublicDecisionView)
def public_deny(token: str, body: DenyBody, request: Request) -> PublicDecisionView:
    _limit_public(request, token)
    store = request.app.state.verify
    row = store.get_request_by_approve_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    note = body.note.strip() if body.note else None
    try:
        updated, _event = store.deny_request(row.id, note=note)
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    logger.info("verify request denied id=%s", updated.id)
    return _public_decision_view(updated)


def _create_from_intake(
    request: Request,
    *,
    org_id: str,
    contact_id: str,
    requester_user_id: str,
    parsed: object,
    origin: ActionOrigin,
) -> RequestView:
    from secureai_shared.verify_integrations import IntakeParseResult

    assert isinstance(parsed, IntakeParseResult)
    _require_intake_create_allowed(request)
    if request.app.state.billing.membership(org_id, requester_user_id) is None:
        raise HTTPException(
            status_code=403,
            detail="Mapped intake requester is not a member of the resolved workspace",
        )
    store = request.app.state.verify
    contact = store.get_contact(contact_id, org_id=org_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    identities = _resolve_identities_for_create(request, subject=requester_user_id)
    _refuse_self_approve(
        request,
        contact=contact,
        identities=identities,
        org_id=org_id,
    )
    pepper = _account_pepper(request)
    if not pepper:
        raise HTTPException(
            status_code=503,
            detail="VERIFY_ACCOUNT_HMAC_SECRET (or ATTESTATION_PRIVATE_KEY) is required for Verify",
        )
    if not parsed.account_number or parsed.account_number in {
        "0000111122223333",
        "0000000000000000",
    }:
        raise HTTPException(
            status_code=400,
            detail="Account number is required (acct <digits>); placeholders are not accepted",
        )
    request_id = new_request_id()
    try:
        known_names = _org_known_latin_names(request, org_id=org_id)
        if parsed.action_type == "payment":
            action = build_payment_action(
                request_id=request_id,
                initiator_id=requester_user_id,
                origin=origin,
                amount=parsed.amount or "",
                currency=parsed.currency or "USD",
                payee=parsed.payee or "",
                account_number=parsed.account_number,
                account_pepper=pepper,
                known_names=known_names,
            )
        else:
            action = build_bank_change_action(
                request_id=request_id,
                initiator_id=requester_user_id,
                origin=origin,
                vendor=parsed.vendor or parsed.payee or "",
                account_number=parsed.account_number,
                account_pepper=pepper,
                known_names=known_names,
            )
    except (VerifyActionError, ValueError) as exc:
        detail = getattr(exc, "detail", str(exc))
        raise HTTPException(status_code=400, detail=detail) from exc
    try:
        row, token = store.create_request(
            org_id=org_id,
            contact_id=contact_id,
            requester_user_id=requester_user_id,
            action=action,
            requester_identities_json=identities.to_json(),
        )
    except VerifyNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.detail) from exc
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    link = f"{request.app.state.settings.public_app_url.rstrip('/')}/v/{token}"
    destination = contact.email or contact.phone
    delivery = request.app.state.verify_delivery.send_link(
        to=destination,
        link=link,
        purpose="approve",
        subject=row.action.display_summary,
        correlation_id=row.id,
    )
    # Re-attach the mint token for stub delivery so Slack can echo the URL.
    if getattr(delivery, "link", None) is None and getattr(delivery, "status", "") in {
        "stubbed",
        "not_configured",
    }:
        from secureai_shared.verify_delivery import DeliveryResult

        delivery = DeliveryResult(
            provider=delivery.provider,
            status=delivery.status,
            link=link,
            detail=delivery.detail,
        )
    return _request_view(row, _intake_delivery_view(request, delivery))


def _slack_text_response(text: str, *, status_code: int = 200) -> JSONResponse:
    """Slack slash commands expect HTTP 200 with a text (or blocks) body."""

    return JSONResponse(
        status_code=status_code,
        content={"response_type": "ephemeral", "text": text},
    )


def _slack_error(detail: str) -> JSONResponse:
    """User-facing Slack errors stay HTTP 200 so Slack shows the text."""

    return _slack_text_response(f"Verify error: {detail}")


@router.post("/v1/verify/integrations/slack/commands")
async def slack_slash_verify(request: Request) -> JSONResponse:
    """Slack `/verify` slash command.

    Org, member, and contact come from signed Slack fields + installation maps.
    Caller-supplied ``org_id`` / ``X-Org-Id`` / ``origin`` are ignored. Origin
    is always ``agent`` for intake. Replays of the same signature/trigger_id
    return the prior text without creating a second request.
    """

    from secureai_shared.verify_integrations import (
        intake_idempotency_key,
        intake_log_safe,
        parse_slack_command_text,
        parse_slack_form_body,
        parse_slack_user_member_map,
        slack_stub_allowed,
        verify_slack_signature,
    )

    settings = request.app.state.settings
    raw = await request.body()
    # IP secondary limit before maps; workspace limit after org is known.
    _limit_intake(request, bucket="slack")
    if not slack_stub_allowed(
        auth_mode=settings.auth_mode, signing_secret=settings.slack_signing_secret
    ):
        return _slack_error("Slack intake is not configured")
    signature = request.headers.get("X-Slack-Signature", "")
    if settings.slack_signing_secret:
        ok = verify_slack_signature(
            signing_secret=settings.slack_signing_secret,
            timestamp=request.headers.get("X-Slack-Request-Timestamp", ""),
            body=raw,
            signature=signature,
        )
        if not ok:
            raise HTTPException(status_code=401, detail="Invalid Slack signature")
    elif settings.auth_mode != "dev":
        return _slack_error("Slack intake is not configured")

    form = parse_slack_form_body(raw)
    team_id = (form.get("team_id") or "").strip()
    user_id = (form.get("user_id") or "").strip()
    text = form.get("text") or ""
    trigger_id = (form.get("trigger_id") or "").strip()
    try:
        team_map = parse_slack_user_member_map(settings.slack_team_org_map)
        member_map = parse_slack_user_member_map(settings.slack_user_member_map)
        contact_map = parse_slack_user_member_map(settings.slack_user_contact_map)
    except (RuntimeError, json.JSONDecodeError):
        return _slack_error("Slack installation maps are invalid")
    if not team_map or not member_map:
        return _slack_error(
            "Slack installation maps are not configured (SLACK_TEAM_ORG_MAP / SLACK_USER_MEMBER_MAP)"
        )
    org_id = team_map.get(team_id, "")
    requester = member_map.get(user_id, "")
    if not org_id or not requester:
        return _slack_error(
            "Slack team_id/user_id is not mapped to a SecureAI workspace member"
        )
    _limit_intake(request, bucket="slack", workspace=f"{org_id}:{team_id}")

    dedupe_token = signature or trigger_id or f"{team_id}:{user_id}:{text}"
    dedupe_key = intake_idempotency_key(channel="slack", token=dedupe_token)
    cache = request.app.state.verify_challenges
    prior = cache.get(dedupe_key)
    if prior is not None and prior != "pending":
        return _slack_text_response(f"Verify request already recorded: {prior}")
    # Reserve before create so multi-replica races share one request.
    if not cache.claim(dedupe_key, "pending", ttl_seconds=60 * 5):
        prior = cache.get(dedupe_key) or "pending"
        if prior != "pending":
            return _slack_text_response(f"Verify request already recorded: {prior}")
        return _slack_text_response("Verify request is already being created. Try again shortly.")

    try:
        try:
            parsed = parse_slack_command_text(text)
        except ValueError as exc:
            return _slack_error(str(exc))
        contact_id = parsed.contact_id or contact_map.get(user_id, "")
        if not contact_id:
            return _slack_error(
                "contact is required (contact:vct_… in text, or SLACK_USER_CONTACT_MAP)"
            )
        intake_log_safe(
            {
                "channel": "slack",
                "org_id": org_id,
                "contact_id": contact_id,
                "team_id": team_id,
                "slack_user_id": user_id,
            }
        )
        try:
            # Clerk Backend lookup is blocking; keep the event loop free in clerk mode.
            view = await run_in_threadpool(
                _create_from_intake,
                request,
                org_id=org_id,
                contact_id=contact_id,
                requester_user_id=requester,
                parsed=parsed,
                origin=ActionOrigin.agent,
            )
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else "request failed"
            if exc.status_code in {400, 403, 404, 409, 503}:
                return _slack_error(detail)
            raise
        cache.put(dedupe_key, view.id, ttl_seconds=60 * 5)
        delivery = view.delivery
        if delivery is not None and delivery.link:
            delivery_note = (
                f"Approver link (delivery {delivery.status}): {delivery.link}"
            )
        elif delivery is not None and delivery.status in {"stubbed", "not_configured"}:
            delivery_note = (
                f"Outbound delivery is {delivery.status}; configure a production "
                "email/SMS provider to send the approver link automatically."
            )
        else:
            delivery_note = "Approver link delivered to the enrolled contact."
        return _slack_text_response(
            f"Verify request {view.id} created ({view.action.display_summary}). "
            f"{delivery_note}"
        )
    finally:
        # Release the pending reservation when create did not finish successfully.
        if cache.get(dedupe_key) == "pending":
            cache.pop(dedupe_key)


@router.post("/v1/verify/integrations/email/inbound", response_model=RequestView, status_code=201)
async def email_inbound_verify(request: Request) -> RequestView:
    """Inbound email webhook.

    Org comes from the per-workspace recipient address map; requester/contact
    from the DKIM-aligned sender allow-list. Body ``org_id`` / ``contact_id`` /
    ``origin`` / ``requester_user_id`` fields are ignored. Origin is always
    ``agent``. Message-ID is reserved before create.
    """

    from secureai_shared.verify_identity import dkim_aligned_with_from
    from secureai_shared.verify_integrations import (
        email_stub_allowed,
        intake_idempotency_key,
        intake_log_safe,
        parse_inbound_email,
        parse_slack_user_member_map,
        verify_email_inbound_signature,
    )

    settings = request.app.state.settings
    raw = await request.body()
    _limit_intake(request, bucket="email")
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="JSON body required") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON object required")

    try:
        address_map = parse_slack_user_member_map(settings.email_inbound_address_org_map)
        sender_member_map = parse_slack_user_member_map(
            settings.email_inbound_sender_member_map
        )
        sender_contact_map = parse_slack_user_member_map(
            settings.email_inbound_sender_contact_map
        )
        org_secrets = parse_slack_user_member_map(settings.email_inbound_org_secrets)
    except (RuntimeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=503, detail="Email intake maps are invalid") from exc

    if not address_map or not sender_member_map:
        raise HTTPException(
            status_code=503,
            detail=(
                "Email intake maps are not configured "
                "(EMAIL_INBOUND_ADDRESS_ORG_MAP / EMAIL_INBOUND_SENDER_MEMBER_MAP)"
            ),
        )

    recipient = str(payload.get("to") or payload.get("recipient") or "").strip().lower()
    sender = str(payload.get("from") or payload.get("sender") or "").strip().lower()
    if "<" in sender and ">" in sender:
        sender = sender[sender.rfind("<") + 1 : sender.rfind(">")].strip().lower()
    if "<" in recipient and ">" in recipient:
        recipient = recipient[
            recipient.rfind("<") + 1 : recipient.rfind(">")
        ].strip().lower()

    org_id = address_map.get(recipient, "")
    if not org_id:
        raise HTTPException(
            status_code=403,
            detail="Recipient address is not mapped to a SecureAI workspace",
        )
    _limit_intake(request, bucket="email", workspace=f"{org_id}:{sender or recipient}")

    webhook_secret = org_secrets.get(org_id) or settings.email_inbound_webhook_secret
    if not email_stub_allowed(auth_mode=settings.auth_mode, webhook_secret=webhook_secret):
        raise HTTPException(status_code=503, detail="Email intake is not configured")
    if webhook_secret:
        ok = verify_email_inbound_signature(
            webhook_secret=webhook_secret,
            body=raw,
            signature=request.headers.get("X-Email-Signature", ""),
            timestamp=request.headers.get("X-Email-Timestamp", ""),
        )
        if not ok:
            raise HTTPException(status_code=401, detail="Invalid email webhook signature")
    elif settings.auth_mode != "dev":
        raise HTTPException(status_code=503, detail="Email intake is not configured")

    dkim = str(payload.get("dkim") or payload.get("Dkim-Signature-Result") or "")
    dkim_domain = str(
        payload.get("dkim_domain")
        or payload.get("dkim-domain")
        or payload.get("Dkim-Domain")
        or ""
    )
    dmarc = str(payload.get("dmarc") or payload.get("Dmarc-Result") or "")
    if not dkim_aligned_with_from(
        from_address=sender,
        dkim_result=dkim,
        dkim_domain=dkim_domain or None,
        dmarc_result=dmarc or None,
    ):
        raise HTTPException(
            status_code=403,
            detail=(
                "Email authentication failed: require DMARC pass, or DKIM pass "
                "with a signing domain aligned to From"
            ),
        )

    requester = sender_member_map.get(sender, "")
    if not requester:
        raise HTTPException(
            status_code=403,
            detail="Sender address is not on the workspace allow-list",
        )

    message_id = str(payload.get("message_id") or payload.get("Message-ID") or "").strip()
    if not message_id:
        raise HTTPException(status_code=400, detail="message_id is required for email intake")
    dedupe_key = intake_idempotency_key(channel="email", token=message_id)
    cache = request.app.state.verify_challenges
    prior = cache.get(dedupe_key)
    if prior is not None and prior != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Message-ID; request already recorded as {prior}",
        )
    if not cache.claim(dedupe_key, "pending", ttl_seconds=60 * 60 * 24):
        prior = cache.get(dedupe_key) or "pending"
        if prior != "pending":
            raise HTTPException(
                status_code=409,
                detail=f"Duplicate Message-ID; request already recorded as {prior}",
            )
        raise HTTPException(status_code=409, detail="Duplicate Message-ID; request is being created")

    try:
        try:
            parsed = parse_inbound_email(
                subject=str(payload.get("subject") or ""),
                text_body=str(payload.get("text") or payload.get("body") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        contact_id = parsed.contact_id or sender_contact_map.get(sender, "")
        if not contact_id:
            raise HTTPException(
                status_code=400,
                detail="contact is required (contact:vct_… in body, or EMAIL_INBOUND_SENDER_CONTACT_MAP)",
            )
        intake_log_safe(
            {
                "channel": "email",
                "org_id": org_id,
                "contact_id": contact_id,
                "recipient": recipient,
                "sender": sender,
            }
        )
        view = await run_in_threadpool(
            _create_from_intake,
            request,
            org_id=org_id,
            contact_id=contact_id,
            requester_user_id=requester,
            parsed=parsed,
            origin=ActionOrigin.agent,
        )
        cache.put(dedupe_key, view.id, ttl_seconds=60 * 60 * 24)
        return view
    finally:
        if cache.get(dedupe_key) == "pending":
            cache.pop(dedupe_key)

