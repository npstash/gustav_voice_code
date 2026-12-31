"""The IPv4 addresses of a host name, and the selection of the public ones."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable

type Resolver = Callable[[str], Awaitable[frozenset[str]]]


async def resolve(host: str) -> frozenset[str]:
    """The IPv4 addresses of a host name. Raise OSError when the name has none."""
    found = await asyncio.get_running_loop().getaddrinfo(host=host, port=None, family=socket.AF_INET,
                                                         type=socket.SOCK_STREAM)
    return frozenset(str(entry[4][0]) for entry in found)


def public(addresses: frozenset[str]) -> frozenset[str]:
    """The public IPv4 addresses. The server also announces the addresses of its container."""
    found: set[str] = set()
    for text in addresses:
        try:
            address = ipaddress.ip_address(text)
        except ValueError:
            continue
        if address.version == 4 and address.is_global:
            found.add(text)
    return frozenset(found)


__all__ = ["Resolver", "public", "resolve"]
