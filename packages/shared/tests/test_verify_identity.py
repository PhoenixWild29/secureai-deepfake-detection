"""Member identity matching, email normalize, and DKIM PSL alignment."""

from unittest.mock import patch

import pytest

from secureai_shared.verify_identity import (
    IdentityResolutionError,
    MemberIdentities,
    contact_matches_requester,
    dkim_aligned_with_from,
    normalize_email,
    organizational_domain,
    parse_member_identities,
    parse_single_mailbox,
    resolve_requester_identities_for_create,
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


def test_normalize_email_variants() -> None:
    assert normalize_email("Sam+vendor@Acme.Example.") == "sam@acme.example"
    assert normalize_email("s.am@gmail.com") == "sam@gmail.com"
    assert normalize_email("s.am+tag@googlemail.com") == "sam@gmail.com"
    assert normalize_email("USER@Example.COM.") == "user@example.com"
    assert normalize_email("Name <a.b+x@Gmail.com>") == "ab@gmail.com"
    assert normalize_email("user@example.com,") == "user@example.com"
    assert normalize_email("user@example.com;") == "user@example.com"
    assert normalize_email('"user"@example.com') == "user@example.com"
    assert normalize_email("user@example.com\\") == "user@example.com"


def test_parse_single_mailbox_rejects_list_punctuation() -> None:
    assert parse_single_mailbox("cfo@vendor.example") == "cfo@vendor.example"
    assert parse_single_mailbox("  CFO@Vendor.Example  ") == "CFO@Vendor.Example"
    assert parse_single_mailbox("user@example.com,") is None
    assert parse_single_mailbox("user@example.com;") is None
    assert parse_single_mailbox("user@example.com.") is None
    assert parse_single_mailbox("Name <user@example.com>") is None
    assert parse_single_mailbox('"user"@example.com') is None
    assert parse_single_mailbox("user@example.com\\") is None
    assert parse_single_mailbox("user@example.com\\\\") is None
    assert parse_single_mailbox(".user@example.com") is None
    assert parse_single_mailbox("user.@example.com") is None
    assert parse_single_mailbox("user..name@example.com") is None
    assert parse_single_mailbox("user@example.com,other@evil.example") is None


def test_parse_and_match_email_phone_credential() -> None:
    configured = parse_member_identities(
        '{"user_dev":["user_dev@acme.example","+1 (555) 000-1111","cred_mine"]}'
    )
    identities = resolve_requester_identities_for_create(
        subject="user_dev",
        auth_mode="dev",
        clerk_secret_key="",
        configured=configured,
    )
    assert contact_matches_requester(
        contact=_Contact(email="user_dev@acme.example"), identities=identities
    )
    assert contact_matches_requester(
        contact=_Contact(email="User_Dev+alias@Acme.Example."), identities=identities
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
    assert contact_matches_requester(
        contact=_Contact(email="user_dev@acme.example,"), identities=identities
    )
    assert contact_matches_requester(
        contact=_Contact(email="user_dev@acme.example;"), identities=identities
    )
    assert contact_matches_requester(
        contact=_Contact(email="user_dev@acme.example\\"), identities=identities
    )


def test_dev_unset_map_uses_localhost_identity() -> None:
    identities = resolve_requester_identities_for_create(
        subject="user_dev",
        auth_mode="dev",
        clerk_secret_key="",
        configured={},
    )
    assert normalize_email("user_dev@localhost") in identities.emails
    assert not contact_matches_requester(
        contact=_Contact(email="other@acme.example"), identities=identities
    )


def test_dev_missing_entry_does_not_use_other_users_map() -> None:
    configured = parse_member_identities(
        '{"user_other":["other@acme.example","+15551112222"]}'
    )
    identities = resolve_requester_identities_for_create(
        subject="user_dev",
        auth_mode="dev",
        clerk_secret_key="",
        configured=configured,
    )
    assert "other@acme.example" not in identities.emails
    assert normalize_email("user_dev@localhost") in identities.emails


def test_clerk_mode_ignores_member_map_and_fail_closed_without_secret() -> None:
    configured = parse_member_identities(
        '{"user_clerk":["widen@evil.example","+15559999999"]}'
    )
    with pytest.raises(IdentityResolutionError, match="Clerk"):
        resolve_requester_identities_for_create(
            subject="user_clerk",
            auth_mode="clerk",
            clerk_secret_key="",
            configured=configured,
        )


def test_clerk_failure_fail_closed() -> None:
    with patch(
        "secureai_shared.verify_identity.fetch_clerk_user_identities",
        return_value=None,
    ):
        with pytest.raises(IdentityResolutionError, match="Clerk"):
            resolve_requester_identities_for_create(
                subject="user_clerk",
                auth_mode="clerk",
                clerk_secret_key="sk_test",
                configured={},
            )


def test_clerk_empty_verified_fail_closed() -> None:
    with patch(
        "secureai_shared.verify_identity.fetch_clerk_user_identities",
        return_value=MemberIdentities(frozenset(), frozenset()),
    ):
        with pytest.raises(IdentityResolutionError, match="no verified"):
            resolve_requester_identities_for_create(
                subject="user_clerk",
                auth_mode="clerk",
                clerk_secret_key="sk_test",
                configured={},
            )


def test_clerk_success_uses_verified_only() -> None:
    fetched = MemberIdentities(
        frozenset({normalize_email("Sam+x@Gmail.com")}),
        frozenset({"+15550001111"}),
    )
    with patch(
        "secureai_shared.verify_identity.fetch_clerk_user_identities",
        return_value=fetched,
    ):
        identities = resolve_requester_identities_for_create(
            subject="user_clerk",
            auth_mode="clerk",
            clerk_secret_key="sk_test",
            configured=parse_member_identities(
                '{"user_clerk":["widen@evil.example"]}'
            ),
        )
    assert identities.emails == frozenset({"sam@gmail.com"})
    assert "widen@evil.example" not in identities.emails


def test_dkim_relaxed_alignment_via_psl() -> None:
    assert organizational_domain("mail.example.com") == "example.com"
    assert organizational_domain("example.com") == "example.com"
    assert organizational_domain("mail.acme.example") == "acme.example"
    assert organizational_domain("acme.example") == "acme.example"
    assert organizational_domain("foo.co.uk") == "foo.co.uk"
    assert organizational_domain("mail.foo.co.uk") == "foo.co.uk"
    assert organizational_domain("co.uk") == ""
    assert organizational_domain("com") == ""
    assert organizational_domain("pages.dev") == ""

    # example.com vs mail.example.com still align (same org domain).
    assert dkim_aligned_with_from(
        from_address="ap@example.com",
        dkim_result="pass",
        dkim_domain="example.com",
    )
    assert dkim_aligned_with_from(
        from_address="ap@example.com",
        dkim_result="pass",
        dkim_domain="mail.example.com",
    )
    assert dkim_aligned_with_from(
        from_address="ap@mail.example.com",
        dkim_result="pass",
        dkim_domain="example.com",
    )
    # co.uk-style multi-label public suffix.
    assert dkim_aligned_with_from(
        from_address="ap@foo.co.uk",
        dkim_result="pass",
        dkim_domain="mail.foo.co.uk",
    )
    assert dkim_aligned_with_from(
        from_address="ap@mail.foo.co.uk",
        dkim_result="pass",
        dkim_domain="foo.co.uk",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@foo.co.uk",
        dkim_result="pass",
        dkim_domain="bar.co.uk",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@example.com",
        dkim_result="pass",
        dkim_domain="evil.com",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@acme.example",
        dkim_result="pass",
        dkim_domain="evil.example",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@example.com",
        dkim_result="pass",
        dkim_domain=None,
    )
    # Bare public suffix never aligns.
    assert not dkim_aligned_with_from(
        from_address="ap@example.com",
        dkim_result="pass",
        dkim_domain="com",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@foo.co.uk",
        dkim_result="pass",
        dkim_domain="co.uk",
    )
    assert dkim_aligned_with_from(
        from_address="ap@example.com",
        dkim_result="fail",
        dkim_domain="evil.com",
        dmarc_result="pass",
    )


def test_shared_platform_suffixes_do_not_align() -> None:
    """Private-section platform suffixes must isolate tenants.

    ``pages.dev`` / ``vercel.app`` are in the current PSL private section but
    were absent from the 2019 ``publicsuffix2`` snapshot, which treated both
    customers as sharing one org domain under ``.dev`` / ``.app``.
    """

    assert organizational_domain("cust-a.pages.dev") == "cust-a.pages.dev"
    assert organizational_domain("cust-b.pages.dev") == "cust-b.pages.dev"
    assert organizational_domain("cust-a.pages.dev") != organizational_domain(
        "cust-b.pages.dev"
    )
    assert not dkim_aligned_with_from(
        from_address="ap@cust-a.pages.dev",
        dkim_result="pass",
        dkim_domain="cust-b.pages.dev",
    )
    assert not dkim_aligned_with_from(
        from_address="ap@tenant-a.vercel.app",
        dkim_result="pass",
        dkim_domain="tenant-b.vercel.app",
    )
    # Same tenant subdomain still aligns.
    assert dkim_aligned_with_from(
        from_address="ap@cust-a.pages.dev",
        dkim_result="pass",
        dkim_domain="mail.cust-a.pages.dev",
    )


def test_snapshot_roundtrip() -> None:
    original = MemberIdentities(
        frozenset({"sam@gmail.com"}),
        frozenset({"+15550001111"}),
        frozenset({"cred_1"}),
    )
    restored = MemberIdentities.from_json(original.to_json())
    assert restored == original


def test_clerk_oserror_fail_closed() -> None:
    with patch(
        "secureai_shared.verify_identity.urlopen",
        side_effect=ConnectionResetError("reset"),
    ):
        from secureai_shared.verify_identity import fetch_clerk_user_identities

        assert (
            fetch_clerk_user_identities(secret_key="sk_test", user_id="user_x") is None
        )


def test_clerk_lookup_sends_explicit_user_agent() -> None:
    """Cloudflare in front of api.clerk.com blocks the default urllib UA (403/1010)."""
    import io

    seen: dict[str, str] = {}

    class _Resp(io.BytesIO):
        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def _fake_urlopen(req: object, timeout: float = 0) -> _Resp:
        seen.update({k.lower(): v for k, v in req.header_items()})  # type: ignore[attr-defined]
        return _Resp(b'{"email_addresses": [], "phone_numbers": []}')

    with patch("secureai_shared.verify_identity.urlopen", side_effect=_fake_urlopen):
        from secureai_shared.verify_identity import fetch_clerk_user_identities

        fetch_clerk_user_identities(secret_key="sk_test", user_id="user_x")
    ua = seen.get("user-agent", "")
    assert ua == "secureai-verify/1.0"
    assert not ua.lower().startswith("python-urllib")


def test_organizational_domain_fail_closed_without_psl() -> None:
    import builtins

    import secureai_shared.verify_identity as identity

    real_import = builtins.__import__

    def _block_psl(name: str, *args: object, **kwargs: object):
        if name == "publicsuffixlist" or name.startswith("publicsuffixlist."):
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    # Drop the cached bundled list so the import path is exercised again.
    identity._bundled_psl = None
    with patch("builtins.__import__", side_effect=_block_psl):
        assert organizational_domain("foo.co.uk") == ""
        assert organizational_domain("example.com") == ""
    identity._bundled_psl = None
