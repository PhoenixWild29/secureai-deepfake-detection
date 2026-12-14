"""Canonical Verify action objects."""

from secureai_shared.verify_action import (
    ActionOrigin,
    build_payment_action,
    canonical_action_payload,
    parse_action,
    payload_sha256,
)


def test_payment_amount_change_changes_digest() -> None:
    first = build_payment_action(
        request_id="vrf_aaaaaaaaaaaa",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="100.00",
        currency="USD",
        payee="ACME",
        account_number="9999888877771234",
    )
    second = build_payment_action(
        request_id="vrf_aaaaaaaaaaaa",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="100.01",
        currency="USD",
        payee="ACME",
        account_number="9999888877771234",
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
    )
    agent = parse_action({**human.model_dump(), "origin": "agent", "action_type": "payment"})
    assert "agent" in canonical_action_payload(agent)
    assert payload_sha256(canonical_action_payload(human)) != payload_sha256(
        canonical_action_payload(agent)
    )
