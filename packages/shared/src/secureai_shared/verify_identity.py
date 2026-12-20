"""Requester ↔ contact identity checks for SecureAI Verify self-approval.

At create, the API resolves the requester's verified emails/phones from Clerk
(Backend API) or the AUTH_MODE=dev identity, snapshots them on the request, and
refuses to create when nothing can be resolved. Approval uses that snapshot.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from typing import Any, Mapping
import http.client
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger("secureai.verify.identity")

# Unquoted dot-atom local part and DNS labels only. No leading/trailing/doubled dots.
_DOT_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_EMAIL = re.compile(
    rf"^{_DOT_ATOM}(?:\.{_DOT_ATOM})*@"
    rf"[A-Za-z0-9](?:[A-Za-z0-9-]{{0,61}}[A-Za-z0-9])?"
    rf"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{{0,61}}[A-Za-z0-9])?)+$"
)
_PHONE = re.compile(r"^\+?[0-9][0-9\-().\s]{5,31}$")
_GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})


def _smtp_envelope_recipients(mailbox: str) -> list[str]:
    message = EmailMessage()
    message["To"] = mailbox
    return [addr for _name, addr in getaddresses([str(message["To"])]) if addr]


def parse_single_mailbox(value: str) -> str | None:
    """Return one canonical mailbox, or None when SMTP would rewrite it.

    Accept only an unquoted dot-atom address. Require ``parseaddr`` and the
    SMTP envelope from ``getaddresses`` to equal that same mailbox, so a
    trailing backslash, comma, quote, or display name cannot deliver to a
    different inbox than the stored value used for self-approval.
    """

    cleaned = value.strip()
    if not cleaned or len(cleaned) > 255:
        return None
    if _EMAIL.fullmatch(cleaned) is None:
        return None
    name, addr = parseaddr(cleaned)
    if name or addr != cleaned:
        return None
    if _smtp_envelope_recipients(cleaned) != [cleaned]:
        return None
    return cleaned


@dataclass(frozen=True)
class MemberIdentities:
    emails: frozenset[str]
    phones: frozenset[str]
    credential_ids: frozenset[str] = frozenset()

    def is_empty(self) -> bool:
        return not (self.emails or self.phones or self.credential_ids)

    def to_json(self) -> str:
        return json.dumps(
            {
                "emails": sorted(self.emails),
                "phones": sorted(self.phones),
                "credential_ids": sorted(self.credential_ids),
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, raw: str | None) -> MemberIdentities:
        if not raw:
            return cls(frozenset(), frozenset(), frozenset())
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return cls(frozenset(), frozenset(), frozenset())
        if not isinstance(data, dict):
            return cls(frozenset(), frozenset(), frozenset())
        emails = {
            normalize_email(str(item))
            for item in (data.get("emails") or [])
            if str(item).strip()
        }
        phones = {
            normalize_phone_e164(str(item))
            for item in (data.get("phones") or [])
            if str(item).strip()
        }
        creds = {
            str(item).strip()
            for item in (data.get("credential_ids") or [])
            if str(item).strip()
        }
        emails.discard("")
        phones.discard("")
        return cls(frozenset(emails), frozenset(phones), frozenset(creds))


class IdentityResolutionError(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _idna_domain(domain: str) -> str:
    cleaned = domain.strip().lower().rstrip(".")
    if not cleaned:
        return ""
    try:
        return cleaned.encode("idna").decode("ascii")
    except UnicodeError:
        return cleaned


def normalize_email(address: str) -> str:
    """Lowercase; strip +tag; Gmail dots; trailing-dot domain; IDNA domain."""

    cleaned = address.strip().lower()
    if "<" in cleaned and ">" in cleaned:
        cleaned = cleaned[cleaned.rfind("<") + 1 : cleaned.rfind(">")].strip()
    # Trailing rewrite characters must not hide a requester match.
    cleaned = cleaned.strip(" \t,;\"'\\")
    if "@" not in cleaned:
        return cleaned
    local, domain = cleaned.rsplit("@", 1)
    local = local.strip("\"'")
    domain = _idna_domain(domain)
    if "+" in local:
        local = local.split("+", 1)[0]
    if domain in _GMAIL_DOMAINS:
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def normalize_phone_e164(value: str) -> str:
    """Normalize to a compact E.164-ish form (leading +, digits only)."""

    digits = re.sub(r"[^\d+]", "", value.strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits and not digits.startswith("+") and digits.isdigit():
        digits = "+" + digits
    return digits


def parse_member_identities(raw: str) -> dict[str, MemberIdentities]:
    """Parse ``VERIFY_MEMBER_IDENTITIES`` (AUTH_MODE=dev / tests only)."""

    cleaned = (raw or "").strip()
    if not cleaned:
        return {}
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise RuntimeError("VERIFY_MEMBER_IDENTITIES must be a JSON object")
    out: dict[str, MemberIdentities] = {}
    for user_id, value in data.items():
        uid = str(user_id).strip()
        if uid:
            out[uid] = _parse_one(value)
    return out


def _parse_one(value: object) -> MemberIdentities:
    emails: set[str] = set()
    phones: set[str] = set()
    creds: set[str] = set()
    if isinstance(value, dict):
        for item in value.get("emails") or []:
            emails.add(normalize_email(str(item)))
        for item in value.get("phones") or []:
            phones.add(normalize_phone_e164(str(item)))
        for item in value.get("credential_ids") or []:
            cid = str(item).strip()
            if cid:
                creds.add(cid)
    elif isinstance(value, list):
        for item in value:
            text = str(item).strip()
            if not text:
                continue
            if "@" in text:
                emails.add(normalize_email(text))
            elif text.startswith("+") or _PHONE.match(text):
                phones.add(normalize_phone_e164(text))
            else:
                creds.add(text)
    else:
        raise RuntimeError("VERIFY_MEMBER_IDENTITIES entries must be a list or object")
    emails.discard("")
    phones.discard("")
    return MemberIdentities(frozenset(emails), frozenset(phones), frozenset(creds))


def fetch_clerk_user_identities(
    *,
    secret_key: str,
    user_id: str,
    timeout_seconds: float = 5.0,
) -> MemberIdentities | None:
    """Return verified Clerk emails/phones, or ``None`` when the lookup fails.

    ``None`` means fail-closed (Clerk down / not found / bad response).
    An empty ``MemberIdentities`` means the user exists but has no verified
    contact points — also fail-closed at create.
    """

    cleaned_secret = (secret_key or "").strip()
    if not cleaned_secret or not user_id:
        return None
    url = f"https://api.clerk.com/v1/users/{user_id}"
    req = Request(
        url,
        headers={
            "Authorization": f"Bearer {cleaned_secret}",
            "Content-Type": "application/json",
            # api.clerk.com sits behind Cloudflare, which rejects the default
            # "Python-urllib/x.y" User-Agent with 403 (error 1010). Send an
            # explicit product User-Agent so requester identity lookup works.
            "User-Agent": "secureai-verify/1.0",
        },
        method="GET",
    )
    try:
        with urlopen(req, timeout=timeout_seconds) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        http.client.HTTPException,
        json.JSONDecodeError,
        ValueError,
    ) as exc:
        logger.warning(
            "clerk user identity fetch failed user_id=%s err=%s",
            user_id,
            type(exc).__name__,
        )
        return None
    if not isinstance(payload, dict):
        return None
    emails: set[str] = set()
    phones: set[str] = set()
    for item in payload.get("email_addresses") or []:
        if not isinstance(item, dict):
            continue
        addr = item.get("email_address")
        verified = item.get("verification") or {}
        status = verified.get("status") if isinstance(verified, dict) else None
        if isinstance(addr, str) and status == "verified":
            emails.add(normalize_email(addr))
    for item in payload.get("phone_numbers") or []:
        if not isinstance(item, dict):
            continue
        num = item.get("phone_number")
        verified = item.get("verification") or {}
        status = verified.get("status") if isinstance(verified, dict) else None
        if isinstance(num, str) and status == "verified":
            phones.add(normalize_phone_e164(num))
    emails.discard("")
    phones.discard("")
    return MemberIdentities(frozenset(emails), frozenset(phones), frozenset())


def resolve_requester_identities_for_create(
    *,
    subject: str,
    auth_mode: str,
    clerk_secret_key: str,
    configured: Mapping[str, MemberIdentities],
    dev_emails: tuple[str, ...] = (),
    dev_phones: tuple[str, ...] = (),
) -> MemberIdentities:
    """Resolve identities at create time. Raises ``IdentityResolutionError`` on failure.

    - ``AUTH_MODE=dev``: use VERIFY_MEMBER_IDENTITIES / explicit dev identity.
      The env map is a test/workstation override only.
    - Clerk mode: Backend API only. Env map is ignored so it cannot widen prod.
    """

    if auth_mode == "dev":
        override = configured.get(subject)
        emails = set(override.emails) if override else set()
        phones = set(override.phones) if override else set()
        creds = set(override.credential_ids) if override else set()
        for email in dev_emails:
            if email.strip():
                emails.add(normalize_email(email))
        for phone in dev_phones:
            if phone.strip():
                phones.add(normalize_phone_e164(phone))
        # Sensible local default so workstation create works without env.
        if not emails and not phones and not creds:
            fallback = normalize_email(f"{subject}@localhost")
            logger.warning(
                "VERIFY_MEMBER_IDENTITIES unset/missing for subject=%s; "
                "using fail-soft localhost identity %s (AUTH_MODE=dev only)",
                subject,
                fallback,
            )
            emails.add(fallback)
        result = MemberIdentities(frozenset(emails), frozenset(phones), frozenset(creds))
        if result.is_empty():
            raise IdentityResolutionError(
                "Could not resolve requester identity in AUTH_MODE=dev"
            )
        return result

    # Production / Clerk: never consult VERIFY_MEMBER_IDENTITIES.
    fetched = fetch_clerk_user_identities(
        secret_key=clerk_secret_key, user_id=subject
    )
    if fetched is None:
        raise IdentityResolutionError(
            "Could not resolve requester identity from Clerk "
            "(set CLERK_SECRET_KEY and ensure the user has a verified email or phone)"
        )
    if fetched.is_empty():
        raise IdentityResolutionError(
            "Requester has no verified email or phone in Clerk; "
            "cannot create a Verify request without a fail-closed identity check"
        )
    return fetched


def contact_matches_requester(
    *,
    contact: Any,
    identities: MemberIdentities,
    org_contacts: list[Any] | None = None,
) -> bool:
    """True when the contact's email, phone, or credential belongs to the requester."""

    email = getattr(contact, "email", None)
    if isinstance(email, str) and normalize_email(email) in identities.emails:
        return True
    phone = getattr(contact, "phone", None)
    if isinstance(phone, str) and normalize_phone_e164(phone) in identities.phones:
        return True
    credential_id = getattr(contact, "credential_id", None)
    if isinstance(credential_id, str) and credential_id in identities.credential_ids:
        return True
    if credential_id and org_contacts:
        for other in org_contacts:
            if getattr(other, "id", None) == getattr(contact, "id", None):
                continue
            if getattr(other, "credential_id", None) != credential_id:
                continue
            other_email = getattr(other, "email", None)
            other_phone = getattr(other, "phone", None)
            if isinstance(other_email, str) and normalize_email(other_email) in identities.emails:
                return True
            if (
                isinstance(other_phone, str)
                and normalize_phone_e164(other_phone) in identities.phones
            ):
                return True
    return False


