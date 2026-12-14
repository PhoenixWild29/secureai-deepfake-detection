"""Trusted-proxy client IP extraction for public rate limits.

Behind Railway (or any reverse proxy) ``request.client.host`` is the proxy.
When the peer is in ``TRUSTED_PROXY_IPS``, walk ``X-Forwarded-For`` from
right to left, skip trusted proxy hops, and use the first untrusted address
as the client. An empty allow-list keeps TCP-peer-only keys so untrusted
clients cannot pick a fresh bucket by forging the header.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence


def parse_trusted_proxies(raw: str | Sequence[str]) -> tuple[ipaddress._BaseNetwork, ...]:
    """Parse comma-separated IPs or CIDRs into networks."""

    if isinstance(raw, str):
        parts = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        parts = [str(part).strip() for part in raw if str(part).strip()]
    networks: list[ipaddress._BaseNetwork] = []
    for part in parts:
        try:
            if "/" in part:
                networks.append(ipaddress.ip_network(part, strict=False))
            else:
                networks.append(ipaddress.ip_network(f"{part}/32" if ":" not in part else f"{part}/128", strict=False))
        except ValueError as exc:
            raise RuntimeError(f"TRUSTED_PROXY_IPS entry is invalid: {part}") from exc
    return tuple(networks)


def peer_is_trusted(peer: str, trusted: Sequence[ipaddress._BaseNetwork]) -> bool:
    if not trusted or not peer or peer == "unknown":
        return False
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(address in network for network in trusted)


def client_ip_from_headers(
    *,
    peer: str,
    forwarded_for: str | None,
    trusted_proxies: Sequence[ipaddress._BaseNetwork],
) -> str:
    """Return the rate-limit key host.

    Trust ``X-Forwarded-For`` only when the TCP peer is a configured proxy.
    Walk the chain from right to left, skipping trusted proxy hops, and use the
    first untrusted address. The leftmost entry alone is attacker-controlled
    when a client forges the header before the proxy appends.
    """

    cleaned_peer = (peer or "").strip() or "unknown"
    if not peer_is_trusted(cleaned_peer, trusted_proxies):
        return cleaned_peer
    if not forwarded_for or not forwarded_for.strip():
        return cleaned_peer
    hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
    if not hops:
        return cleaned_peer
    for hop in reversed(hops):
        try:
            address = ipaddress.ip_address(hop)
        except ValueError:
            continue
        if any(address in network for network in trusted_proxies):
            continue
        return hop
    # Entire chain was trusted (or unparseable); fall back to the leftmost
    # parseable hop, else the peer.
    for hop in hops:
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        return hop
    return cleaned_peer
