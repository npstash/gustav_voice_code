"""CI tests of the login limit, the log lines of refused logins and the address of a login."""
import asyncio
import logging

import pytest

from gustav_voice_code_voice_client.addresses import NO_ADDRESS, TRUSTED_PROXIES_KEY, client_address, networks
from gustav_voice_code_voice_client.login_limit import LimitStart, LoginLimit, RefusedLoginLog


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_login_limit_blocks_an_address_after_too_many_failed_logins() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, clock=clock)
    nothing, block = LimitStart(address=False, user=False), LimitStart(address=True, user=False)
    for number in range(4):
        assert limit.failed(username=f"user-{number}", address="a") == nothing       # each username counts
        clock.now += 500                              # 5 failed logins in 2000 s: only 4 are in the 1800 s
    assert limit.failed(username="owner", address="a") == nothing and limit.refused_s(username="owner", address="a") == 0
    for _ in range(4):
        clock.now += 15                               # a slow guess
        assert limit.failed(username="owner", address="b") == nothing
    limit.succeeded(username="guest", address="b")        # a login that succeeds changes no count
    assert limit.failed(username="owner", address="b") == block   # the failed login number 5 in 1800 s
    assert limit.refused_s(username="owner", address="b") == limit.refused_s(username="guest", address="b") == 1800
    assert limit.refused_s(username="owner", address="c") == 0    # the username is not blocked
    clock.now += 1799
    assert limit.refused_s(username="owner", address="b") == 1    # a login in the block does not extend it
    clock.now += 1
    assert limit.refused_s(username="owner", address="b") == 0
    assert limit.failed(username="owner", address="b") == nothing     # the count started again


def test_one_try_each_15_s_from_one_address_gets_few_password_checks_in_a_day() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, clock=clock)
    checks = 0
    for _ in range(5760):
        if limit.refused_s(username="owner", address="a") == 0:
            checks += 1
            limit.failed(username="owner", address="a")
        clock.now += 15
    assert checks <= 5 * 48


def test_the_login_limit_limits_a_username_to_its_known_addresses() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, user_attempts_max=20, clock=clock, known_addresses_max=3)
    limit.succeeded(username="owner", address="home")
    for number in range(19):
        assert not limit.failed(username="owner", address=f"a{number // 5}").user
        clock.now += 1
    assert limit.refused_s(username="owner", address="new") == 0
    assert limit.failed(username="owner", address="a4") == LimitStart(address=False, user=True)   # number 20
    assert limit.refused_s(username="owner", address="new") == 1800       # also for the right password
    assert limit.refused_s(username="owner", address="home") == 0         # a known address is not limited
    assert limit.refused_s(username="guest", address="new") == 0          # another username is not limited
    for _ in range(4):
        assert limit.failed(username="owner", address="home") == LimitStart(address=False, user=False)
    assert limit.failed(username="owner", address="home").address         # a known address has its own block
    assert limit.refused_s(username="owner", address="home") == 1800
    clock.now += 1800
    assert limit.refused_s(username="owner", address="new") == 0 and limit.tracked_users == 0
    for address in ("work", "train", "hotel"):                       # the oldest known address goes
        limit.succeeded(username="owner", address=address)
    limit.succeeded(username="owner", address="work")
    for number in range(20):
        limit.failed(username="owner", address=f"b{number // 4}")
    assert [limit.refused_s(username="owner", address=address) > 0 for address in ("home", "work", "train", "hotel")] \
        == [True, False, False, False]


def test_many_addresses_get_few_password_checks_of_one_username_in_a_day() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, user_attempts_max=20, clock=clock)
    checks = 0
    for second in range(0, 86400, 10):                                # a new address every 10 s
        address = f"a{second}"
        if limit.refused_s(username="owner", address=address) == 0:
            checks += 1
            limit.failed(username="owner", address=address)
        clock.now += 10
    assert checks <= 20 * 48


def test_a_login_with_no_known_address_has_only_the_limit_of_its_username() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=2, block_s=1800, user_attempts_max=5, clock=clock)
    for _ in range(4):
        assert limit.failed(username="owner", address=None) == LimitStart(address=False, user=False)
        assert limit.refused_s(username="owner", address=None) == 0       # no block of an address
    assert limit.tracked_addresses == 0
    limit.succeeded(username="owner", address=None)                       # it makes no known address
    assert limit.failed(username="owner", address=None) == LimitStart(address=False, user=True)
    assert limit.refused_s(username="owner", address=None) == limit.refused_s(username="owner", address="new") == 1800
    assert limit.refused_s(username="guest", address=None) == 0


