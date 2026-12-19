"""Who is the visitor? Needed for rate limits.

Online, a request travels: visitor -> Cloudflare -> Caddy -> this app.
So the app's direct peer (request.remote_addr) is always Caddy, and Caddy's
peer is a Cloudflare server. Both pass on who they talked to in a header,
but anybody can *send* those headers too. So we only believe a header when
it comes from someone we trust:

1. X-Real-IP is believed only when our direct peer is in TRUSTED_PROXIES
   (Caddy on the server's own private network). Caddy overwrites it with the
   address that really connected to it.
2. CF-Connecting-IP is believed only when that address is one of
   Cloudflare's published IP ranges.

On your own PC TRUSTED_PROXIES is empty, so the peer address is used as is.
"""

import ipaddress
import os
from pathlib import Path

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

CLOUDFLARE_IPS_FILE = Path(__file__).parent / "cloudflare_ips.txt"


def parse_networks(lines) -> list[Network]:
    """CIDR ranges, one per item; blank items and # comments are skipped."""
    networks = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if line:
            networks.append(ipaddress.ip_network(line, strict=False))
    return networks


CLOUDFLARE_NETWORKS = parse_networks(CLOUDFLARE_IPS_FILE.read_text(encoding="utf-8").splitlines())


def trusted_proxies_from_env() -> list[Network]:
    """TRUSTED_PROXIES in .env: comma-separated ranges, e.g. "127.0.0.0/8,172.16.0.0/12"."""
    return parse_networks(os.environ.get("TRUSTED_PROXIES", "").split(","))


def parse_ip(text: str | None):
    """An IP address object, or None for anything that isn't exactly one address."""
    if not text or len(text) > 45:  # 45 = the longest IPv6 address in text form
        return None
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        return None


def in_networks(address, networks: list[Network]) -> bool:
    return address is not None and any(address in network for network in networks)


def client_ip(remote_addr: str | None, headers, trusted_proxies: list[Network]) -> str:
    """The visitor's IP address as text, trusting headers only from trusted senders."""
    peer = parse_ip(remote_addr)
    if in_networks(peer, trusted_proxies):
        forwarded = parse_ip(headers.get("X-Real-IP"))
        if forwarded is not None:
            peer = forwarded
    if in_networks(peer, CLOUDFLARE_NETWORKS):
        visitor = parse_ip(headers.get("CF-Connecting-IP"))
        if visitor is not None:
            return str(visitor)
    return str(peer) if peer is not None else "unknown"
