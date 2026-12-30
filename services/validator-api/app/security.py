from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata.internal"}


class UnsafeUrlError(ValueError):
    """Raised when a URL violates SSRF egress safety rules."""


def is_ip_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_http_url(url: str, resolve_dns: bool = True) -> str:
    """Validate that url uses http/https and does not target private/internal hosts."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeUrlError(f"unsupported_scheme:{parsed.scheme or 'empty'}")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise UnsafeUrlError("missing_hostname")

    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".local"):
        raise UnsafeUrlError(f"blocked_hostname:{hostname}")

    # Literal IP check
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None

    if ip is not None:
        if not is_ip_public(ip):
            raise UnsafeUrlError(f"blocked_non_public_ip:{hostname}")
        return url.strip()

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise UnsafeUrlError(f"dns_resolution_failed:{hostname}") from exc
        for info in infos:
            addr = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if not is_ip_public(resolved_ip):
                raise UnsafeUrlError(f"blocked_resolved_ip:{addr}")

    return url.strip()
