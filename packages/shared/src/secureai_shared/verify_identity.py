"""Requester ↔ contact identity checks for SecureAI Verify self-approval.

Self-approval is decided by who the contact *is* (email, phone, or passkey
credential), not by who typed the contact record into the system.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+?[0-9][0-9\-().\s]{5,31}$")


@dataclass(frozen=True)
class MemberIdentities:
    emails: frozenset[str]
    phones: frozenset[str]
    credential_ids: frozenset[str]


def parse_member_identities(raw: str) -> dict[str, MemberIdentities]:
    """Parse ``VERIFY_MEMBER_IDENTITIES`` JSON.

    Forms accepted per user id:
    - ``["a@b.com", "+15551234567", "cred_…"]`` (classified by shape)
    - ``{"emails": […], "phones": […], "credential_ids": […]}``
    """

    cleaned = (raw or "").strip()
    if not cleaned:
        return {}
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise RuntimeError("VERIFY_MEMBER_IDENTITIES must be a JSON object")
    out: dict[str, MemberIdentities] = {}
    for user_id, value in data.items():
        uid = str(user_id).strip()
        if not uid:
            continue
        out[uid] = _parse_one(value)
    return out


def _parse_one(value: object) -> MemberIdentities:
    emails: set[str] = set()
    phones: set[str] = set()
    creds: set[str] = set()
    if isinstance(value, dict):
        for item in value.get("emails") or []:
            emails.add(str(item).strip().lower())
        for item in value.get("phones") or []:
            phones.add(_normalize_phone(str(item)))
        for item in value.get("credential_ids") or []:
            cid = str(item).strip()
            if cid:
                creds.add(cid)
    elif isinstance(value, list):
        for item in value:
            text = str(item).strip()
            if not text:
                continue
            lower = text.lower()
            if _EMAIL.match(lower):
                emails.add(lower)
            elif text.startswith("+") or _PHONE.match(text):
                phones.add(_normalize_phone(text))
            else:
                creds.add(text)
    else:
        raise RuntimeError("VERIFY_MEMBER_IDENTITIES entries must be a list or object")
    emails.discard("")
    phones.discard("")
    return MemberIdentities(
        emails=frozenset(emails),
        phones=frozenset(phones),
        credential_ids=frozenset(creds),
    )


def _normalize_phone(value: str) -> str:
    digits = re.sub(r"[^\d+]", "", value.strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    return digits


def resolve_requester_identities(
    *,
    subject: str,
    configured: Mapping[str, MemberIdentities],
    session_emails: tuple[str, ...] = (),
    session_phones: tuple[str, ...] = (),
) -> MemberIdentities:
    """Merge env-configured identities with session claims (Clerk email/phone)."""

    base = configured.get(subject, MemberIdentities(frozenset(), frozenset(), frozenset()))
    emails = set(base.emails)
    phones = set(base.phones)
    for email in session_emails:
        cleaned = email.strip().lower()
        if cleaned:
            emails.add(cleaned)
    for phone in session_phones:
        cleaned = _normalize_phone(phone)
        if cleaned:
            phones.add(cleaned)
    return MemberIdentities(
        emails=frozenset(emails),
        phones=frozenset(phones),
        credential_ids=base.credential_ids,
    )


def contact_matches_requester(
    *,
    contact: Any,
    identities: MemberIdentities,
    org_contacts: list[Any] | None = None,
) -> bool:
    """True when the contact's email, phone, or credential belongs to the requester."""

    email = getattr(contact, "email", None)
    if isinstance(email, str) and email.strip().lower() in identities.emails:
        return True
    phone = getattr(contact, "phone", None)
    if isinstance(phone, str) and _normalize_phone(phone) in identities.phones:
        return True
    credential_id = getattr(contact, "credential_id", None)
    if isinstance(credential_id, str) and credential_id in identities.credential_ids:
        return True
    # Same passkey enrolled on another contact that already matches the requester.
    if credential_id and org_contacts:
        for other in org_contacts:
            if getattr(other, "id", None) == getattr(contact, "id", None):
                continue
            if getattr(other, "credential_id", None) != credential_id:
                continue
            other_email = getattr(other, "email", None)
            other_phone = getattr(other, "phone", None)
            if isinstance(other_email, str) and other_email.strip().lower() in identities.emails:
                return True
            if isinstance(other_phone, str) and _normalize_phone(other_phone) in identities.phones:
                return True
    return False


def email_domain(address: str) -> str:
    cleaned = address.strip().lower()
    if "<" in cleaned and ">" in cleaned:
        cleaned = cleaned[cleaned.rfind("<") + 1 : cleaned.rfind(">")].strip()
    if "@" not in cleaned:
        return ""
    return cleaned.rsplit("@", 1)[-1].strip(".")


def dkim_aligned_with_from(
    *,
    from_address: str,
    dkim_result: str,
    dkim_domain: str | None,
    dmarc_result: str | None = None,
) -> bool:
    """Require DMARC pass, or DKIM pass with domain alignment to From."""

    dmarc = (dmarc_result or "").strip().lower()
    if dmarc in {"pass", "passed"}:
        return True
    dkim = (dkim_result or "").strip().lower()
    if dkim not in {"pass", "passed"}:
        return False
    domain = (dkim_domain or "").strip().lower().strip(".")
    if not domain:
        return False
    from_dom = email_domain(from_address)
    if not from_dom:
        return False
    return domain == from_dom or from_dom.endswith("." + domain)
