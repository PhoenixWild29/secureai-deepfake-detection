"""Plaid ownership stub and sandbox providers."""

from secureai_shared.verify_plaid import (
    SandboxPlaidOwnershipProvider,
    StubPlaidOwnershipProvider,
    build_plaid_ownership_provider,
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


def test_sandbox_local_match() -> None:
    provider = SandboxPlaidOwnershipProvider(client_id="id", secret="secret", env="sandbox")
    matched = provider.check_ownership(
        vendor="ACME",
        account_last4="1234",
        account_hash="a" * 64,
        correlation_id="vrf_2",
    )
    assert matched.status == "matched"
    bad = provider.check_ownership(
        vendor="ACME",
        account_last4="12",
        account_hash="a" * 64,
        correlation_id="vrf_3",
    )
    assert bad.status == "mismatch"
