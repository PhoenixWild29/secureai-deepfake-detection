"""Member identity matching and DKIM alignment."""

from secureai_shared.verify_identity import (
    contact_matches_requester,
    dkim_aligned_with_from,
    parse_member_identities,
    resolve_requester_identities,
)


class _Contact:
    def __init__(
        self,
        *,
        email: str | None = None,
        phone: str | None = None,
        credential_id: str | None = None,
        id: str = "vct_1",
    ) -> None:
        self.email = email
        self.phone = phone
        self.credential_id = credential_id
        self.id = id


def test_parse_and_match_email_phone_credential() -> None:
    configured = parse_member_identities(
        '{"user_dev":["user_dev@acme.example","+1 (555) 000-1111","cred_mine"]}'
    )
    identities = resolve_requester_identities(
        subject="user_dev", configured=configured
    )
    assert contact_matches_requester(
        contact=_Contact(email="user_dev@acme.example"), identities=identities
    )
    assert contact_matches_requester(
        contact=_Contact(phone="+15550001111"), identities=identities
    )
    assert contact_matches_requester(
        contact=_Contact(credential_id="cred_mine"), identities=identities
    )
    assert not contact_matches_requester(
        contact=_Contact(email="cfo@vendor.example"), identities=identities
    )


def test_dkim_requires_alignment_or_dmarc() -> None:
    assert dkim_aligned_with_from(
        from_address="ap@acme.example",
        dkim_result="pass",
        dkim_domain="acme.example",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@acme.example",
        dkim_result="pass",
        dkim_domain="evil.example",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@acme.example",
        dkim_result="pass",
        dkim_domain=None,
    )
    assert dkim_aligned_with_from(
        from_address="ap@acme.example",
        dkim_result="fail",
        dkim_domain="evil.example",
        dmarc_result="pass",
    )
