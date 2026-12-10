"""URL and address checks for the web fetcher (4A): the SSRF guard.

Only http and https URLs on allowed ports, without credentials, whose host resolves exclusively to
public addresses are fetched. The fetcher then connects to the checked address itself (the
hostname is sent as Host and TLS SNI), so DNS cannot change the answer between check and connect.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

Resolver = Callable[[str], Awaitable[list[str]]]
DEFAULT_PORTS = {"http": 80, "https": 443}


class UnsafeURL(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Target:
    """A checked URL: ``url`` is normalized; ``host`` is ASCII (IDNA) and lowercase."""

    url: str
    scheme: str
    host: str
    port: int
    path_and_query: str

    @property
    def origin(self) -> str:
        default = DEFAULT_PORTS[self.scheme] == self.port
        return f"{self.scheme}://{self.host}" + ("" if default else f":{self.port}")

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if DEFAULT_PORTS[self.scheme] == self.port else f"{host}:{self.port}"


def parse_url(url: str) -> Target:
    """Normalize ``url``: lowercase scheme and host, default port and fragment dropped, path "/"."""
    raw = url.strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise UnsafeURL("invalid_url", f"Not a valid URL: {raw[:200]}") from exc
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        raise UnsafeURL("blocked_scheme", "Only http and https URLs can be fetched.")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURL("invalid_url", "URLs with credentials are not fetched.")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise UnsafeURL("invalid_url", f"URL has no host: {raw[:200]}")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise UnsafeURL("invalid_url", f"Invalid host name: {host[:100]}") from exc
    port = port or DEFAULT_PORTS[scheme]
    path = parts.path or "/"
    path_and_query = path + (f"?{parts.query}" if parts.query else "")
    netloc = f"[{host}]" if ":" in host else host
    if port != DEFAULT_PORTS[scheme]:
        netloc = f"{netloc}:{port}"
    normalized = urlunsplit((scheme, netloc, path, parts.query, ""))
    return Target(normalized, scheme, host, port, path_and_query)


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def system_resolver(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def check_target(
    target: Target, resolver: Resolver, allowed_ports: list[int], allow_private: bool
) -> str:
    """Return the address to connect to, or raise ``UnsafeURL``."""
    if target.port not in allowed_ports:
        raise UnsafeURL("blocked_port", f"Port {target.port} is not allowed.")
    try:
        literal = ipaddress.ip_address(target.host)
        addresses = [str(literal)]
    except ValueError:
        try:
            addresses = await resolver(target.host)
        except OSError as exc:
            raise UnsafeURL("dns_error", f"Could not resolve {target.host}.") from exc
    if not addresses:
        raise UnsafeURL("dns_error", f"Could not resolve {target.host}.")
    if not allow_private:
        blocked = [a for a in addresses if not is_public_address(a)]
        if blocked:
            raise UnsafeURL(
                "blocked_address",
                f"{target.host} resolves to a private, loopback or reserved address; not fetched.",
            )
    return addresses[0]
