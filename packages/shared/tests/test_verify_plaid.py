"""Plaid ownership stub and sandbox providers."""

import pytest

from secureai_shared.verify_plaid import (
    SandboxPlaidOwnershipProvider,
    StubPlaidOwnershipProvider,
    build_plaid_ownership_provider,
    ownership_allows_create,
)


def test_stub_when_keys_absent() -> None:
    provider = build_plaid_ownership_provider(client_id="", secret="")
    assert isinstance(provider, StubPlaidOwnershipProvider)
    result = provider.check_ownership(
        vendor="ACME",
        account_last4="1234",
        account_hash="a" * 64,
        correlation_id="vrf_1",
    )
    assert result.status == "skipped"
    assert not ownership_allows_create(result.status, override=False)
    assert ownership_allows_create(result.status, override=True)


def test_sandbox_is_simulated_never_matched() -> None:
    provider = SandboxPlaidOwnershipProvider(client_id="id", secret="secret", env="sandbox")
    ok = provider.check_ownership(
        vendor="Totally Not The Vendor",
        account_last4="0000",
        account_hash="a" * 64,
        correlation_id="vrf_2",
    )
    assert ok.status == "simulated"
    assert ok.status != "matched"
    assert ownership_allows_create(ok.status, override=False)
    bad = provider.check_ownership(
        vendor="ACME",
        account_last4="12",
        account_hash="a" * 64,
        correlation_id="vrf_3",
    )
    assert bad.status == "mismatch"


def test_sandbox_gated_to_auth_mode_dev() -> None:
    stubbed = build_plaid_ownership_provider(
        client_id="id", secret="secret", env="sandbox", auth_mode="clerk"
    )
    assert isinstance(stubbed, StubPlaidOwnershipProvider)
    live = build_plaid_ownership_provider(
        client_id="id", secret="secret", env="sandbox", auth_mode="dev"
    )
    assert isinstance(live, SandboxPlaidOwnershipProvider)


def test_production_env_uses_stub() -> None:
    provider = build_plaid_ownership_provider(
        client_id="id", secret="secret", env="production", auth_mode="dev"
    )
    assert isinstance(provider, StubPlaidOwnershipProvider)


def test_sandbox_rejects_production_env_on_class() -> None:
    with pytest.raises(RuntimeError, match="sandbox or development"):
        SandboxPlaidOwnershipProvider(client_id="id", secret="secret", env="production")
