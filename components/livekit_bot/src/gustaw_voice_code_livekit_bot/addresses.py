"""The network address that counts for a login: the sender of the connection, or the client of a trusted proxy.

An IPv4 address counts as itself. The addresses of one IPv6 network of the length IPV6_PREFIX count as one
address: one client has all the addresses of such a network.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Sequence

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network
type Address = ipaddress.IPv4Address | ipaddress.IPv6Address

IPV6_PREFIX = 64
NO_ADDRESS = "unknown"             # the address of a sender that has no network address


def networks(values: Sequence[str]) -> list[Network]:
    """The networks of a list of addresses and networks. Raise ValueError for a text that is none of them."""
    return [ipaddress.ip_network(value.strip(), strict=False) for value in values]


def _address(text: str) -> Address | None:
    try:
        address = ipaddress.ip_address(text.strip().split("%")[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _counted(address: Address) -> str:
    """The name under which an address counts: an IPv4 address, or the network of an IPv6 address."""
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    return str(ipaddress.IPv6Network((address, IPV6_PREFIX), strict=False))


def _is_in(address: Address, trusted: Sequence[Network]) -> bool:
    return any(address in network for network in trusted)


def is_trusted(peer: str | None, trusted: Sequence[Network]) -> bool:
    """The sender of a connection is a trusted proxy."""
    direct = _address(text=peer) if peer else None
    return direct is not None and _is_in(address=direct, trusted=trusted)


def client_address(peer: str | None, forwarded: Sequence[str], trusted: Sequence[Network]) -> str:
    """The address that counts for a login. ``peer``: the sender of the connection. ``forwarded``: the values
    of its X-Forwarded-For headers.

    The header counts only from a sender in ``trusted``: then the address is the last one of the header that
    is no trusted proxy. A proxy adds the address of its sender at the end, so a client cannot give that one.
    A value that is no address, or no such address, gives the sender.
    """
    direct = _address(text=peer) if peer else None
    if direct is None:
        return NO_ADDRESS
    if _is_in(address=direct, trusted=trusted):
        for text in reversed(",".join(forwarded).split(",")):
            address = _address(text=text)
            if address is None:
                break
            if not _is_in(address=address, trusted=trusted):
                return _counted(address=address)
    return _counted(address=direct)


__all__ = ["IPV6_PREFIX", "NO_ADDRESS", "Network", "client_address", "is_trusted", "networks"]
