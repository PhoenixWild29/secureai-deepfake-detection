"""Callback sweep: stub skips without arming a code."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from secureai_shared.verify_action import ActionOrigin, build_payment_action
from secureai_shared.verify_callback import StubCallbackProvider, sweep_due_callbacks
from secureai_shared.verify_store import (
    CallbackStatus,
    ContactSource,
    MemoryVerifyStore,
    utcnow,
)


def test_sweep_stub_marks_skipped_without_code() -> None:
    store = MemoryVerifyStore()
    contact, _enroll = store.create_contact(
        org_id="org_test",
        display_name="Ada",
        email=None,
        phone="+15551212",
        created_by="user_dev",
        contact_source=ContactSource.manual_entry,
    )
    store.complete_enrollment(
        contact.id,
        credential_id="cred",
        public_key="pk",
        sign_count=0,
        aaguid=None,
        transports=None,
    )
    action = build_payment_action(
        request_id="vrf_sweepstub0001",
        initiator_id="user_dev",
        origin=ActionOrigin.human,
        amount="10",
        currency="USD",
        payee="ACME",
        account_number="1111222233334444",
        account_pepper="pepper",
    )
    request, _token = store.create_request(
        org_id="org_test",
        contact_id=contact.id,
        requester_user_id="user_dev",
        action=action,
    )
    item = store._requests[request.id]  # noqa: SLF001
    store._requests[request.id] = (  # noqa: SLF001
        replace(item[0], created_at=utcnow() - timedelta(hours=1)),
        item[1],
    )
    counts = sweep_due_callbacks(
        store,
        StubCallbackProvider(),
        auth_mode="clerk",
        fallback_seconds=900,
        limit=10,
    )
    assert counts == {"triggered": 0, "skipped": 1}
    refreshed = store.get_request(request.id)
    assert refreshed is not None
    assert refreshed.callback_status is CallbackStatus.skipped
    assert refreshed.callback_code_hash is None
    assert refreshed.callback_attempts == 0
