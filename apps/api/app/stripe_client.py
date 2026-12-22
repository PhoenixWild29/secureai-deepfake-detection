"""Stripe Checkout, Customer Portal, and webhook signature checks.

Calls stay in this module so tests can replace them without hitting Stripe.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from secureai_shared.billing import ENTITLED_STATUSES
from secureai_shared.settings import Settings

logger = logging.getLogger("secureai.api.stripe")


class StripeNotConfigured(Exception):
    """A secret or price id required for this call is empty."""


class StripeSignatureError(Exception):
    """The webhook signature is missing or does not match the payload."""


class StripeProviderError(Exception):
    """Stripe returned an error or an incomplete object."""


@dataclass(frozen=True)
class StartedCheckout:
    url: str
    session_id: str


def _resource_missing(exc: BaseException) -> bool:
    """True when Stripe says the id is not in the current mode (test vs live)."""

    code = getattr(exc, "code", None)
    if code == "resource_missing":
        return True
    message = str(exc).lower()
    return "no such customer" in message or "no such subscription" in message


class StripeBilling:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def checkout_ready(self, plan: str) -> bool:
        return bool(self.settings.stripe_secret_key and self.price_for(plan))

    def portal_ready(self) -> bool:
        return bool(self.settings.stripe_secret_key)

    def price_for(self, plan: str) -> str:
        if plan == "pro":
            return self.settings.stripe_price_pro
        if plan == "team":
            return self.settings.stripe_price_team
        return ""

    def customer_exists(self, customer_id: str) -> bool:
        """Return False when the id is absent from the current Stripe mode."""

        if not customer_id:
            return False
        if not self.settings.stripe_secret_key:
            raise StripeNotConfigured("secret")
        import stripe
        from stripe import InvalidRequestError

        try:
            stripe.Customer.retrieve(customer_id, api_key=self.settings.stripe_secret_key)
        except InvalidRequestError as exc:
            if _resource_missing(exc):
                return False
            raise StripeProviderError("customer") from exc
        except stripe.StripeError as exc:
            raise StripeProviderError("customer") from exc
        return True

    def ensure_customer(self, *, existing: str | None, user_id: str, org_id: str | None) -> str:
        """Return a customer id that exists in the current Stripe mode.

        A stored id from the other mode (test vs live) returns 404 here. Drop it
        and create a customer under this key so Checkout and the portal can open.
        """

        if existing and self.customer_exists(existing):
            return existing
        if not self.settings.stripe_secret_key:
            raise StripeNotConfigured("secret")
        import stripe

        scope = org_id or user_id
        try:
            customer = stripe.Customer.create(
                metadata={"user_id": user_id, "org_id": org_id or ""},
                api_key=self.settings.stripe_secret_key,
                idempotency_key=f"secureai-customer-{scope}",
            )
        except stripe.StripeError as exc:
            raise StripeProviderError("customer") from exc
        customer_id = customer["id"]
        if not isinstance(customer_id, str) or not customer_id:
            raise StripeProviderError("customer id")
        if existing and customer_id != existing:
            logger.info(
                "replaced stripe customer missing_in_mode previous=%s next=%s scope=%s",
                existing,
                customer_id,
                scope,
            )
        return customer_id

    def has_entitled_subscription(
        self,
        *,
        customer_id: str,
        subscription_id: str | None,
    ) -> bool:
        """True when Stripe still has an active/trialing/past_due subscription.

        Used so a sandbox entitlement left in Postgres cannot block live Checkout
        after the API key switches modes. A missing subscription id falls through
        to the customer's current subscriptions.
        """

        if not customer_id:
            return False
        if not self.settings.stripe_secret_key:
            raise StripeNotConfigured("secret")
        import stripe
        from stripe import InvalidRequestError

        if subscription_id:
            try:
                sub = stripe.Subscription.retrieve(
                    subscription_id,
                    api_key=self.settings.stripe_secret_key,
                )
            except InvalidRequestError as exc:
                if not _resource_missing(exc):
                    raise StripeProviderError("subscription") from exc
            except stripe.StripeError as exc:
                raise StripeProviderError("subscription") from exc
            else:
                status = sub.get("status") if hasattr(sub, "get") else getattr(sub, "status", None)
                sub_customer = sub.get("customer") if hasattr(sub, "get") else getattr(sub, "customer", None)
                if isinstance(sub_customer, dict):
                    sub_customer = sub_customer.get("id")
                if status in ENTITLED_STATUSES and (not sub_customer or sub_customer == customer_id):
                    return True

        try:
            listed = stripe.Subscription.list(
                customer=customer_id,
                status="all",
                limit=20,
                api_key=self.settings.stripe_secret_key,
            )
        except InvalidRequestError as exc:
            if _resource_missing(exc):
                return False
            raise StripeProviderError("subscription list") from exc
        except stripe.StripeError as exc:
            raise StripeProviderError("subscription list") from exc

        rows = listed.get("data") if hasattr(listed, "get") else getattr(listed, "data", None)
        if not isinstance(rows, list):
            return False
        for row in rows:
            status = row.get("status") if hasattr(row, "get") else getattr(row, "status", None)
            if status in ENTITLED_STATUSES:
                return True
        return False

    def checkout_url(
        self,
        *,
        customer_id: str,
        price_id: str,
        user_id: str,
        org_id: str | None,
        plan: str,
    ) -> StartedCheckout:
        if not self.settings.stripe_secret_key or not price_id:
            raise StripeNotConfigured("checkout")
        if plan not in {"pro", "team"}:
            raise StripeProviderError("plan")
        import stripe

        # The plan is recorded on our Checkout intent, not read back from metadata.
        metadata = {"user_id": user_id, "org_id": org_id or ""}
        try:
            session = stripe.checkout.Session.create(
                mode="subscription",
                customer=customer_id,
                client_reference_id=org_id or user_id,
                line_items=[{"price": price_id, "quantity": 1}],
                success_url=f"{self.settings.public_app_url}/billing?checkout=success",
                cancel_url=f"{self.settings.public_app_url}/billing?checkout=cancel",
                metadata=metadata,
                subscription_data={"metadata": metadata},
                api_key=self.settings.stripe_secret_key,
            )
        except stripe.StripeError as exc:
            raise StripeProviderError("checkout") from exc
        url = session["url"]
        session_id = session["id"]
        if not isinstance(url, str) or not url:
            raise StripeProviderError("checkout url")
        if not isinstance(session_id, str) or not session_id:
            raise StripeProviderError("checkout session")
        return StartedCheckout(url=url, session_id=session_id)

    def portal_url(self, *, customer_id: str) -> str:
        if not self.settings.stripe_secret_key:
            raise StripeNotConfigured("portal")
        import stripe

        try:
            session = stripe.billing_portal.Session.create(
                customer=customer_id,
                return_url=f"{self.settings.public_app_url}/billing",
                api_key=self.settings.stripe_secret_key,
            )
        except stripe.StripeError as exc:
            raise StripeProviderError("portal") from exc
        url = session["url"]
        if not isinstance(url, str) or not url:
            raise StripeProviderError("portal url")
        return url

    def parse_event(self, payload: bytes, signature: str | None) -> dict[str, object]:
        if not self.settings.stripe_webhook_secret:
            raise StripeNotConfigured("webhook")
        if not signature:
            raise StripeSignatureError("missing signature")
        import stripe
        from stripe import SignatureVerificationError

        try:
            event = stripe.Webhook.construct_event(
                payload,
                signature,
                self.settings.stripe_webhook_secret,
            )
        except (ValueError, SignatureVerificationError) as exc:
            raise StripeSignatureError("invalid signature") from exc
        plain = event.to_dict()
        if not isinstance(plain, dict):
            raise StripeSignatureError("unreadable event")
        return plain