def test_the_login_limit_has_a_maximum_of_addresses_and_of_usernames_and_keeps_the_users_that_exist() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=2, block_s=1800, user_attempts_max=2, clock=clock, tracked_max=100,
                       known=lambda username: username == "owner")
    assert not limit.failed(username="owner", address="o1").user
    assert limit.failed(username="owner", address="o2").user                         # the limit of a user that exists
    for number in range(5000):                                                   # random usernames and addresses
        limit.failed(username=f"random-{number}", address=f"a{number}")
        assert limit.tracked_users <= 100 and limit.tracked_addresses <= 100
    for number in range(500):                                                    # the ones that get a block
        limit.failed(username=f"blocked-{number}", address=f"b{number}")
        limit.failed(username=f"blocked-{number}", address=f"b{number}")
        assert limit.tracked_users <= 100 and limit.tracked_addresses <= 100
    assert limit.refused_s(username="owner", address="new") == 1800
    assert limit.refused_s(username="blocked-499", address="new") == limit.refused_s(username="nobody", address="b499") == 1800
    assert limit.refused_s(username="blocked-0", address="new") == limit.refused_s(username="nobody", address="b0") == 0
    clock.now += 1800                                                            # each ended entry is gone
    assert limit.refused_s(username="nobody", address="new") == 0
    assert limit.tracked_users == limit.tracked_addresses == 0
    assert not limit.failed(username="owner", address="o3").user
    for number in range(200):
        limit.failed(username=f"random-{number}", address=f"a{number}")
    assert limit.failed(username="owner", address="o4").user                         # its count stayed in the flood


def test_the_address_of_a_login_is_the_last_one_of_the_header_that_a_trusted_proxy_gives() -> None:
    trusted = networks(values=["172.18.0.0/16", "10.0.0.1", "fd00:1::/64"])
    proxy = "172.18.0.5"
    cases: list[tuple[str | None, list[str], str | None]] = [
        ("203.0.113.9", [], "203.0.113.9"),                                   # a client with no proxy
        ("fe80::1%eth0", [], "fe80::/64"),
        (proxy, ["198.51.100.1"], "198.51.100.1"),
        (proxy, ["6.6.6.6, 198.51.100.1"], "198.51.100.1"),                   # the client wrote the first one
        (proxy, ["6.6.6.6", "198.51.100.1"], "198.51.100.1"),                 # two headers
        (proxy, ["198.51.100.1, 10.0.0.1 ,172.18.0.9"], "198.51.100.1"),      # a second trusted proxy
        (proxy, ["2001:db8:1:2:aaaa:bbbb:cccc:dddd"], "2001:db8:1:2::/64"),   # an IPv6 network is one address
        (proxy, ["::ffff:198.51.100.1"], "198.51.100.1"),                     # IPv4 in the IPv6 form
        ("fd00:1::5", ["198.51.100.1"], "198.51.100.1"),
        ("::ffff:172.18.0.5", ["198.51.100.1"], "198.51.100.1"),
        (None, ["198.51.100.1"], NO_ADDRESS), ("a unix socket", [], NO_ADDRESS),
        # The address of the client is not known.
        ("203.0.113.9", ["198.51.100.1"], None),                              # a sender that is not trusted
        ("172.19.0.5", ["198.51.100.1"], None),
        (proxy, ["198.51.100.1, unknown"], None),                             # no address
        (proxy, ["198.51.100.1:4711"], None),
        (proxy, ["172.18.0.9, 10.0.0.1"], None),                              # only trusted proxies
        (proxy, [""], None),
        (proxy, [], None)]                                                    # no header
    for peer, forwarded, expected in cases:
        found = client_address(peer=peer, forwarded=forwarded, trusted=trusted)
        assert found.address == expected, (peer, forwarded)
        assert (TRUSTED_PROXIES_KEY in found.problem) is (expected is None)   # the cause names the key
    not_trusted = client_address(peer="172.19.0.5", forwarded=["hunter2, 198.51.100.1"], trusted=trusted)
    assert "the sender 172.19.0.5 " in not_trusted.problem and "hunter2" not in not_trusted.problem
    no_client = client_address(peer=proxy, forwarded=["hunter2"], trusted=trusted)
    assert f"the trusted proxy {proxy} " in no_client.problem and "hunter2" not in no_client.problem
    assert client_address(peer=proxy, forwarded=[], trusted=[]).address == proxy             # the default: no proxy
    assert client_address(peer=proxy, forwarded=["198.51.100.1"], trusted=[]).address is None


def test_a_flood_of_refused_logins_gives_a_few_log_lines_and_a_number(caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> None:
        refused = RefusedLoginLog(lines=5, interval_s=0.05)
        for number in range(100):
            refused.write(logging.WARNING, "refused %d", number)
        await asyncio.sleep(0.08)
        refused.write(logging.WARNING, "the flood goes on")
        refused.close()

    asyncio.run(scenario())
    lines = [record.getMessage() for record in caplog.records]
    assert lines[:5] == [f"refused {number}" for number in range(5)]
    assert [line.split(" ")[1] for line in lines[5:]] == ["95", "1"]
