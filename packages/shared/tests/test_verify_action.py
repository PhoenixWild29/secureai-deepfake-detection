"""Canonical Verify action objects."""

import pytest

from secureai_shared.verify_action import (
    ActionOrigin,
    account_hash,
    build_payment_action,
    canonical_action_payload,
    parse_action,
    payload_sha256,
    sanitize_display_text,
)

PEPPER = "test-pepper"


def test_payment_amount_change_changes_digest() -> None:
    first = build_payment_action(
        request_id="vrf_aaaaaaaaaaaa",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="100.00",
        currency="USD",
        payee="ACME",
        account_number="9999888877771234",
        account_pepper=PEPPER,
    )
    second = build_payment_action(
        request_id="vrf_aaaaaaaaaaaa",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="100.01",
        currency="USD",
        payee="ACME",
        account_number="9999888877771234",
        account_pepper=PEPPER,
    )
    assert payload_sha256(canonical_action_payload(first)) != payload_sha256(
        canonical_action_payload(second)
    )


def test_origin_is_part_of_canonical_payload() -> None:
    human = build_payment_action(
        request_id="vrf_bbbbbbbbbbbb",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="50",
        currency="USD",
        payee="Vendor",
        account_number="1111222233334444",
        account_pepper=PEPPER,
    )
    agent = parse_action({**human.model_dump(), "origin": "agent", "action_type": "payment"})
    assert "agent" in canonical_action_payload(agent)
    assert payload_sha256(canonical_action_payload(human)) != payload_sha256(
        canonical_action_payload(agent)
    )


def test_account_hash_is_hmac_not_raw_sha256() -> None:
    digest = account_hash("12345678901234", pepper=PEPPER)
    import hashlib

    assert digest != hashlib.sha256(b"12345678901234").hexdigest()
    assert digest == account_hash("12345678901234", pepper=PEPPER)
    assert digest != account_hash("12345678901234", pepper="other")


def test_display_summary_is_server_built_from_parameters() -> None:
    action = build_payment_action(
        request_id="vrf_cccccccccccc",
        initiator_id="user_dev",
        origin=ActionOrigin.agent,
        amount="25000",
        currency="USD",
        payee="BuildCo",
        account_number="1212121212121212",
        account_pepper=PEPPER,
    )
    assert action.display_summary == "Pay BuildCo 25000 USD to account ending 1212"
    assert "25 USD" not in action.display_summary


def test_sanitize_rejects_bidi_and_zero_width() -> None:
    with pytest.raises(ValueError, match="disallowed"):
        sanitize_display_text("Pay\u202eBuildCo", field="payee")
    with pytest.raises(ValueError, match="disallowed"):
        sanitize_display_text("ACME\u200bCorp", field="payee")
    assert sanitize_display_text("  ACME Corp  ", field="payee") == "ACME Corp"


def test_sanitize_rejects_cyrillic_lookalike_mixed_with_latin() -> None:
    # Cyrillic "а" (U+0430) looks like Latin "a".
    with pytest.raises(ValueError, match="mixes scripts|spoof"):
        sanitize_display_text("ACME Cоrp", field="payee", check_confusables=True)  # о is Cyrillic
    with pytest.raises(ValueError, match="mixes scripts|spoof"):
        sanitize_display_text("Payее", field="payee", check_confusables=True)  # е is Cyrillic
    assert sanitize_display_text("ACME Corp", field="payee", check_confusables=True) == "ACME Corp"
    # Legitimate Latin + CJK company names are not confusable lookalikes.
    assert (
        sanitize_display_text("Acme 株式会社", field="payee", check_confusables=True)
        == "Acme 株式会社"
    )
    # Greek word + Latin Ltd is allowed (separate tokens).
    assert (
        sanitize_display_text("Ελληνικά Ltd", field="payee", check_confusables=True)
        == "Ελληνικά Ltd"
    )
    # Genuine all-Cyrillic / short Greek names are allowed.
    assert (
        sanitize_display_text("ООО Ромашка", field="payee", check_confusables=True)
        == "ООО Ромашка"
    )
    assert sanitize_display_text("ΚΑΙ", field="payee", check_confusables=True) == "ΚΑΙ"
    # Genuine all-caps Cyrillic / Greek words are allowed (not brand skeletons).
    assert sanitize_display_text("КОМАР", field="payee", check_confusables=True) == "КОМАР"
    assert sanitize_display_text("ΤΑΧΙ", field="payee", check_confusables=True) == "ΤΑΧΙ"
    # Brand-skeleton lookalike (аррӏе → apple) is rejected.
    with pytest.raises(ValueError, match="mixes scripts|spoof"):
        sanitize_display_text("аррӏе", field="payee", check_confusables=True)
    # Org vendor names widen the denylist (АСМЕ → acme).
    assert sanitize_display_text("АСМЕ", field="payee", check_confusables=True) == "АСМЕ"
    with pytest.raises(ValueError, match="mixes scripts|spoof"):
        sanitize_display_text(
            "АСМЕ",
            field="payee",
            check_confusables=True,
            known_names=frozenset({"acme"}),
        )
    # Derived English summaries keep mixed scripts when check_confusables is off.
    assert "東京" in sanitize_display_text("Pay 東京商事 10 USD to account ending 4444")


def test_build_payment_rejects_confusable_payee() -> None:
    with pytest.raises(Exception, match="mixes scripts|spoof|payee"):
        build_payment_action(
            request_id="vrf_dddddddddddd",
            initiator_id="user_dev",
            origin=ActionOrigin.human,
            amount="10",
            currency="USD",
            payee="АCME",  # Cyrillic А
            account_number="1111222233334444",
            account_pepper=PEPPER,
        )


def test_single_script_non_latin_payee_builds_english_summary() -> None:
    action = build_payment_action(
        request_id="vrf_eeeeeeeeeeee",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="10",
        currency="USD",
        payee="東京商事",
        account_number="1111222233334444",
        account_pepper=PEPPER,
    )
    assert "東京商事" in action.display_summary
    assert action.display_summary.startswith("Pay ")
