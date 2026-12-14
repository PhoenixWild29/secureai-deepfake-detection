"""Versioned Verify action objects and canonical payload hashing.

A verification request binds a passkey approval to one action object, not to
ad-hoc payment fields. UI v1 exposes ``payment`` and ``bank_change`` only.
``origin`` records whether a human or an agent initiated the request so a
later release can gate agent-driven actions through the same receipt path.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Iterator, Mapping

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from secureai_shared.attestation import canonical_json

_known_latin_names: ContextVar[frozenset[str] | None] = ContextVar(
    "verify_known_latin_names", default=None
)


@contextmanager
def known_latin_names(names: frozenset[str] | None) -> Iterator[None]:
    """Temporarily widen the brand-skeleton denylist (org payees/vendors)."""

    token = _known_latin_names.set(names)
    try:
        yield
    finally:
        _known_latin_names.reset(token)


def latin_name_tokens(value: str) -> frozenset[str]:
    """Lowercase Latin alphabetic tokens suitable for the brand-skeleton denylist."""

    out: set[str] = set()
    for token in re.findall(r"[A-Za-z]+", value or ""):
        cleaned = token.lower()
        if len(cleaned) >= 3:
            out.add(cleaned)
    return frozenset(out)

ACTION_SCHEMA_VERSION = 1
ACCOUNT_LAST4 = re.compile(r"^\d{4}$")
CURRENCY = re.compile(r"^[A-Z]{3}$")
_HASH_HEX = re.compile(r"^[a-f0-9]{64}$")


def _script_bucket(char: str) -> str | None:
    """Coarse script bucket for mixed-script / lookalike detection.

    Latin stays Latin. Cyrillic, Greek, and a few other alphabetic ranges that
    commonly supply lookalike letters are tracked separately. Digits,
    punctuation, and Common/Inherited marks are ignored.
    """

    code = ord(char)
    if (0x0041 <= code <= 0x005A) or (0x0061 <= code <= 0x007A) or (0x00C0 <= code <= 0x024F):
        return "latin"
    if 0x0370 <= code <= 0x03FF or 0x1F00 <= code <= 0x1FFF:
        return "greek"
    if 0x0400 <= code <= 0x04FF or 0x0500 <= code <= 0x052F:
        return "cyrillic"
    if 0x0530 <= code <= 0x058F:
        return "armenian"
    category = unicodedata.category(char)
    if category.startswith("L"):
        return f"other:{category}"
    return None


# Scripts that commonly supply Latin lookalike letters inside a single token.
# Whole Greek or Cyrillic *words* next to Latin (e.g. "Ελληνικά Ltd") are
# allowed; mixing lookalikes inside one token (e.g. "pаypal") is not.
_LOOKALIKE_SCRIPTS = frozenset({"cyrillic", "greek", "armenian"})

# Code points that visually mimic Latin letters (for Latin skeleton mapping).
_CYRILLIC_TO_LATIN = {
    "а": "a",
    "А": "a",
    "В": "b",
    "е": "e",
    "Е": "e",
    "К": "k",
    "к": "k",
    "М": "m",
    "Н": "h",
    "О": "o",
    "о": "o",
    "Р": "p",
    "р": "p",
    "С": "c",
    "с": "c",
    "Т": "t",
    "у": "y",
    "Х": "x",
    "х": "x",
    "і": "i",
    "І": "i",
    "ј": "j",
    "Ј": "j",
    "ӏ": "l",  # palochka → Latin l (аррӏе → apple)
}
_GREEK_TO_LATIN = {
    "Α": "a",
    "Β": "b",
    "Ε": "e",
    "Ζ": "z",
    "Η": "h",
    "Ι": "i",
    "Κ": "k",
    "Μ": "m",
    "Ν": "n",
    "Ο": "o",
    "Ρ": "p",
    "Τ": "t",
    "Υ": "y",
    "Χ": "x",
    "α": "a",
    "ε": "e",
    "ι": "i",
    "κ": "k",
    "ν": "n",
    "ο": "o",
    "ρ": "p",
    "τ": "t",
    "υ": "y",
    "χ": "x",
}
_CYRILLIC_LATIN_LOOKALIKES = frozenset(_CYRILLIC_TO_LATIN)
_GREEK_LATIN_LOOKALIKES = frozenset(_GREEK_TO_LATIN)

# Whole-script lookalike tokens are rejected only when their Latin skeleton
# matches a known brand (or an org vendor name passed by the caller).
_KNOWN_BRAND_SKELETONS = frozenset(
    {
        "apple",
        "paypal",
        "google",
        "microsoft",
        "amazon",
        "facebook",
        "instagram",
        "whatsapp",
        "stripe",
        "clerk",
        "secureai",
        "github",
        "openai",
        "netflix",
        "spotify",
        "samsung",
        "twitter",
        "linkedin",
    }
)


def _token_script_buckets(token: str) -> set[str]:
    buckets: set[str] = set()
    for char in token:
        bucket = _script_bucket(char)
        if bucket is None or bucket.startswith("other:"):
            continue
        buckets.add(bucket)
    return buckets


def latin_skeleton(token: str) -> str:
    """Map Cyrillic/Greek lookalike letters to a lowercase Latin skeleton."""

    out: list[str] = []
    for char in token:
        if char in _CYRILLIC_TO_LATIN:
            out.append(_CYRILLIC_TO_LATIN[char])
        elif char in _GREEK_TO_LATIN:
            out.append(_GREEK_TO_LATIN[char])
        elif char.isalpha() and ord(char) < 128:
            out.append(char.lower())
        # Non-lookalike letters from other scripts break a pure Latin skeleton.
        elif _script_bucket(char) is not None:
            return ""
    return "".join(out)


def _is_brand_homograph_token(
    token: str, buckets: set[str], *, known_names: frozenset[str]
) -> bool:
    """True when a whole-script lookalike skeleton matches a known brand/vendor."""

    letters = [char for char in token if _script_bucket(char) is not None]
    if not letters:
        return False
    if buckets == {"cyrillic"}:
        if not all(char in _CYRILLIC_LATIN_LOOKALIKES for char in letters):
            return False
    elif buckets == {"greek"}:
        if not all(char in _GREEK_LATIN_LOOKALIKES for char in letters):
            return False
    else:
        return False
    skeleton = latin_skeleton(token)
    if not skeleton:
        return False
    return skeleton in known_names


def has_mixed_script_confusables(
    value: str, *, known_names: frozenset[str] | None = None
) -> bool:
    """True for mixed-script tokens or brand-skeleton whole-script lookalikes.

    ``Acme 株式会社``, ``Ελληνικά Ltd``, ``ООО Ромашка``, ``КОМАР``, and
    ``ΤΑΧΙ`` are allowed. ``pаypal`` (mixed) and ``аррӏе`` (Apple skeleton)
    are not.
    """

    contextual = _known_latin_names.get() or frozenset()
    denylist = _KNOWN_BRAND_SKELETONS | contextual | (known_names or frozenset())
    for token in re.findall(r"\S+", value):
        buckets = _token_script_buckets(token)
        if not buckets:
            continue
        if "latin" in buckets and (buckets & _LOOKALIKE_SCRIPTS):
            return True
        if len(buckets & _LOOKALIKE_SCRIPTS) > 1:
            return True
        if _is_brand_homograph_token(token, buckets, known_names=denylist):
            return True
    return False


def sanitize_display_text(
    value: str,
    *,
    field: str = "text",
    check_confusables: bool = False,
    known_names: frozenset[str] | None = None,
) -> str:
    """NFC-normalize and reject control / format characters.

    Mixed-script confusable checks are opt-in for user-supplied names (payee,
    vendor). Do not enable them on server-built ``display_summary`` strings,
    which intentionally mix English templates with those names.
    """

    normalized = unicodedata.normalize("NFC", value.strip())
    if not normalized:
        raise ValueError(f"{field} must not be empty")
    for char in normalized:
        category = unicodedata.category(char)
        if category == "Cf" or ord(char) < 32 or ord(char) == 127:
            raise ValueError(f"{field} contains disallowed characters")
    if check_confusables and has_mixed_script_confusables(
        normalized, known_names=known_names
    ):
        raise ValueError(f"{field} mixes scripts in a way that can spoof lookalike letters")
    return normalized


class ActionType(str, Enum):
    payment = "payment"
    bank_change = "bank_change"


class ActionOrigin(str, Enum):
    human = "human"
    agent = "agent"


class VerifyActionError(ValueError):
    """The action object cannot be stored or signed."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class PaymentParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: str = Field(min_length=1, max_length=32)
    currency: str = Field(min_length=3, max_length=3)
    payee: str = Field(min_length=1, max_length=200)
    account_last4: str = Field(min_length=4, max_length=4)
    account_hash: str = Field(min_length=64, max_length=64)

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if CURRENCY.fullmatch(cleaned) is None:
            raise ValueError("currency must be a 3-letter ISO code")
        return cleaned

    @field_validator("payee")
    @classmethod
    def _payee(cls, value: str) -> str:
        return sanitize_display_text(value, field="payee", check_confusables=True)

    @field_validator("account_last4")
    @classmethod
    def _last4(cls, value: str) -> str:
        if ACCOUNT_LAST4.fullmatch(value) is None:
            raise ValueError("account_last4 must be four digits")
        return value

    @field_validator("account_hash")
    @classmethod
    def _hash(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if _HASH_HEX.fullmatch(cleaned) is None:
            raise ValueError("account_hash must be a 64-character lowercase hex digest")
        return cleaned

    @field_validator("amount")
    @classmethod
    def _amount(cls, value: str) -> str:
        cleaned = value.strip()
        try:
            number = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError("amount must be a decimal string") from exc
        if number <= 0 or number >= Decimal("1000000000"):
            raise ValueError("amount must be greater than 0 and less than 1e9")
        normalized = format(number.normalize(), "f")
        if "." in normalized:
            normalized = normalized.rstrip("0").rstrip(".")
        if normalized == "-0":
            normalized = "0"
        if Decimal(normalized) <= 0:
            raise ValueError("amount must be greater than 0 and less than 1e9")
        return normalized


class BankChangeParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor: str = Field(min_length=1, max_length=200)
    account_last4: str = Field(min_length=4, max_length=4)
    account_hash: str = Field(min_length=64, max_length=64)
    previous_account_last4: str | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("vendor")
    @classmethod
    def _vendor(cls, value: str) -> str:
        return sanitize_display_text(value, field="vendor", check_confusables=True)

    @field_validator("account_last4")
    @classmethod
    def _last4(cls, value: str) -> str:
        if ACCOUNT_LAST4.fullmatch(value) is None:
            raise ValueError("account_last4 must be four digits")
        return value

    @field_validator("previous_account_last4")
    @classmethod
    def _previous(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if ACCOUNT_LAST4.fullmatch(value) is None:
            raise ValueError("previous_account_last4 must be four digits")
        return value

    @field_validator("account_hash")
    @classmethod
    def _hash(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if _HASH_HEX.fullmatch(cleaned) is None:
            raise ValueError("account_hash must be a 64-character lowercase hex digest")
        return cleaned


class VerifyAction(BaseModel):
    """Generic, versioned action bound into the passkey challenge and evidence."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=ACTION_SCHEMA_VERSION)
    action_type: ActionType
    origin: ActionOrigin
    initiator_id: str = Field(min_length=1, max_length=255)
    request_id: str = Field(min_length=1, max_length=32)
    parameters: dict[str, Any]
    display_summary: str = Field(min_length=1, max_length=400)

    @field_validator("version")
    @classmethod
    def _version(cls, value: int) -> int:
        if value != ACTION_SCHEMA_VERSION:
            raise ValueError(f"unsupported action version {value}")
        return value

    @field_validator("initiator_id", "request_id", "display_summary")
    @classmethod
    def _text(cls, value: str) -> str:
        return sanitize_display_text(value, field="text")

    @model_validator(mode="after")
    def _parameters(self) -> VerifyAction:
        try:
            if self.action_type is ActionType.payment:
                PaymentParameters.model_validate(self.parameters)
            else:
                BankChangeParameters.model_validate(self.parameters)
        except Exception as exc:
            raise ValueError(str(exc)) from exc
        return self


def account_hash(account_number: str, *, pepper: str) -> str:
    """HMAC-SHA256 of a normalized account number. Never store the raw number.

    ``pepper`` is a server secret (``VERIFY_ACCOUNT_HMAC_SECRET`` or a derived
    value). An unsalted digest next to ``account_last4`` would be brute-forceable.
    """

    if not pepper:
        raise VerifyActionError("account HMAC secret is not configured")
    cleaned = "".join(char for char in account_number.strip() if not char.isspace())
    if len(cleaned) < 4:
        raise VerifyActionError("account number must have at least four characters")
    return hmac.new(pepper.encode("utf-8"), cleaned.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_account(account_number: str) -> str:
    cleaned = "".join(char for char in account_number.strip() if not char.isspace())
    if len(cleaned) < 4:
        raise VerifyActionError("account number must have at least four characters")
    return cleaned[-4:]


def build_payment_action(
    *,
    request_id: str,
    initiator_id: str,
    origin: ActionOrigin,
    amount: str,
    currency: str,
    payee: str,
    account_number: str,
    account_pepper: str,
    known_names: frozenset[str] | None = None,
) -> VerifyAction:
    """Build a payment action. ``display_summary`` is always derived from parameters."""

    last4 = mask_account(account_number)
    digest = account_hash(account_number, pepper=account_pepper)
    with known_latin_names(known_names):
        params = PaymentParameters(
            amount=amount,
            currency=currency,
            payee=payee,
            account_last4=last4,
            account_hash=digest,
        )
        summary = (
            f"Pay {params.payee} {params.amount} {params.currency} "
            f"to account ending {params.account_last4}"
        )
        return parse_action(
            {
                "version": ACTION_SCHEMA_VERSION,
                "action_type": ActionType.payment.value,
                "origin": origin.value,
                "initiator_id": initiator_id,
                "request_id": request_id,
                "parameters": params.model_dump(),
                "display_summary": summary,
            }
        )


def build_bank_change_action(
    *,
    request_id: str,
    initiator_id: str,
    origin: ActionOrigin,
    vendor: str,
    account_number: str,
    account_pepper: str,
    previous_account_last4: str | None = None,
    known_names: frozenset[str] | None = None,
) -> VerifyAction:
    """Build a bank-change action. ``display_summary`` is always derived from parameters."""

    last4 = mask_account(account_number)
    digest = account_hash(account_number, pepper=account_pepper)
    with known_latin_names(known_names):
        params = BankChangeParameters(
            vendor=vendor,
            account_last4=last4,
            account_hash=digest,
            previous_account_last4=previous_account_last4,
        )
        summary = f"Update {params.vendor} bank account to ending {params.account_last4}"
        return parse_action(
            {
                "version": ACTION_SCHEMA_VERSION,
                "action_type": ActionType.bank_change.value,
                "origin": origin.value,
                "initiator_id": initiator_id,
                "request_id": request_id,
                "parameters": params.model_dump(exclude_none=True),
                "display_summary": summary,
            }
        )


def parse_action(raw: Mapping[str, Any] | VerifyAction) -> VerifyAction:
    if isinstance(raw, VerifyAction):
        action = raw
    else:
        try:
            action = VerifyAction.model_validate(dict(raw))
        except Exception as exc:
            raise VerifyActionError(str(exc)) from exc
    # Re-dump parameters through the typed model so key order and types are stable.
    if action.action_type is ActionType.payment:
        parameters = PaymentParameters.model_validate(action.parameters).model_dump()
    else:
        parameters = BankChangeParameters.model_validate(action.parameters).model_dump(
            exclude_none=True
        )
    return VerifyAction(
        version=action.version,
        action_type=action.action_type,
        origin=action.origin,
        initiator_id=action.initiator_id,
        request_id=action.request_id,
        parameters=parameters,
        display_summary=action.display_summary,
    )


def action_dict(action: VerifyAction) -> dict[str, Any]:
    return {
        "version": action.version,
        "action_type": action.action_type.value,
        "origin": action.origin.value,
        "initiator_id": action.initiator_id,
        "request_id": action.request_id,
        "parameters": action.parameters,
        "display_summary": action.display_summary,
    }


def canonical_action_payload(action: VerifyAction | Mapping[str, Any]) -> str:
    """Canonical JSON bytes that the passkey challenge and evidence both cover."""

    parsed = parse_action(action)
    return canonical_json(action_dict(parsed))


def payload_sha256(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
