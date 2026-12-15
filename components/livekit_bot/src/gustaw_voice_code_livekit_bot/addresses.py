"""The network address that counts for a login: the sender of the connection, or the client of a trusted proxy.

An IPv4 address counts as itself. The addresses of one IPv6 network of the length IPV6_PREFIX count as one
address: one client has all the addresses of such a network.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network
type Address = ipaddress.IPv4Address | ipaddress.IPv6Address

IPV6_PREFIX = 64
NO_ADDRESS = "unknown"             # the address of a sender that has no network address
FORWARDED_FOR = "X-Forwarded-For"
TRUSTED_PROXIES_KEY = "login.trusted_proxies"


def networks(values: Sequence[str]) -> list[Network]:
    """The networks of a list of addresses and networks. Raise ValueError for a text that is none of them, and
    for a network with the prefix length 0: it holds each address, so each sender is a trusted proxy."""
    found = [ipaddress.ip_network(value.strip(), strict=False) for value in values]
    if any(network.prefixlen == 0 for network in found):
        raise ValueError("a network with the prefix length 0")
    return found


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


@dataclass(frozen=True)
class LoginAddress:
    """The address that counts for a login. ``address`` is None when the address of the client is not known;
    then ``problem`` gives the cause, with the sender of the connection."""
    address: str | None
    problem: str = ""


def client_address(peer: str | None, forwarded: Sequence[str], trusted: Sequence[Network]) -> LoginAddress:
    """The address that counts for a login. ``peer``: the sender of the connection. ``forwarded``: the values
    of its X-Forwarded-For headers.

    The header counts only from a sender in ``trusted``: then the address is the last one of the header that
    is no trusted proxy. A proxy adds the address of its sender at the end, so a client cannot give that one.
    The address is not known when a sender that is not trusted sends the header: it can be a proxy that the
    configuration does not name. It is not known when the header of a trusted sender gives no such address.
    """
    direct = _address(text=peer) if peer else None
    if direct is None:
        return LoginAddress(address=NO_ADDRESS)
    if not _is_in(address=direct, trusted=trusted):
        if forwarded:
            return LoginAddress(address=None, problem=f"the sender {direct} sent {FORWARDED_FOR} and is not in "
                                                      f"{TRUSTED_PROXIES_KEY}")
        return LoginAddress(address=_counted(address=direct))
    for text in reversed(",".join(forwarded).split(",")):
        address = _address(text=text)
        if address is None:
            break
        if not _is_in(address=address, trusted=trusted):
            return LoginAddress(address=_counted(address=address))
    return LoginAddress(address=None, problem=f"{FORWARDED_FOR} of the trusted proxy {direct} gives no address of a "
                                              f"client; check {TRUSTED_PROXIES_KEY} and the proxy")


__all__ = ["FORWARDED_FOR", "IPV6_PREFIX", "LoginAddress", "NO_ADDRESS", "Network", "TRUSTED_PROXIES_KEY",
           "client_address", "networks"]
