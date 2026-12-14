"""Trusted proxy client IP extraction."""

import pytest

from secureai_shared.proxy import client_ip_from_headers, parse_trusted_proxies, peer_is_trusted


def test_untrusted_peer_ignores_forwarded_for() -> None:
    trusted = parse_trusted_proxies("10.0.0.1")
    assert (
        client_ip_from_headers(
            peer="203.0.113.9",
            forwarded_for="198.51.100.7, 10.0.0.1",
            trusted_proxies=trusted,
        )
        == "203.0.113.9"
    )


def test_trusted_peer_uses_rightmost_untrusted_forwarded_for() -> None:
    trusted = parse_trusted_proxies("10.0.0.0/8")
    assert peer_is_trusted("10.1.2.3", trusted)
    # Client-forged leftmost hop must not win over the address the proxy appended.
    assert (
        client_ip_from_headers(
            peer="10.1.2.3",
            forwarded_for="203.0.113.99, 198.51.100.7, 10.1.2.3",
            trusted_proxies=trusted,
        )
        == "198.51.100.7"
    )


def test_trusted_peer_without_header_falls_back() -> None:
    trusted = parse_trusted_proxies("127.0.0.1")
    assert (
        client_ip_from_headers(peer="127.0.0.1", forwarded_for=None, trusted_proxies=trusted)
        == "127.0.0.1"
    )


def test_invalid_trusted_proxy_rejected() -> None:
    with pytest.raises(RuntimeError, match="TRUSTED_PROXY_IPS"):
        parse_trusted_proxies("not-an-ip")
