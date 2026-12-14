"""Postgres and in-memory stores for SecureAI Verify."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Protocol
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from secureai_shared.db import (
    VerifyApprovalEventRow,
    VerifyContactRow,
    VerifyProcedureRow,
    VerifyRequestRow,
)
from secureai_shared.verify_action import (
    ActionOrigin,
    ActionType,
    VerifyAction,
    action_dict,
    canonical_action_payload,
    parse_action,
    payload_sha256,
)

TOKEN_BYTES = 32
DEFAULT_ENROLL_TTL = timedelta(days=7)
DEFAULT_APPROVE_TTL = timedelta(hours=24)
DEFAULT_CHALLENGE_TTL = timedelta(minutes=5)
DEFAULT_PROCEDURE_KEY = "default"
DEFAULT_PROCEDURE_TITLE = "Vendor payment verification"
DEFAULT_PROCEDURE_BODY = (
    "Confirm the payee, amount, and account with the enrolled contact via passkey. "
    "If the passkey step is not completed within the configured window, place an "
    "automated callback that reads the amount and payee and collects a one-time code."
)
# Wrong OTP guesses before the armed code is burned (callback_status → failed).
MAX_CALLBACK_CODE_GUESSES = 5
# Max times a pending request may arm a new callback code (including re-triggers).
MAX_CALLBACK_TRIGGERS = 3


class ContactStatus(str, Enum):
    pending = "pending"
    enrolled = "enrolled"
    revoked = "revoked"


class ContactSource(str, Enum):
    vendor_master = "vendor_master"
    prior_invoice = "prior_invoice"
    manual_entry = "manual_entry"
    other = "other"


class RequestStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    denied = "denied"
    expired = "expired"
    cancelled = "cancelled"


class CallbackStatus(str, Enum):
    none = "none"
    triggered = "triggered"
    completed = "completed"
    failed = "failed"
    skipped = "skipped"


class Decision(str, Enum):
    approved = "approved"
    denied = "denied"


class VerifyStoreError(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class VerifyConflict(VerifyStoreError):
    pass


class VerifyNotFound(VerifyStoreError):
    pass


@dataclass(frozen=True)
class VerifyContact:
    id: str
    org_id: str
    display_name: str
    email: str | None
    phone: str | None
    status: ContactStatus
    contact_source: ContactSource
    enroll_token_expires_at: datetime | None
    credential_id: str | None
    public_key: str | None
    sign_count: int
    aaguid: str | None
    transports: tuple[str, ...]
    created_by: str
    enrolled_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class VerifyProcedure:
    id: str
    org_id: str
    procedure_key: str
    version: int
    title: str
    body: str
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class VerifyRequest:
    id: str
    org_id: str
    contact_id: str
    requester_user_id: str
    status: RequestStatus
    action: VerifyAction
    canonical_payload: str
    payload_sha256: str
    approve_token_expires_at: datetime
    approve_token_used_at: datetime | None
    procedure_key: str | None
    procedure_version: int | None
    procedure_id: str | None
    challenge_b64: str | None
    challenge_nonce_b64: str | None
    challenge_payload_sha256: str | None
    challenge_issued_at: datetime | None
    challenge_expires_at: datetime | None
    callback_status: CallbackStatus
    callback_provider: str | None
    callback_triggered_at: datetime | None
    callback_completed_at: datetime | None
    callback_code_hash: str | None
    callback_attempts: int
    callback_guess_failures: int
    plaid_ownership_status: str | None
    plaid_ownership_detail: str | None
    evidence_payload: str | None
    evidence_signature: str | None
    evidence_key_id: str | None
    evidence_algorithm: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
    requester_identities_json: str | None = None


@dataclass(frozen=True)
class ApprovalEvent:
    id: str
    request_id: str
    decision: Decision
    payload_sha256: str
    assertion_json: str | None
    note: str | None
    created_at: datetime


@dataclass(frozen=True)
class _ContactInternal:
    contact: VerifyContact
    enroll_token_hash: str | None


def new_contact_id() -> str:
    return "vct_" + uuid4().hex[:12]


def new_request_id() -> str:
    return "vrf_" + uuid4().hex[:12]


def new_event_id() -> str:
    return "vae_" + uuid4().hex[:12]


def new_procedure_id() -> str:
    return "vpr_" + uuid4().hex[:12]


def mint_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class VerifyStore(Protocol):
    def create_contact(
        self,
        *,
        org_id: str,
        display_name: str,
        email: str | None,
        phone: str | None,
        created_by: str,
        contact_source: ContactSource = ContactSource.manual_entry,
        enroll_ttl: timedelta = DEFAULT_ENROLL_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyContact, str]: ...

    def list_contacts(self, org_id: str) -> list[VerifyContact]: ...

    def get_contact(self, contact_id: str, *, org_id: str | None = None) -> VerifyContact | None: ...

    def get_contact_by_enroll_token(self, token: str, *, now: datetime | None = None) -> VerifyContact | None: ...

    def complete_enrollment(
        self,
        contact_id: str,
        *,
        credential_id: str,
        public_key: str,
        sign_count: int,
        aaguid: str | None,
        transports: list[str] | None,
        now: datetime | None = None,
    ) -> VerifyContact: ...

    def revoke_contact(
        self, contact_id: str, *, org_id: str, now: datetime | None = None
    ) -> tuple[VerifyContact, int]: ...

    def upsert_procedure(
        self,
        *,
        org_id: str,
        created_by: str,
        title: str,
        body: str,
        procedure_key: str = DEFAULT_PROCEDURE_KEY,
        now: datetime | None = None,
    ) -> VerifyProcedure: ...

    def get_active_procedure(
        self, org_id: str, *, procedure_key: str = DEFAULT_PROCEDURE_KEY
    ) -> VerifyProcedure | None: ...

    def ensure_default_procedure(
        self, *, org_id: str, created_by: str, now: datetime | None = None
    ) -> VerifyProcedure: ...

    def create_request(
        self,
        *,
        org_id: str,
        contact_id: str,
        requester_user_id: str,
        action: VerifyAction,
        requester_identities_json: str | None = None,
        approve_ttl: timedelta = DEFAULT_APPROVE_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, str]: ...

    def list_requests(self, org_id: str, *, limit: int = 50) -> list[VerifyRequest]: ...

    def get_request(self, request_id: str, *, org_id: str | None = None) -> VerifyRequest | None: ...

    def get_request_by_approve_token(
        self, token: str, *, now: datetime | None = None
    ) -> VerifyRequest | None: ...

    def set_challenge(
        self,
        request_id: str,
        *,
        challenge_b64: str,
        payload_sha256: str,
        challenge_nonce_b64: str | None = None,
        ttl: timedelta = DEFAULT_CHALLENGE_TTL,
        now: datetime | None = None,
    ) -> VerifyRequest: ...

    def clear_challenge(self, request_id: str) -> None: ...

    def update_sign_count(self, contact_id: str, sign_count: int) -> None: ...

    def set_plaid_ownership(
        self,
        request_id: str,
        *,
        status: str,
        detail: str | None,
    ) -> VerifyRequest: ...

    def mark_callback_triggered(
        self,
        request_id: str,
        *,
        provider: str,
        code_hash: str,
        now: datetime | None = None,
    ) -> VerifyRequest: ...

    def mark_callback_skipped(
        self,
        request_id: str,
        *,
        provider: str,
        now: datetime | None = None,
    ) -> VerifyRequest: ...

    def complete_callback_approval(
        self,
        request_id: str,
        *,
        code_hash: str,
        evidence_payload: str,
        evidence_signature: str,
        evidence_key_id: str,
        evidence_algorithm: str,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]: ...

    def list_callback_due(
        self,
        *,
        older_than: datetime,
        limit: int = 50,
    ) -> list[VerifyRequest]: ...

    def approve_request(
        self,
        request_id: str,
        *,
        assertion_json: str,
        evidence_payload: str,
        evidence_signature: str,
        evidence_key_id: str,
        evidence_algorithm: str,
        expected_challenge_b64: str,
        contact_sign_count: int,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]: ...

    def deny_request(
        self,
        request_id: str,
        *,
        note: str | None = None,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]: ...

    def expire_request(self, request_id: str, *, now: datetime | None = None) -> VerifyRequest: ...

    def list_events(self, request_id: str) -> list[ApprovalEvent]: ...


def _parse_transports(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(part for part in raw.split(",") if part)


def _dump_transports(values: list[str] | tuple[str, ...] | None) -> str | None:
    if not values:
        return None
    return ",".join(values)


def _contact_from_parts(
    *,
    id: str,
    org_id: str,
    display_name: str,
    email: str | None,
    phone: str | None,
    status: str,
    contact_source: str,
    enroll_token_expires_at: datetime | None,
    credential_id: str | None,
    public_key: str | None,
    sign_count: int,
    aaguid: str | None,
    transports: str | None,
    created_by: str,
    enrolled_at: datetime | None,
    created_at: datetime,
    updated_at: datetime,
) -> VerifyContact:
    return VerifyContact(
        id=id,
        org_id=org_id,
        display_name=display_name,
        email=email,
        phone=phone,
        status=ContactStatus(status),
        contact_source=ContactSource(contact_source),
        enroll_token_expires_at=enroll_token_expires_at,
        credential_id=credential_id,
        public_key=public_key,
        sign_count=sign_count,
        aaguid=aaguid,
        transports=_parse_transports(transports),
        created_by=created_by,
        enrolled_at=enrolled_at,
        created_at=created_at,
        updated_at=updated_at,
    )


def _request_from_parts(
    *,
    id: str,
    org_id: str,
    contact_id: str,
    requester_user_id: str,
    status: str,
    action_version: int,
    action_type: str,
    origin: str,
    initiator_id: str,
    action_parameters: str,
    display_summary: str,
    canonical_payload: str,
    payload_sha256_value: str,
    approve_token_expires_at: datetime,
    approve_token_used_at: datetime | None,
    procedure_key: str | None,
    procedure_version: int | None,
    procedure_id: str | None,
    challenge_b64: str | None,
    challenge_nonce_b64: str | None,
    challenge_payload_sha256: str | None,
    challenge_issued_at: datetime | None,
    challenge_expires_at: datetime | None,
    callback_status: str,
    callback_provider: str | None,
    callback_triggered_at: datetime | None,
    callback_completed_at: datetime | None,
    callback_code_hash: str | None,
    callback_attempts: int,
    callback_guess_failures: int,
    plaid_ownership_status: str | None,
    plaid_ownership_detail: str | None,
    evidence_payload: str | None,
    evidence_signature: str | None,
    evidence_key_id: str | None,
    evidence_algorithm: str | None,
    decided_at: datetime | None,
    created_at: datetime,
    updated_at: datetime,
    requester_identities_json: str | None = None,
) -> VerifyRequest:
    parameters = json.loads(action_parameters)
    action = parse_action(
        {
            "version": action_version,
            "action_type": action_type,
            "origin": origin,
            "initiator_id": initiator_id,
            "request_id": id,
            "parameters": parameters,
            "display_summary": display_summary,
        }
    )
    return VerifyRequest(
        id=id,
        org_id=org_id,
        contact_id=contact_id,
        requester_user_id=requester_user_id,
        status=RequestStatus(status),
        action=action,
        canonical_payload=canonical_payload,
        payload_sha256=payload_sha256_value,
        approve_token_expires_at=approve_token_expires_at,
        approve_token_used_at=approve_token_used_at,
        procedure_key=procedure_key,
        procedure_version=procedure_version,
        procedure_id=procedure_id,
        challenge_b64=challenge_b64,
        challenge_nonce_b64=challenge_nonce_b64,
        challenge_payload_sha256=challenge_payload_sha256,
        challenge_issued_at=challenge_issued_at,
        challenge_expires_at=challenge_expires_at,
        callback_status=CallbackStatus(callback_status),
        callback_provider=callback_provider,
        callback_triggered_at=callback_triggered_at,
        callback_completed_at=callback_completed_at,
        callback_code_hash=callback_code_hash,
        callback_attempts=callback_attempts,
        callback_guess_failures=callback_guess_failures,
        plaid_ownership_status=plaid_ownership_status,
        plaid_ownership_detail=plaid_ownership_detail,
        evidence_payload=evidence_payload,
        evidence_signature=evidence_signature,
        evidence_key_id=evidence_key_id,
        evidence_algorithm=evidence_algorithm,
        decided_at=decided_at,
        created_at=created_at,
        updated_at=updated_at,
        requester_identities_json=requester_identities_json,
    )


class MemoryVerifyStore:
    def __init__(self) -> None:
        self._contacts: dict[str, _ContactInternal] = {}
        self._requests: dict[str, tuple[VerifyRequest, str | None]] = {}
        self._events: dict[str, list[ApprovalEvent]] = {}
        self._procedures: dict[str, VerifyProcedure] = {}
        self._lock = threading.Lock()

    def create_contact(
        self,
        *,
        org_id: str,
        display_name: str,
        email: str | None,
        phone: str | None,
        created_by: str,
        contact_source: ContactSource = ContactSource.manual_entry,
        enroll_ttl: timedelta = DEFAULT_ENROLL_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyContact, str]:
        stamp = now or utcnow()
        token = mint_token()
        contact = _contact_from_parts(
            id=new_contact_id(),
            org_id=org_id,
            display_name=display_name.strip(),
            email=email.strip() if email else None,
            phone=phone.strip() if phone else None,
            status=ContactStatus.pending.value,
            contact_source=contact_source.value,
            enroll_token_expires_at=stamp + enroll_ttl,
            credential_id=None,
            public_key=None,
            sign_count=0,
            aaguid=None,
            transports=None,
            created_by=created_by,
            enrolled_at=None,
            created_at=stamp,
            updated_at=stamp,
        )
        with self._lock:
            self._contacts[contact.id] = _ContactInternal(contact, hash_token(token))
        return contact, token

    def list_contacts(self, org_id: str) -> list[VerifyContact]:
        with self._lock:
            rows = [item.contact for item in self._contacts.values() if item.contact.org_id == org_id]
        return sorted(rows, key=lambda row: (row.created_at, row.id), reverse=True)

    def get_contact(self, contact_id: str, *, org_id: str | None = None) -> VerifyContact | None:
        with self._lock:
            item = self._contacts.get(contact_id)
            if item is None:
                return None
            if org_id is not None and item.contact.org_id != org_id:
                return None
            return item.contact

    def get_contact_by_enroll_token(self, token: str, *, now: datetime | None = None) -> VerifyContact | None:
        digest = hash_token(token)
        stamp = now or utcnow()
        with self._lock:
            for item in self._contacts.values():
                if item.enroll_token_hash is None:
                    continue
                if not tokens_equal(item.enroll_token_hash, digest):
                    continue
                contact = item.contact
                if contact.status is not ContactStatus.pending:
                    return None
                if contact.enroll_token_expires_at is None or contact.enroll_token_expires_at <= stamp:
                    return None
                return contact
        return None

    def complete_enrollment(
        self,
        contact_id: str,
        *,
        credential_id: str,
        public_key: str,
        sign_count: int,
        aaguid: str | None,
        transports: list[str] | None,
        now: datetime | None = None,
    ) -> VerifyContact:
        stamp = now or utcnow()
        with self._lock:
            item = self._contacts.get(contact_id)
            if item is None:
                raise VerifyNotFound("Contact not found")
            if item.contact.status is not ContactStatus.pending:
                raise VerifyConflict("Contact is not awaiting enrollment")
            for other in self._contacts.values():
                if other.contact.credential_id == credential_id and other.contact.id != contact_id:
                    raise VerifyConflict("Passkey is already enrolled")
            updated = replace(
                item.contact,
                status=ContactStatus.enrolled,
                enroll_token_expires_at=None,
                credential_id=credential_id,
                public_key=public_key,
                sign_count=sign_count,
                aaguid=aaguid,
                transports=tuple(transports or ()),
                enrolled_at=stamp,
                updated_at=stamp,
            )
            self._contacts[contact_id] = _ContactInternal(updated, None)
            return updated

    def revoke_contact(
        self, contact_id: str, *, org_id: str, now: datetime | None = None
    ) -> tuple[VerifyContact, int]:
        stamp = now or utcnow()
        cancelled = 0
        with self._lock:
            # Lock order matches Postgres approve/revoke: pending requests, then contact.
            pending_ids = [
                request_id
                for request_id, (request, _token) in self._requests.items()
                if request.contact_id == contact_id
                and request.org_id == org_id
                and request.status is RequestStatus.pending
            ]
            item = self._contacts.get(contact_id)
            if item is None or item.contact.org_id != org_id:
                raise VerifyNotFound("Contact not found")
            for request_id in pending_ids:
                request, _token = self._requests[request_id]
                cancelled_row = replace(
                    request,
                    status=RequestStatus.cancelled,
                    approve_token_used_at=stamp,
                    challenge_b64=None,
                    challenge_payload_sha256=None,
                    challenge_issued_at=None,
                    challenge_expires_at=None,
                    updated_at=stamp,
                )
                self._requests[request_id] = (cancelled_row, None)
                cancelled += 1
            updated = replace(
                item.contact,
                status=ContactStatus.revoked,
                enroll_token_expires_at=None,
                updated_at=stamp,
            )
            self._contacts[contact_id] = _ContactInternal(updated, None)
            return updated, cancelled

    def upsert_procedure(
        self,
        *,
        org_id: str,
        created_by: str,
        title: str,
        body: str,
        procedure_key: str = DEFAULT_PROCEDURE_KEY,
        now: datetime | None = None,
    ) -> VerifyProcedure:
        stamp = now or utcnow()
        with self._lock:
            current = self._active_procedure_locked(org_id, procedure_key)
            version = 1 if current is None else current.version + 1
            procedure = VerifyProcedure(
                id=new_procedure_id(),
                org_id=org_id,
                procedure_key=procedure_key,
                version=version,
                title=title.strip(),
                body=body.strip(),
                created_by=created_by,
                created_at=stamp,
            )
            self._procedures[procedure.id] = procedure
            return procedure

    def get_active_procedure(
        self, org_id: str, *, procedure_key: str = DEFAULT_PROCEDURE_KEY
    ) -> VerifyProcedure | None:
        with self._lock:
            return self._active_procedure_locked(org_id, procedure_key)

    def ensure_default_procedure(
        self, *, org_id: str, created_by: str, now: datetime | None = None
    ) -> VerifyProcedure:
        with self._lock:
            existing = self._active_procedure_locked(org_id, DEFAULT_PROCEDURE_KEY)
            if existing is not None:
                return existing
            stamp = now or utcnow()
            procedure = VerifyProcedure(
                id=new_procedure_id(),
                org_id=org_id,
                procedure_key=DEFAULT_PROCEDURE_KEY,
                version=1,
                title=DEFAULT_PROCEDURE_TITLE,
                body=DEFAULT_PROCEDURE_BODY,
                created_by=created_by,
                created_at=stamp,
            )
            self._procedures[procedure.id] = procedure
            return procedure

    def _active_procedure_locked(self, org_id: str, procedure_key: str) -> VerifyProcedure | None:
        rows = [
            row
            for row in self._procedures.values()
            if row.org_id == org_id and row.procedure_key == procedure_key
        ]
        if not rows:
            return None
        return max(rows, key=lambda row: (row.version, row.created_at, row.id))

    def create_request(
        self,
        *,
        org_id: str,
        contact_id: str,
        requester_user_id: str,
        action: VerifyAction,
        requester_identities_json: str | None = None,
        approve_ttl: timedelta = DEFAULT_APPROVE_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, str]:
        stamp = now or utcnow()
        contact = self.get_contact(contact_id, org_id=org_id)
        if contact is None:
            raise VerifyNotFound("Contact not found")
        if contact.status is not ContactStatus.enrolled:
            raise VerifyConflict("Contact has not enrolled a passkey")
        procedure = self.ensure_default_procedure(org_id=org_id, created_by=requester_user_id, now=stamp)
        token = mint_token()
        payload = canonical_action_payload(action)
        digest = payload_sha256(payload)
        request = _request_from_parts(
            id=action.request_id,
            org_id=org_id,
            contact_id=contact_id,
            requester_user_id=requester_user_id,
            status=RequestStatus.pending.value,
            action_version=action.version,
            action_type=action.action_type.value,
            origin=action.origin.value,
            initiator_id=action.initiator_id,
            action_parameters=json.dumps(action.parameters, separators=(",", ":"), sort_keys=True),
            display_summary=action.display_summary,
            canonical_payload=payload,
            payload_sha256_value=digest,
            approve_token_expires_at=stamp + approve_ttl,
            approve_token_used_at=None,
            procedure_key=procedure.procedure_key,
            procedure_version=procedure.version,
            procedure_id=procedure.id,
            challenge_b64=None,
            challenge_nonce_b64=None,
            challenge_payload_sha256=None,
            challenge_issued_at=None,
            challenge_expires_at=None,
            callback_status=CallbackStatus.none.value,
            callback_provider=None,
            callback_triggered_at=None,
            callback_completed_at=None,
            callback_code_hash=None,
            callback_attempts=0,
            callback_guess_failures=0,
            plaid_ownership_status=None,
            plaid_ownership_detail=None,
            evidence_payload=None,
            evidence_signature=None,
            evidence_key_id=None,
            evidence_algorithm=None,
            decided_at=None,
            created_at=stamp,
            updated_at=stamp,
            requester_identities_json=requester_identities_json,
        )
        with self._lock:
            if request.id in self._requests:
                raise VerifyConflict("Request id already exists")
            self._requests[request.id] = (request, hash_token(token))
            self._events[request.id] = []
        return request, token

    def list_requests(self, org_id: str, *, limit: int = 50) -> list[VerifyRequest]:
        with self._lock:
            rows = [row for row, _token in self._requests.values() if row.org_id == org_id]
        rows.sort(key=lambda row: (row.created_at, row.id), reverse=True)
        return rows[:limit]

    def get_request(self, request_id: str, *, org_id: str | None = None) -> VerifyRequest | None:
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                return None
            request, _token = item
            if org_id is not None and request.org_id != org_id:
                return None
            return request

    def get_request_by_approve_token(
        self, token: str, *, now: datetime | None = None
    ) -> VerifyRequest | None:
        digest = hash_token(token)
        stamp = now or utcnow()
        with self._lock:
            for request, token_hash in self._requests.values():
                if token_hash is None or not tokens_equal(token_hash, digest):
                    continue
                if request.approve_token_used_at is not None:
                    return None
                if request.status is not RequestStatus.pending:
                    return None
                if request.approve_token_expires_at <= stamp:
                    return None
                return request
        return None

    def set_challenge(
        self,
        request_id: str,
        *,
        challenge_b64: str,
        payload_sha256: str,
        challenge_nonce_b64: str | None = None,
        ttl: timedelta = DEFAULT_CHALLENGE_TTL,
        now: datetime | None = None,
    ) -> VerifyRequest:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, token_hash = item
            if request.status is not RequestStatus.pending:
                raise VerifyConflict("Request is not pending")
            if payload_sha256 != request.payload_sha256:
                raise VerifyConflict("Challenge payload does not match the request")
            updated = replace(
                request,
                challenge_b64=challenge_b64,
                challenge_nonce_b64=challenge_nonce_b64,
                challenge_payload_sha256=payload_sha256,
                challenge_issued_at=stamp,
                challenge_expires_at=stamp + ttl,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, token_hash)
            return updated

    def clear_challenge(self, request_id: str) -> None:
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                return
            request, token_hash = item
            updated = replace(
                request,
                challenge_b64=None,
                challenge_nonce_b64=None,
                challenge_payload_sha256=None,
                challenge_issued_at=None,
                challenge_expires_at=None,
            )
            self._requests[request_id] = (updated, token_hash)

    def update_sign_count(self, contact_id: str, sign_count: int) -> None:
        with self._lock:
            item = self._contacts.get(contact_id)
            if item is None:
                raise VerifyNotFound("Contact not found")
            updated = replace(item.contact, sign_count=sign_count, updated_at=utcnow())
            self._contacts[contact_id] = _ContactInternal(updated, item.enroll_token_hash)

    def set_plaid_ownership(
        self,
        request_id: str,
        *,
        status: str,
        detail: str | None,
    ) -> VerifyRequest:
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, token_hash = item
            updated = replace(
                request,
                plaid_ownership_status=status,
                plaid_ownership_detail=detail,
                updated_at=utcnow(),
            )
            self._requests[request_id] = (updated, token_hash)
            return updated

    def mark_callback_triggered(
        self,
        request_id: str,
        *,
        provider: str,
        code_hash: str,
        now: datetime | None = None,
    ) -> VerifyRequest:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, token_hash = item
            if request.status is not RequestStatus.pending:
                raise VerifyConflict("Request is not pending")
            if request.callback_status is CallbackStatus.triggered:
                return request
            if request.callback_status is CallbackStatus.completed:
                raise VerifyConflict("Callback already completed")
            if request.callback_attempts >= MAX_CALLBACK_TRIGGERS:
                raise VerifyConflict("Callback re-trigger limit reached")
            updated = replace(
                request,
                callback_status=CallbackStatus.triggered,
                callback_provider=provider,
                callback_triggered_at=stamp,
                callback_code_hash=code_hash,
                callback_attempts=request.callback_attempts + 1,
                callback_guess_failures=0,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, token_hash)
            return updated

    def mark_callback_skipped(
        self,
        request_id: str,
        *,
        provider: str,
        now: datetime | None = None,
    ) -> VerifyRequest:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, token_hash = item
            if request.status is not RequestStatus.pending:
                raise VerifyConflict("Request is not pending")
            if request.callback_status is CallbackStatus.triggered:
                raise VerifyConflict("Callback already triggered")
            if request.callback_status is CallbackStatus.completed:
                raise VerifyConflict("Callback already completed")
            if request.callback_status is CallbackStatus.skipped:
                return request
            updated = replace(
                request,
                callback_status=CallbackStatus.skipped,
                callback_provider=provider,
                callback_code_hash=None,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, token_hash)
            return updated

    def complete_callback_approval(
        self,
        request_id: str,
        *,
        code_hash: str,
        evidence_payload: str,
        evidence_signature: str,
        evidence_key_id: str,
        evidence_algorithm: str,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, token_hash = item
            if request.status is not RequestStatus.pending:
                raise VerifyConflict("Request is not pending")
            if request.callback_status is not CallbackStatus.triggered:
                raise VerifyConflict("Callback has not been triggered")
            if not request.callback_code_hash or not tokens_equal(request.callback_code_hash, code_hash):
                failures = request.callback_guess_failures + 1
                if failures >= MAX_CALLBACK_CODE_GUESSES:
                    locked = replace(
                        request,
                        callback_status=CallbackStatus.failed,
                        callback_code_hash=None,
                        callback_guess_failures=failures,
                        updated_at=stamp,
                    )
                    self._requests[request_id] = (locked, token_hash)
                    raise VerifyConflict("Callback code locked after too many attempts")
                updated = replace(
                    request,
                    callback_guess_failures=failures,
                    updated_at=stamp,
                )
                self._requests[request_id] = (updated, token_hash)
                raise VerifyConflict("Callback code is invalid")
            contact_item = self._contacts.get(request.contact_id)
            if contact_item is None or contact_item.contact.status is not ContactStatus.enrolled:
                raise VerifyConflict("Contact passkey is not enrolled")
            event = ApprovalEvent(
                id=new_event_id(),
                request_id=request_id,
                decision=Decision.approved,
                payload_sha256=request.payload_sha256,
                assertion_json=None,
                note="callback_fallback",
                created_at=stamp,
            )
            updated = replace(
                request,
                status=RequestStatus.approved,
                approve_token_used_at=stamp,
                challenge_b64=None,
                challenge_nonce_b64=None,
                challenge_payload_sha256=None,
                challenge_issued_at=None,
                challenge_expires_at=None,
                callback_status=CallbackStatus.completed,
                callback_completed_at=stamp,
                callback_code_hash=None,
                callback_guess_failures=0,
                evidence_payload=evidence_payload,
                evidence_signature=evidence_signature,
                evidence_key_id=evidence_key_id,
                evidence_algorithm=evidence_algorithm,
                decided_at=stamp,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, None)
            self._events.setdefault(request_id, []).append(event)
            return updated, event

    def list_callback_due(
        self,
        *,
        older_than: datetime,
        limit: int = 50,
    ) -> list[VerifyRequest]:
        due_statuses = {CallbackStatus.none, CallbackStatus.failed}
        with self._lock:
            rows = [
                request
                for request, _token in self._requests.values()
                if request.status is RequestStatus.pending
                and request.callback_status in due_statuses
                and request.callback_attempts < MAX_CALLBACK_TRIGGERS
                and request.created_at <= older_than
            ]
        rows.sort(key=lambda row: (row.created_at, row.id))
        return rows[:limit]

    def approve_request(
        self,
        request_id: str,
        *,
        assertion_json: str,
        evidence_payload: str,
        evidence_signature: str,
        evidence_key_id: str,
        evidence_algorithm: str,
        expected_challenge_b64: str,
        contact_sign_count: int,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, _token_hash = item
            if request.status is not RequestStatus.pending:
                raise VerifyConflict("Request is not pending")
            if request.approve_token_used_at is not None:
                raise VerifyConflict("Approval token already used")
            if request.approve_token_expires_at <= stamp:
                raise VerifyConflict("Approval token expired")
            if not request.challenge_b64 or request.challenge_b64 != expected_challenge_b64:
                raise VerifyConflict("Challenge does not match this approval")
            contact_item = self._contacts.get(request.contact_id)
            if contact_item is None or contact_item.contact.status is not ContactStatus.enrolled:
                raise VerifyConflict("Contact passkey is not enrolled")
            event = ApprovalEvent(
                id=new_event_id(),
                request_id=request_id,
                decision=Decision.approved,
                payload_sha256=request.payload_sha256,
                assertion_json=assertion_json,
                note=None,
                created_at=stamp,
            )
            updated = replace(
                request,
                status=RequestStatus.approved,
                approve_token_used_at=stamp,
                challenge_b64=None,
                challenge_nonce_b64=None,
                challenge_payload_sha256=None,
                challenge_issued_at=None,
                challenge_expires_at=None,
                callback_status=(
                    CallbackStatus.skipped
                    if request.callback_status is CallbackStatus.none
                    else request.callback_status
                ),
                evidence_payload=evidence_payload,
                evidence_signature=evidence_signature,
                evidence_key_id=evidence_key_id,
                evidence_algorithm=evidence_algorithm,
                decided_at=stamp,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, None)
            self._contacts[request.contact_id] = _ContactInternal(
                replace(contact_item.contact, sign_count=contact_sign_count, updated_at=stamp),
                contact_item.enroll_token_hash,
            )
            self._events.setdefault(request_id, []).append(event)
            return updated, event

    def deny_request(
        self,
        request_id: str,
        *,
        note: str | None = None,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, _token_hash = item
            if request.status is not RequestStatus.pending:
                raise VerifyConflict("Request is not pending")
            if request.approve_token_used_at is not None:
                raise VerifyConflict("Approval token already used")
            if request.approve_token_expires_at <= stamp:
                raise VerifyConflict("Approval token expired")
            event = ApprovalEvent(
                id=new_event_id(),
                request_id=request_id,
                decision=Decision.denied,
                payload_sha256=request.payload_sha256,
                assertion_json=None,
                note=note,
                created_at=stamp,
            )
            updated = replace(
                request,
                status=RequestStatus.denied,
                approve_token_used_at=stamp,
                challenge_b64=None,
                challenge_nonce_b64=None,
                challenge_payload_sha256=None,
                challenge_issued_at=None,
                challenge_expires_at=None,
                decided_at=stamp,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, None)
            self._events.setdefault(request_id, []).append(event)
            return updated, event

    def expire_request(self, request_id: str, *, now: datetime | None = None) -> VerifyRequest:
        stamp = now or utcnow()
        with self._lock:
            item = self._requests.get(request_id)
            if item is None:
                raise VerifyNotFound("Request not found")
            request, token_hash = item
            if request.status is not RequestStatus.pending:
                return request
            updated = replace(
                request,
                status=RequestStatus.expired,
                challenge_b64=None,
                challenge_nonce_b64=None,
                challenge_payload_sha256=None,
                challenge_expires_at=None,
                updated_at=stamp,
            )
            self._requests[request_id] = (updated, token_hash)
            return updated

    def list_events(self, request_id: str) -> list[ApprovalEvent]:
        with self._lock:
            return list(self._events.get(request_id, []))


class PostgresVerifyStore:
    def __init__(self, database_url: str | None = None, engine: object | None = None) -> None:
        if engine is None:
            if not database_url:
                raise RuntimeError("PostgresVerifyStore requires a database url or an engine")
            from sqlalchemy import create_engine

            engine = create_engine(database_url, pool_pre_ping=True, hide_parameters=True)
        self.engine = engine
        self._session_factory = sessionmaker(engine, expire_on_commit=False)  # type: ignore[arg-type]

    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def create_contact(
        self,
        *,
        org_id: str,
        display_name: str,
        email: str | None,
        phone: str | None,
        created_by: str,
        contact_source: ContactSource = ContactSource.manual_entry,
        enroll_ttl: timedelta = DEFAULT_ENROLL_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyContact, str]:
        stamp = now or utcnow()
        token = mint_token()
        contact_id = new_contact_id()
        with self._session() as session:
            row = VerifyContactRow(
                id=contact_id,
                org_id=org_id,
                display_name=display_name.strip(),
                email=email.strip() if email else None,
                phone=phone.strip() if phone else None,
                status=ContactStatus.pending.value,
                contact_source=contact_source.value,
                enroll_token_hash=hash_token(token),
                enroll_token_expires_at=stamp + enroll_ttl,
                credential_id=None,
                public_key=None,
                sign_count=0,
                aaguid=None,
                transports=None,
                created_by=created_by,
                enrolled_at=None,
                created_at=stamp,
                updated_at=stamp,
            )
            session.add(row)
            session.flush()
            return _contact_from_row(row), token

    def list_contacts(self, org_id: str) -> list[VerifyContact]:
        with self._session() as session:
            rows = session.scalars(
                select(VerifyContactRow)
                .where(VerifyContactRow.org_id == org_id)
                .order_by(VerifyContactRow.created_at.desc(), VerifyContactRow.id.desc())
            ).all()
            return [_contact_from_row(row) for row in rows]

    def get_contact(self, contact_id: str, *, org_id: str | None = None) -> VerifyContact | None:
        with self._session() as session:
            row = session.get(VerifyContactRow, contact_id)
            if row is None:
                return None
            if org_id is not None and row.org_id != org_id:
                return None
            return _contact_from_row(row)

    def get_contact_by_enroll_token(self, token: str, *, now: datetime | None = None) -> VerifyContact | None:
        digest = hash_token(token)
        stamp = now or utcnow()
        with self._session() as session:
            row = session.scalars(
                select(VerifyContactRow).where(VerifyContactRow.enroll_token_hash == digest)
            ).first()
            if row is None:
                return None
            if row.status != ContactStatus.pending.value:
                return None
            if row.enroll_token_expires_at is None or row.enroll_token_expires_at <= stamp:
                return None
            return _contact_from_row(row)

    def complete_enrollment(
        self,
        contact_id: str,
        *,
        credential_id: str,
        public_key: str,
        sign_count: int,
        aaguid: str | None,
        transports: list[str] | None,
        now: datetime | None = None,
    ) -> VerifyContact:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.get(VerifyContactRow, contact_id)
            if row is None:
                raise VerifyNotFound("Contact not found")
            if row.status != ContactStatus.pending.value:
                raise VerifyConflict("Contact is not awaiting enrollment")
            clash = session.scalars(
                select(VerifyContactRow).where(
                    VerifyContactRow.credential_id == credential_id,
                    VerifyContactRow.id != contact_id,
                )
            ).first()
            if clash is not None:
                raise VerifyConflict("Passkey is already enrolled")
            row.status = ContactStatus.enrolled.value
            row.enroll_token_hash = None
            row.enroll_token_expires_at = None
            row.credential_id = credential_id
            row.public_key = public_key
            row.sign_count = sign_count
            row.aaguid = aaguid
            row.transports = _dump_transports(transports)
            row.enrolled_at = stamp
            row.updated_at = stamp
            session.flush()
            return _contact_from_row(row)

    def revoke_contact(
        self, contact_id: str, *, org_id: str, now: datetime | None = None
    ) -> tuple[VerifyContact, int]:
        stamp = now or utcnow()
        with self._session() as session:
            # Same lock order as approve_request: pending requests first, then contact.
            # Avoid mutating the contact before the request FOR UPDATE (autoflush deadlock).
            pending = session.scalars(
                select(VerifyRequestRow)
                .where(
                    VerifyRequestRow.contact_id == contact_id,
                    VerifyRequestRow.org_id == org_id,
                    VerifyRequestRow.status == RequestStatus.pending.value,
                )
                .order_by(VerifyRequestRow.id.asc())
                .with_for_update()
            ).all()
            row = session.scalars(
                select(VerifyContactRow)
                .where(VerifyContactRow.id == contact_id, VerifyContactRow.org_id == org_id)
                .with_for_update()
            ).first()
            if row is None:
                raise VerifyNotFound("Contact not found")
            for request_row in pending:
                request_row.status = RequestStatus.cancelled.value
                request_row.approve_token_hash = None
                request_row.approve_token_used_at = stamp
                request_row.challenge_b64 = None
                request_row.challenge_payload_sha256 = None
                request_row.challenge_issued_at = None
                request_row.challenge_expires_at = None
                request_row.updated_at = stamp
            row.status = ContactStatus.revoked.value
            row.enroll_token_hash = None
            row.enroll_token_expires_at = None
            row.updated_at = stamp
            session.flush()
            return _contact_from_row(row), len(pending)

    def upsert_procedure(
        self,
        *,
        org_id: str,
        created_by: str,
        title: str,
        body: str,
        procedure_key: str = DEFAULT_PROCEDURE_KEY,
        now: datetime | None = None,
    ) -> VerifyProcedure:
        stamp = now or utcnow()
        with self._session() as session:
            current = session.scalars(
                select(VerifyProcedureRow)
                .where(
                    VerifyProcedureRow.org_id == org_id,
                    VerifyProcedureRow.procedure_key == procedure_key,
                )
                .order_by(VerifyProcedureRow.version.desc())
                .limit(1)
                .with_for_update()
            ).first()
            version = 1 if current is None else int(current.version) + 1
            row = VerifyProcedureRow(
                id=new_procedure_id(),
                org_id=org_id,
                procedure_key=procedure_key,
                version=version,
                title=title.strip(),
                body=body.strip(),
                created_by=created_by,
                created_at=stamp,
            )
            session.add(row)
            session.flush()
            return _procedure_from_row(row)

    def get_active_procedure(
        self, org_id: str, *, procedure_key: str = DEFAULT_PROCEDURE_KEY
    ) -> VerifyProcedure | None:
        with self._session() as session:
            row = session.scalars(
                select(VerifyProcedureRow)
                .where(
                    VerifyProcedureRow.org_id == org_id,
                    VerifyProcedureRow.procedure_key == procedure_key,
                )
                .order_by(VerifyProcedureRow.version.desc())
                .limit(1)
            ).first()
            return None if row is None else _procedure_from_row(row)

    def ensure_default_procedure(
        self, *, org_id: str, created_by: str, now: datetime | None = None
    ) -> VerifyProcedure:
        existing = self.get_active_procedure(org_id)
        if existing is not None:
            return existing
        from sqlalchemy.exc import IntegrityError

        try:
            return self.upsert_procedure(
                org_id=org_id,
                created_by=created_by,
                title=DEFAULT_PROCEDURE_TITLE,
                body=DEFAULT_PROCEDURE_BODY,
                now=now,
            )
        except IntegrityError:
            # Concurrent first insert hit unique (org_id, procedure_key, version).
            existing = self.get_active_procedure(org_id)
            if existing is not None:
                return existing
            raise

    def create_request(
        self,
        *,
        org_id: str,
        contact_id: str,
        requester_user_id: str,
        action: VerifyAction,
        requester_identities_json: str | None = None,
        approve_ttl: timedelta = DEFAULT_APPROVE_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, str]:
        stamp = now or utcnow()
        token = mint_token()
        payload = canonical_action_payload(action)
        digest = payload_sha256(payload)
        procedure = self.ensure_default_procedure(
            org_id=org_id, created_by=requester_user_id, now=stamp
        )
        with self._session() as session:
            contact = session.get(VerifyContactRow, contact_id)
            if contact is None or contact.org_id != org_id:
                raise VerifyNotFound("Contact not found")
            if contact.status != ContactStatus.enrolled.value:
                raise VerifyConflict("Contact has not enrolled a passkey")
            row = VerifyRequestRow(
                id=action.request_id,
                org_id=org_id,
                contact_id=contact_id,
                requester_user_id=requester_user_id,
                status=RequestStatus.pending.value,
                action_version=action.version,
                action_type=action.action_type.value,
                origin=action.origin.value,
                initiator_id=action.initiator_id,
                action_parameters=json.dumps(action.parameters, separators=(",", ":"), sort_keys=True),
                display_summary=action.display_summary,
                canonical_payload=payload,
                payload_sha256=digest,
                approve_token_hash=hash_token(token),
                approve_token_expires_at=stamp + approve_ttl,
                approve_token_used_at=None,
                procedure_key=procedure.procedure_key,
                procedure_version=procedure.version,
                procedure_id=procedure.id,
                callback_status=CallbackStatus.none.value,
                callback_attempts=0,
                callback_guess_failures=0,
                requester_identities_json=requester_identities_json,
                created_at=stamp,
                updated_at=stamp,
            )
            session.add(row)
            session.flush()
            return _request_from_row(row), token

    def list_requests(self, org_id: str, *, limit: int = 50) -> list[VerifyRequest]:
        with self._session() as session:
            rows = session.scalars(
                select(VerifyRequestRow)
                .where(VerifyRequestRow.org_id == org_id)
                .order_by(VerifyRequestRow.created_at.desc(), VerifyRequestRow.id.desc())
                .limit(limit)
            ).all()
            return [_request_from_row(row) for row in rows]

    def get_request(self, request_id: str, *, org_id: str | None = None) -> VerifyRequest | None:
        with self._session() as session:
            row = session.get(VerifyRequestRow, request_id)
            if row is None:
                return None
            if org_id is not None and row.org_id != org_id:
                return None
            return _request_from_row(row)

    def get_request_by_approve_token(
        self, token: str, *, now: datetime | None = None
    ) -> VerifyRequest | None:
        digest = hash_token(token)
        stamp = now or utcnow()
        with self._session() as session:
            row = session.scalars(
                select(VerifyRequestRow).where(VerifyRequestRow.approve_token_hash == digest)
            ).first()
            if row is None:
                return None
            if row.approve_token_used_at is not None:
                return None
            if row.status != RequestStatus.pending.value:
                return None
            if row.approve_token_expires_at <= stamp:
                return None
            return _request_from_row(row)

    def set_challenge(
        self,
        request_id: str,
        *,
        challenge_b64: str,
        payload_sha256: str,
        challenge_nonce_b64: str | None = None,
        ttl: timedelta = DEFAULT_CHALLENGE_TTL,
        now: datetime | None = None,
    ) -> VerifyRequest:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.get(VerifyRequestRow, request_id)
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                raise VerifyConflict("Request is not pending")
            if payload_sha256 != row.payload_sha256:
                raise VerifyConflict("Challenge payload does not match the request")
            row.challenge_b64 = challenge_b64
            row.challenge_nonce_b64 = challenge_nonce_b64
            row.challenge_payload_sha256 = payload_sha256
            row.challenge_issued_at = stamp
            row.challenge_expires_at = stamp + ttl
            row.updated_at = stamp
            session.flush()
            return _request_from_row(row)

    def clear_challenge(self, request_id: str) -> None:
        with self._session() as session:
            row = session.get(VerifyRequestRow, request_id)
            if row is None:
                return
            row.challenge_b64 = None
            row.challenge_nonce_b64 = None
            row.challenge_payload_sha256 = None
            row.challenge_issued_at = None
            row.challenge_expires_at = None

    def update_sign_count(self, contact_id: str, sign_count: int) -> None:
        with self._session() as session:
            row = session.get(VerifyContactRow, contact_id)
            if row is None:
                raise VerifyNotFound("Contact not found")
            row.sign_count = sign_count
            row.updated_at = utcnow()

    def set_plaid_ownership(
        self,
        request_id: str,
        *,
        status: str,
        detail: str | None,
    ) -> VerifyRequest:
        with self._session() as session:
            row = session.get(VerifyRequestRow, request_id)
            if row is None:
                raise VerifyNotFound("Request not found")
            row.plaid_ownership_status = status
            row.plaid_ownership_detail = detail
            row.updated_at = utcnow()
            session.flush()
            return _request_from_row(row)

    def mark_callback_triggered(
        self,
        request_id: str,
        *,
        provider: str,
        code_hash: str,
        now: datetime | None = None,
    ) -> VerifyRequest:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.scalars(
                select(VerifyRequestRow).where(VerifyRequestRow.id == request_id).with_for_update()
            ).first()
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                raise VerifyConflict("Request is not pending")
            if row.callback_status == CallbackStatus.triggered.value:
                return _request_from_row(row)
            if row.callback_status == CallbackStatus.completed.value:
                raise VerifyConflict("Callback already completed")
            if int(row.callback_attempts or 0) >= MAX_CALLBACK_TRIGGERS:
                raise VerifyConflict("Callback re-trigger limit reached")
            row.callback_status = CallbackStatus.triggered.value
            row.callback_provider = provider
            row.callback_triggered_at = stamp
            row.callback_code_hash = code_hash
            row.callback_attempts = int(row.callback_attempts or 0) + 1
            row.callback_guess_failures = 0
            row.updated_at = stamp
            session.flush()
            return _request_from_row(row)

    def mark_callback_skipped(
        self,
        request_id: str,
        *,
        provider: str,
        now: datetime | None = None,
    ) -> VerifyRequest:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.scalars(
                select(VerifyRequestRow).where(VerifyRequestRow.id == request_id).with_for_update()
            ).first()
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                raise VerifyConflict("Request is not pending")
            if row.callback_status == CallbackStatus.triggered.value:
                raise VerifyConflict("Callback already triggered")
            if row.callback_status == CallbackStatus.completed.value:
                raise VerifyConflict("Callback already completed")
            if row.callback_status == CallbackStatus.skipped.value:
                return _request_from_row(row)
            row.callback_status = CallbackStatus.skipped.value
            row.callback_provider = provider
            row.callback_code_hash = None
            row.updated_at = stamp
            session.flush()
            return _request_from_row(row)

    def complete_callback_approval(
        self,
        request_id: str,
        *,
        code_hash: str,
        evidence_payload: str,
        evidence_signature: str,
        evidence_key_id: str,
        evidence_algorithm: str,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]:
        stamp = now or utcnow()
        conflict: str | None = None
        result: tuple[VerifyRequest, ApprovalEvent] | None = None
        # Wrong-guess counters must commit before raising, so raise after the
        # session context exits (``_session`` rolls back on exception).
        with self._session() as session:
            row = session.scalars(
                select(VerifyRequestRow).where(VerifyRequestRow.id == request_id).with_for_update()
            ).first()
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                raise VerifyConflict("Request is not pending")
            if row.callback_status != CallbackStatus.triggered.value:
                raise VerifyConflict("Callback has not been triggered")
            if not row.callback_code_hash or not tokens_equal(row.callback_code_hash, code_hash):
                failures = int(getattr(row, "callback_guess_failures", 0) or 0) + 1
                row.callback_guess_failures = failures
                row.updated_at = stamp
                if failures >= MAX_CALLBACK_CODE_GUESSES:
                    row.callback_status = CallbackStatus.failed.value
                    row.callback_code_hash = None
                    conflict = "Callback code locked after too many attempts"
                else:
                    conflict = "Callback code is invalid"
                session.flush()
            else:
                contact = session.scalars(
                    select(VerifyContactRow)
                    .where(VerifyContactRow.id == row.contact_id)
                    .with_for_update()
                ).first()
                if contact is None or contact.status != ContactStatus.enrolled.value:
                    raise VerifyConflict("Contact passkey is not enrolled")
                event_row = VerifyApprovalEventRow(
                    id=new_event_id(),
                    request_id=request_id,
                    decision=Decision.approved.value,
                    payload_sha256=row.payload_sha256,
                    assertion_json=None,
                    note="callback_fallback",
                    created_at=stamp,
                )
                row.status = RequestStatus.approved.value
                row.approve_token_hash = None
                row.approve_token_used_at = stamp
                row.challenge_b64 = None
                row.challenge_payload_sha256 = None
                row.challenge_issued_at = None
                row.challenge_expires_at = None
                row.callback_status = CallbackStatus.completed.value
                row.callback_completed_at = stamp
                row.callback_code_hash = None
                row.callback_guess_failures = 0
                row.evidence_payload = evidence_payload
                row.evidence_signature = evidence_signature
                row.evidence_key_id = evidence_key_id
                row.evidence_algorithm = evidence_algorithm
                row.decided_at = stamp
                row.updated_at = stamp
                session.add(event_row)
                session.flush()
                result = (_request_from_row(row), _event_from_row(event_row))
        if conflict is not None:
            raise VerifyConflict(conflict)
        assert result is not None
        return result

    def list_callback_due(
        self,
        *,
        older_than: datetime,
        limit: int = 50,
    ) -> list[VerifyRequest]:
        with self._session() as session:
            rows = session.scalars(
                select(VerifyRequestRow)
                .where(
                    VerifyRequestRow.status == RequestStatus.pending.value,
                    VerifyRequestRow.callback_status.in_(
                        (CallbackStatus.none.value, CallbackStatus.failed.value)
                    ),
                    VerifyRequestRow.callback_attempts < MAX_CALLBACK_TRIGGERS,
                    VerifyRequestRow.created_at <= older_than,
                )
                .order_by(VerifyRequestRow.created_at.asc(), VerifyRequestRow.id.asc())
                .limit(limit)
            ).all()
            return [_request_from_row(row) for row in rows]

    def approve_request(
        self,
        request_id: str,
        *,
        assertion_json: str,
        evidence_payload: str,
        evidence_signature: str,
        evidence_key_id: str,
        evidence_algorithm: str,
        expected_challenge_b64: str,
        contact_sign_count: int,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.scalars(
                select(VerifyRequestRow).where(VerifyRequestRow.id == request_id).with_for_update()
            ).first()
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                raise VerifyConflict("Request is not pending")
            if row.approve_token_used_at is not None:
                raise VerifyConflict("Approval token already used")
            if row.approve_token_expires_at <= stamp:
                raise VerifyConflict("Approval token expired")
            if not row.challenge_b64 or row.challenge_b64 != expected_challenge_b64:
                raise VerifyConflict("Challenge does not match this approval")
            contact = session.scalars(
                select(VerifyContactRow)
                .where(VerifyContactRow.id == row.contact_id)
                .with_for_update()
            ).first()
            if contact is None or contact.status != ContactStatus.enrolled.value:
                raise VerifyConflict("Contact passkey is not enrolled")
            event_row = VerifyApprovalEventRow(
                id=new_event_id(),
                request_id=request_id,
                decision=Decision.approved.value,
                payload_sha256=row.payload_sha256,
                assertion_json=assertion_json,
                note=None,
                created_at=stamp,
            )
            row.status = RequestStatus.approved.value
            row.approve_token_hash = None
            row.approve_token_used_at = stamp
            row.challenge_b64 = None
            row.challenge_nonce_b64 = None
            row.challenge_payload_sha256 = None
            row.challenge_issued_at = None
            row.challenge_expires_at = None
            if row.callback_status == CallbackStatus.none.value:
                row.callback_status = CallbackStatus.skipped.value
            row.evidence_payload = evidence_payload
            row.evidence_signature = evidence_signature
            row.evidence_key_id = evidence_key_id
            row.evidence_algorithm = evidence_algorithm
            row.decided_at = stamp
            row.updated_at = stamp
            contact.sign_count = contact_sign_count
            contact.updated_at = stamp
            session.add(event_row)
            session.flush()
            return _request_from_row(row), _event_from_row(event_row)

    def deny_request(
        self,
        request_id: str,
        *,
        note: str | None = None,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, ApprovalEvent]:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.scalars(
                select(VerifyRequestRow).where(VerifyRequestRow.id == request_id).with_for_update()
            ).first()
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                raise VerifyConflict("Request is not pending")
            if row.approve_token_used_at is not None:
                raise VerifyConflict("Approval token already used")
            if row.approve_token_expires_at <= stamp:
                raise VerifyConflict("Approval token expired")
            event_row = VerifyApprovalEventRow(
                id=new_event_id(),
                request_id=request_id,
                decision=Decision.denied.value,
                payload_sha256=row.payload_sha256,
                assertion_json=None,
                note=note,
                created_at=stamp,
            )
            row.status = RequestStatus.denied.value
            row.approve_token_hash = None
            row.approve_token_used_at = stamp
            row.challenge_b64 = None
            row.challenge_nonce_b64 = None
            row.challenge_payload_sha256 = None
            row.challenge_issued_at = None
            row.challenge_expires_at = None
            row.decided_at = stamp
            row.updated_at = stamp
            session.add(event_row)
            session.flush()
            return _request_from_row(row), _event_from_row(event_row)

    def expire_request(self, request_id: str, *, now: datetime | None = None) -> VerifyRequest:
        stamp = now or utcnow()
        with self._session() as session:
            row = session.get(VerifyRequestRow, request_id)
            if row is None:
                raise VerifyNotFound("Request not found")
            if row.status != RequestStatus.pending.value:
                return _request_from_row(row)
            row.status = RequestStatus.expired.value
            row.challenge_b64 = None
            row.challenge_nonce_b64 = None
            row.challenge_payload_sha256 = None
            row.challenge_issued_at = None
            row.challenge_expires_at = None
            row.updated_at = stamp
            session.flush()
            return _request_from_row(row)

    def list_events(self, request_id: str) -> list[ApprovalEvent]:
        with self._session() as session:
            rows = session.scalars(
                select(VerifyApprovalEventRow)
                .where(VerifyApprovalEventRow.request_id == request_id)
                .order_by(VerifyApprovalEventRow.created_at.asc())
            ).all()
            return [_event_from_row(row) for row in rows]


def _contact_from_row(row: VerifyContactRow) -> VerifyContact:
    return _contact_from_parts(
        id=row.id,
        org_id=row.org_id,
        display_name=row.display_name,
        email=row.email,
        phone=row.phone,
        status=row.status,
        contact_source=getattr(row, "contact_source", None) or ContactSource.manual_entry.value,
        enroll_token_expires_at=row.enroll_token_expires_at,
        credential_id=row.credential_id,
        public_key=row.public_key,
        sign_count=row.sign_count,
        aaguid=row.aaguid,
        transports=row.transports,
        created_by=row.created_by,
        enrolled_at=row.enrolled_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _procedure_from_row(row: VerifyProcedureRow) -> VerifyProcedure:
    return VerifyProcedure(
        id=row.id,
        org_id=row.org_id,
        procedure_key=row.procedure_key,
        version=row.version,
        title=row.title,
        body=row.body,
        created_by=row.created_by,
        created_at=row.created_at,
    )


def _request_from_row(row: VerifyRequestRow) -> VerifyRequest:
    return _request_from_parts(
        id=row.id,
        org_id=row.org_id,
        contact_id=row.contact_id,
        requester_user_id=row.requester_user_id,
        status=row.status,
        action_version=row.action_version,
        action_type=row.action_type,
        origin=row.origin,
        initiator_id=row.initiator_id,
        action_parameters=row.action_parameters,
        display_summary=row.display_summary,
        canonical_payload=row.canonical_payload,
        payload_sha256_value=row.payload_sha256,
        approve_token_expires_at=row.approve_token_expires_at,
        approve_token_used_at=row.approve_token_used_at,
        procedure_key=getattr(row, "procedure_key", None),
        procedure_version=getattr(row, "procedure_version", None),
        procedure_id=getattr(row, "procedure_id", None),
        challenge_b64=row.challenge_b64,
        challenge_nonce_b64=getattr(row, "challenge_nonce_b64", None),
        challenge_payload_sha256=row.challenge_payload_sha256,
        challenge_issued_at=getattr(row, "challenge_issued_at", None),
        challenge_expires_at=row.challenge_expires_at,
        callback_status=getattr(row, "callback_status", None) or CallbackStatus.none.value,
        callback_provider=getattr(row, "callback_provider", None),
        callback_triggered_at=getattr(row, "callback_triggered_at", None),
        callback_completed_at=getattr(row, "callback_completed_at", None),
        callback_code_hash=getattr(row, "callback_code_hash", None),
        callback_attempts=int(getattr(row, "callback_attempts", 0) or 0),
        callback_guess_failures=int(getattr(row, "callback_guess_failures", 0) or 0),
        plaid_ownership_status=getattr(row, "plaid_ownership_status", None),
        plaid_ownership_detail=getattr(row, "plaid_ownership_detail", None),
        evidence_payload=row.evidence_payload,
        evidence_signature=row.evidence_signature,
        evidence_key_id=row.evidence_key_id,
        evidence_algorithm=row.evidence_algorithm,
        decided_at=row.decided_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        requester_identities_json=getattr(row, "requester_identities_json", None),
    )


def _event_from_row(row: VerifyApprovalEventRow) -> ApprovalEvent:
    return ApprovalEvent(
        id=row.id,
        request_id=row.request_id,
        decision=Decision(row.decision),
        payload_sha256=row.payload_sha256,
        assertion_json=row.assertion_json,
        note=row.note,
        created_at=row.created_at,
    )


def public_action(action: VerifyAction) -> dict[str, Any]:
    """Action fields safe to show on the public approve page."""

    body = action_dict(action)
    parameters = dict(body["parameters"])
    parameters.pop("account_hash", None)
    body["parameters"] = parameters
    return body


# Re-export enums used by routes/tests without circular imports.
__all__ = [
    "ActionOrigin",
    "ActionType",
    "ApprovalEvent",
    "ContactStatus",
    "Decision",
    "DEFAULT_APPROVE_TTL",
    "DEFAULT_CHALLENGE_TTL",
    "DEFAULT_ENROLL_TTL",
    "MemoryVerifyStore",
    "PostgresVerifyStore",
    "RequestStatus",
    "VerifyConflict",
    "VerifyContact",
    "VerifyNotFound",
    "VerifyRequest",
    "VerifyStore",
    "VerifyStoreError",
    "hash_token",
    "mint_token",
    "new_contact_id",
    "new_event_id",
    "new_request_id",
    "public_action",
    "utcnow",
]
