"""StripeBilling helpers for test/live mode mismatches. No live Stripe HTTP."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from stripe import InvalidRequestError

from app.stripe_client import StripeBilling, StripeProviderError, _resource_missing
from conftest import make_settings


def _billing(tmp_path: Path) -> StripeBilling:
    return StripeBilling(
        make_settings(
            tmp_path,
            stripe_secret_key="sk_live_example",
            stripe_price_pro="price_pro",
            public_app_url="http://localhost:3000",
        )
    )


def test_resource_missing_detects_mode_mismatch_errors() -> None:
    missing = InvalidRequestError(
        message="No such customer: 'cus_x'",
        param="id",
        code="resource_missing",
    )
    assert _resource_missing(missing) is True
    other = InvalidRequestError(message="Rate limit", param=None, code="rate_limit")
    assert _resource_missing(other) is False


def test_customer_exists_false_when_missing_in_current_mode(tmp_path: Path) -> None:
    billing = _billing(tmp_path)
    with patch("stripe.Customer.retrieve", side_effect=InvalidRequestError(
        message="No such customer: 'cus_sandbox'",
        param="id",
        code="resource_missing",
    )):
        assert billing.customer_exists("cus_sandbox") is False


def test_customer_exists_false_when_customer_was_deleted(tmp_path: Path) -> None:
    billing = _billing(tmp_path)
    with patch(
        "stripe.Customer.retrieve",
        return_value={"id": "cus_deleted", "deleted": True},
    ):
        assert billing.customer_exists("cus_deleted") is False


def test_ensure_customer_creates_when_stored_id_missing(tmp_path: Path) -> None:
    billing = _billing(tmp_path)
    created = {"id": "cus_live"}
    with (
        patch.object(billing, "customer_exists", return_value=False),
        patch("stripe.Customer.create", return_value=created) as create,
    ):
        customer_id = billing.ensure_customer(
            existing="cus_sandbox",
            user_id="user_dev",
            org_id=None,
        )
    assert customer_id == "cus_live"
    create.assert_called_once()
    assert create.call_args.kwargs["idempotency_key"] == (
        "secureai-customer-user_dev-replace-cus_sandbox"
    )


def test_has_entitled_subscription_false_when_ids_missing(tmp_path: Path) -> None:
    billing = _billing(tmp_path)
    with (
        patch(
            "stripe.Subscription.retrieve",
            side_effect=InvalidRequestError(
                message="No such subscription: 'sub_sandbox'",
                param="id",
                code="resource_missing",
            ),
        ),
        patch(
            "stripe.Subscription.list",
            return_value={"data": []},
        ) as listed,
    ):
        assert (
            billing.has_entitled_subscription(
                customer_id="cus_live",
                subscription_id="sub_sandbox",
            )
            is False
        )
    statuses = [call.kwargs["status"] for call in listed.call_args_list]
    assert statuses == ["active", "past_due", "trialing"]
    assert all(call.kwargs["limit"] == 1 for call in listed.call_args_list)


def test_has_entitled_subscription_true_for_live_active(tmp_path: Path) -> None:
    billing = _billing(tmp_path)
    with patch(
        "stripe.Subscription.retrieve",
        return_value={"id": "sub_live", "status": "active", "customer": "cus_live"},
    ):
        assert (
            billing.has_entitled_subscription(
                customer_id="cus_live",
                subscription_id="sub_live",
            )
            is True
        )


def test_has_entitled_subscription_lists_when_stored_sub_absent(tmp_path: Path) -> None:
    billing = _billing(tmp_path)

    def list_by_status(**kwargs: object) -> dict[str, object]:
        if kwargs.get("status") == "past_due":
            return {"data": [{"id": "sub_other", "status": "past_due"}]}
        return {"data": []}

    with (
        patch(
            "stripe.Subscription.retrieve",
            side_effect=InvalidRequestError(
                message="No such subscription",
                param="id",
                code="resource_missing",
            ),
        ),
        patch("stripe.Subscription.list", side_effect=list_by_status),
    ):
        assert (
            billing.has_entitled_subscription(
                customer_id="cus_live",
                subscription_id="sub_gone",
            )
            is True
        )


def test_customer_exists_raises_provider_error_for_other_failures(tmp_path: Path) -> None:
    billing = _billing(tmp_path)
    with patch(
        "stripe.Customer.retrieve",
        side_effect=InvalidRequestError(message="bad request", param=None, code="parameter_invalid"),
    ):
        with pytest.raises(StripeProviderError):
            billing.customer_exists("cus_x")