_bundled_psl = None


def _public_suffix_list():
    """Lazy bundled PSL (``publicsuffixlist`` wheel data; no network fetch)."""

    global _bundled_psl
    if _bundled_psl is None:
        from publicsuffixlist import PublicSuffixList

        # only_icann=False: private-section suffixes (herokuapp.com, pages.dev,
        # github.io, …) count as public suffixes for alignment.
        _bundled_psl = PublicSuffixList(only_icann=False)
    return _bundled_psl


def organizational_domain(hostname: str) -> str:
    """Registrable / organizational domain via the bundled Public Suffix List.

    Uses ``publicsuffixlist``'s shipped snapshot (no runtime download). Private
    PSL rules are honored, so two customers on a shared platform suffix are
    distinct organizations. Returns empty string for a bare public suffix
    (``com``, ``co.uk``, ``pages.dev``) so it never counts as aligned.
    """

    host = _idna_domain(hostname)
    if not host:
        return ""
    try:
        psl = _public_suffix_list()
        public = (psl.publicsuffix(host) or "").lower()
        private = psl.privatesuffix(host)
    except Exception:
        # Fail closed: never guess org domains without the PSL (e.g. co.uk).
        return ""
    if not public or host == public:
        return ""
    if not private:
        return ""
    return str(private).lower()


def dkim_aligned_with_from(
    *,
    from_address: str,
    dkim_result: str,
    dkim_domain: str | None,
    dmarc_result: str | None = None,
) -> bool:
    """DMARC pass, or DKIM pass with the same organizational domain as From.

    Relaxed alignment: a subdomain signer matches the From org domain. A bare
    public suffix never counts as aligned.
    """

    dmarc = (dmarc_result or "").strip().lower()
    if dmarc in {"pass", "passed"}:
        return True
    dkim = (dkim_result or "").strip().lower()
    if dkim not in {"pass", "passed"}:
        return False
    domain = _idna_domain(dkim_domain or "")
    if not domain:
        return False
    cleaned_from = normalize_email(from_address)
    if "@" not in cleaned_from:
        return False
    from_dom = _idna_domain(cleaned_from.rsplit("@", 1)[-1])
    if not from_dom:
        return False
    from_org = organizational_domain(from_dom)
    dkim_org = organizational_domain(domain)
    if not from_org or not dkim_org:
        return False
    return from_org == dkim_org
