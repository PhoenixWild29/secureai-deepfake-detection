"""SecureAI Verify: enroll contacts, request approvals, issue evidence."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response as FastAPIResponse
from pydantic import BaseModel, Field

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
    canonical_json,
    iso_utc,
    may_issue_attestation,
)
from secureai_shared.billing import effective_plan
from secureai_shared.models import AuthContext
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
from secureai_shared.verify_store import (
    ContactStatus,
    RequestStatus,
    VerifyConflict,
    VerifyNotFound,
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


class ContactView(BaseModel):
    id: str
    org_id: str
    display_name: str
    email: str | None
    phone: str | None
    status: str
    enrolled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    delivery: DeliveryView | None = None


class RequestCreate(BaseModel):
    contact_id: str = Field(min_length=1, max_length=32)
    action_type: Literal["payment", "bank_change"]
    origin: Literal["human", "agent"] = "human"
    amount: str | None = Field(default=None, max_length=32)
    currency: str | None = Field(default=None, max_length=3)
    payee: str | None = Field(default=None, max_length=200)
    vendor: str | None = Field(default=None, max_length=200)
    account_number: str = Field(min_length=4, max_length=64)
    previous_account_last4: str | None = Field(default=None, min_length=4, max_length=4)


class ActionView(BaseModel):
    version: int
    action_type: str
    origin: str
    initiator_id: str
    request_id: str
    parameters: dict[str, Any]
    display_summary: str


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


def _client_host(request: Request) -> str:
    client = request.client
    if client is None or not client.host:
        return "unknown"
    return client.host


def _limit_public(request: Request) -> None:
    if not request.app.state.limiter.allow("verify_public", _client_host(request)):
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
        return relying_party_from_settings(
            public_app_url=settings.public_app_url,
            cors_origins=settings.cors_origins,
        )
    except WebAuthnError as exc:
        raise HTTPException(status_code=503, detail=exc.detail) from exc


def _require_dev_console_delivery(request: Request) -> None:
    """Verify create is local-only until a real delivery provider ships."""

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
    return ContactView(
        id=contact.id,  # type: ignore[attr-defined]
        org_id=contact.org_id,  # type: ignore[attr-defined]
        display_name=contact.display_name,  # type: ignore[attr-defined]
        email=contact.email,  # type: ignore[attr-defined]
        phone=contact.phone,  # type: ignore[attr-defined]
        status=contact.status.value,  # type: ignore[attr-defined]
        enrolled_at=contact.enrolled_at,  # type: ignore[attr-defined]
        created_at=contact.created_at,  # type: ignore[attr-defined]
        updated_at=contact.updated_at,  # type: ignore[attr-defined]
        delivery=delivery,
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


def _evidence_payload(*, request_row: object, decided_at: datetime) -> str:
    # Evidence is built from the frozen canonical payload, not re-parsed columns.
    action = parse_action(json.loads(request_row.canonical_payload))  # type: ignore[attr-defined]
    digest = payload_sha256(request_row.canonical_payload)  # type: ignore[attr-defined]
    body = {
        "type": "secureai.verify.evidence",
        "version": 1,
        "request_id": request_row.id,  # type: ignore[attr-defined]
        "org_id": request_row.org_id,  # type: ignore[attr-defined]
        "contact_id": request_row.contact_id,  # type: ignore[attr-defined]
        "status": "approved",
        "action": {
            "version": action.version,
            "action_type": action.action_type.value,
            "origin": action.origin.value,
            "initiator_id": action.initiator_id,
            "request_id": action.request_id,
            "parameters": action.parameters,
            "display_summary": action.display_summary,
        },
        "action_payload_sha256": digest,
        "approved_at": iso_utc(decided_at),
    }
    return canonical_json(body)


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


@router.get("/v1/verify/enroll/{token}", response_model=PublicEnrollView)
def public_enroll_status(token: str, request: Request) -> PublicEnrollView:
    _limit_public(request)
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
    _limit_public(request)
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
    _limit_public(request)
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
    org_id, _role = _require_workspace(request, user)
    request_id = new_request_id()
    origin = ActionOrigin(body.origin)
    try:
        pepper = _account_pepper(request)
        if not pepper:
            raise HTTPException(
                status_code=503,
                detail="VERIFY_ACCOUNT_HMAC_SECRET (or ATTESTATION_PRIVATE_KEY) is required for Verify",
            )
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
            )
    except VerifyActionError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    store = request.app.state.verify
    try:
        row, token = store.create_request(
            org_id=org_id,
            contact_id=body.contact_id,
            requester_user_id=user.subject,
            action=action,
        )
    except VerifyNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.detail) from exc
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc

    contact = store.get_contact(body.contact_id, org_id=org_id)
    link = f"{request.app.state.settings.public_app_url.rstrip('/')}/v/{token}"
    destination = None if contact is None else (contact.email or contact.phone)
    delivery = request.app.state.verify_delivery.send_link(
        to=destination,
        link=link,
        purpose="approve",
        subject=row.action.display_summary,
        correlation_id=row.id,
    )
    logger.info("verify request created id=%s org_id=%s type=%s", row.id, org_id, row.action.action_type.value)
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
    _limit_public(request)
    store = request.app.state.verify
    row = store.get_request_by_approve_token(token)
    if row is None:
        # Distinguish used/expired slightly without leaking other orgs' data.
        raise HTTPException(status_code=404, detail="Approval link is invalid, used, or expired")
    row = _maybe_expire(store, row)
    if row.status is not RequestStatus.pending:
        raise HTTPException(status_code=409, detail=f"Request is {row.status.value}")
    contact = store.get_contact(row.contact_id)
    return PublicApproveView(
        request_id=row.id,
        status=row.status.value,
        action=_action_view(row.action, public=True),
        expires_at=row.approve_token_expires_at,
        contact_name=contact.display_name if contact else "Contact",
    )


@router.post("/v1/verify/approve/{token}/options")
def public_approve_options(token: str, request: Request) -> dict[str, Any]:
    _limit_public(request)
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
    options, challenge_b64 = authentication_options(
        rp=_rp(request),
        credential_id_b64=contact.credential_id,
        payload_sha256=digest,
    )
    try:
        store.set_challenge(
            row.id,
            challenge_b64=challenge_b64,
            payload_sha256=digest,
        )
    except VerifyConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    return options


@router.post("/v1/verify/approve/{token}", response_model=PublicDecisionView)
def public_approve(token: str, body: CredentialBody, request: Request) -> PublicDecisionView:
    _limit_public(request)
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

    challenge_b64 = row.challenge_b64
    try:
        new_sign_count = verify_authentication(
            rp=_rp(request),
            credential=body.credential,
            expected_challenge_b64=challenge_b64,
            credential_public_key_b64=contact.public_key,
            credential_current_sign_count=contact.sign_count,
        )
    except WebAuthnError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc

    key = _attestation_key(request)
    decided_at = utcnow()
    evidence = _evidence_payload(request_row=row, decided_at=decided_at)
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


@router.post("/v1/verify/approve/{token}/deny", response_model=PublicDecisionView)
def public_deny(token: str, body: DenyBody, request: Request) -> PublicDecisionView:
    _limit_public(request)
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

