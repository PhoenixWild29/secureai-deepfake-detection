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

from secureai_shared.db import VerifyApprovalEventRow, VerifyContactRow, VerifyRequestRow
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


class ContactStatus(str, Enum):
    pending = "pending"
    enrolled = "enrolled"
    revoked = "revoked"


class RequestStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    denied = "denied"
    expired = "expired"
    cancelled = "cancelled"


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
    challenge_b64: str | None
    challenge_payload_sha256: str | None
    challenge_expires_at: datetime | None
    evidence_payload: str | None
    evidence_signature: str | None
    evidence_key_id: str | None
    evidence_algorithm: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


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

    def create_request(
        self,
        *,
        org_id: str,
        contact_id: str,
        requester_user_id: str,
        action: VerifyAction,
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
        ttl: timedelta = DEFAULT_CHALLENGE_TTL,
        now: datetime | None = None,
    ) -> VerifyRequest: ...

    def clear_challenge(self, request_id: str) -> None: ...

    def update_sign_count(self, contact_id: str, sign_count: int) -> None: ...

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
    challenge_b64: str | None,
    challenge_payload_sha256: str | None,
    challenge_expires_at: datetime | None,
    evidence_payload: str | None,
    evidence_signature: str | None,
    evidence_key_id: str | None,
    evidence_algorithm: str | None,
    decided_at: datetime | None,
    created_at: datetime,
    updated_at: datetime,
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
        challenge_b64=challenge_b64,
        challenge_payload_sha256=challenge_payload_sha256,
        challenge_expires_at=challenge_expires_at,
        evidence_payload=evidence_payload,
        evidence_signature=evidence_signature,
        evidence_key_id=evidence_key_id,
        evidence_algorithm=evidence_algorithm,
        decided_at=decided_at,
        created_at=created_at,
        updated_at=updated_at,
    )


class MemoryVerifyStore:
    def __init__(self) -> None:
        self._contacts: dict[str, _ContactInternal] = {}
        self._requests: dict[str, tuple[VerifyRequest, str | None]] = {}
        self._events: dict[str, list[ApprovalEvent]] = {}
        self._lock = threading.Lock()

    def create_contact(
        self,
        *,
        org_id: str,
        display_name: str,
        email: str | None,
        phone: str | None,
        created_by: str,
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
            item = self._contacts.get(contact_id)
            if item is None or item.contact.org_id != org_id:
                raise VerifyNotFound("Contact not found")
            updated = replace(
                item.contact,
                status=ContactStatus.revoked,
                enroll_token_expires_at=None,
                updated_at=stamp,
            )
            self._contacts[contact_id] = _ContactInternal(updated, None)
            for request_id, (request, token_hash) in list(self._requests.items()):
                if request.contact_id != contact_id or request.org_id != org_id:
                    continue
                if request.status is not RequestStatus.pending:
                    continue
                cancelled_row = replace(
                    request,
                    status=RequestStatus.cancelled,
                    approve_token_used_at=stamp,
                    challenge_b64=None,
                    challenge_payload_sha256=None,
                    challenge_expires_at=None,
                    updated_at=stamp,
                )
                self._requests[request_id] = (cancelled_row, None)
                cancelled += 1
            return updated, cancelled

    def create_request(
        self,
        *,
        org_id: str,
        contact_id: str,
        requester_user_id: str,
        action: VerifyAction,
        approve_ttl: timedelta = DEFAULT_APPROVE_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, str]:
        stamp = now or utcnow()
        contact = self.get_contact(contact_id, org_id=org_id)
        if contact is None:
            raise VerifyNotFound("Contact not found")
        if contact.status is not ContactStatus.enrolled:
            raise VerifyConflict("Contact has not enrolled a passkey")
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
            challenge_b64=None,
            challenge_payload_sha256=None,
            challenge_expires_at=None,
            evidence_payload=None,
            evidence_signature=None,
            evidence_key_id=None,
            evidence_algorithm=None,
            decided_at=None,
            created_at=stamp,
            updated_at=stamp,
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
                challenge_payload_sha256=payload_sha256,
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
                challenge_payload_sha256=None,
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
                challenge_payload_sha256=None,
                challenge_expires_at=None,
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
                challenge_payload_sha256=None,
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
            row = session.get(VerifyContactRow, contact_id)
            if row is None or row.org_id != org_id:
                raise VerifyNotFound("Contact not found")
            row.status = ContactStatus.revoked.value
            row.enroll_token_hash = None
            row.enroll_token_expires_at = None
            row.updated_at = stamp
            pending = session.scalars(
                select(VerifyRequestRow)
                .where(
                    VerifyRequestRow.contact_id == contact_id,
                    VerifyRequestRow.org_id == org_id,
                    VerifyRequestRow.status == RequestStatus.pending.value,
                )
                .with_for_update()
            ).all()
            for request_row in pending:
                request_row.status = RequestStatus.cancelled.value
                request_row.approve_token_hash = None
                request_row.approve_token_used_at = stamp
                request_row.challenge_b64 = None
                request_row.challenge_payload_sha256 = None
                request_row.challenge_expires_at = None
                request_row.updated_at = stamp
            session.flush()
            return _contact_from_row(row), len(pending)

    def create_request(
        self,
        *,
        org_id: str,
        contact_id: str,
        requester_user_id: str,
        action: VerifyAction,
        approve_ttl: timedelta = DEFAULT_APPROVE_TTL,
        now: datetime | None = None,
    ) -> tuple[VerifyRequest, str]:
        stamp = now or utcnow()
        token = mint_token()
        payload = canonical_action_payload(action)
        digest = payload_sha256(payload)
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
            row.challenge_payload_sha256 = payload_sha256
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
            row.challenge_payload_sha256 = None
            row.challenge_expires_at = None

    def update_sign_count(self, contact_id: str, sign_count: int) -> None:
        with self._session() as session:
            row = session.get(VerifyContactRow, contact_id)
            if row is None:
                raise VerifyNotFound("Contact not found")
            row.sign_count = sign_count
            row.updated_at = utcnow()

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
            row.challenge_payload_sha256 = None
            row.challenge_expires_at = None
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
            row.challenge_payload_sha256 = None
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
            row.challenge_payload_sha256 = None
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
        challenge_b64=row.challenge_b64,
        challenge_payload_sha256=row.challenge_payload_sha256,
        challenge_expires_at=row.challenge_expires_at,
        evidence_payload=row.evidence_payload,
        evidence_signature=row.evidence_signature,
        evidence_key_id=row.evidence_key_id,
        evidence_algorithm=row.evidence_algorithm,
        decided_at=row.decided_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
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
