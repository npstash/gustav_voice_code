"""The limit of the failed logins of the app and of the console, and the log lines of the refused ones.

All counts are in memory. The logins are public: the memory of the counts and the number of the log lines have a
limit.
"""
from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from gustav_voice_code_voice_client import logs

log = logs.get("watchdog")

LOGIN_WINDOW_S = 30 * 60.0         # LOGIN_WINDOW: the time in which the failed logins count
LOGIN_USER_ATTEMPTS_MAX = 20       # LOGIN_USER_ATTEMPTS_MAX: the failed logins of one username from all addresses
LOGIN_KNOWN_ADDRESSES_MAX = 20     # LOGIN_KNOWN_ADDRESSES_MAX: the most known addresses of one username
LOGIN_TRACKED_MAX = 100000         # LOGIN_TRACKED_MAX: the most addresses, and the most usernames, with a count
LOGIN_LOG_LINES = 5                # LOGIN_LOG_LINES: the lines of refused logins in LOGIN_LOG_INTERVAL
LOGIN_LOG_INTERVAL_S = 60.0        # LOGIN_LOG_INTERVAL: then one line gives the number of the other ones


class _Counts:
    """The failed logins of each key in a sliding time, and the blocks of the keys. All in memory.

    It holds at most ``tracked_max`` keys. When it is full, the oldest count goes, then the oldest block;
    the entry of a key that ``kept`` names stays.
    """

    def __init__(self, attempts_max: int, block_s: float, window_s: float, tracked_max: int,
                 kept: Callable[[str], bool]):
        self._attempts_max = attempts_max
        self._block_s = block_s
        self._window_s = window_s
        self._tracked_max = tracked_max
        self._kept = kept
        # Both are in the order of their time: the first entry ends first.
        self._failed: OrderedDict[str, list[float]] = OrderedDict()
        self._blocked_until: OrderedDict[str, float] = OrderedDict()

    @property
    def tracked(self) -> int:
        return len(self._failed) + len(self._blocked_until)

    def _drop_expired(self, now: float) -> None:
        while self._blocked_until and next(iter(self._blocked_until.values())) <= now:
            self._blocked_until.popitem(last=False)
        while self._failed and next(iter(self._failed.values()))[-1] <= now - self._window_s:
            self._failed.popitem(last=False)

    def _make_room(self) -> None:
        if self.tracked < self._tracked_max:
            return
        for entries in (self._failed, self._blocked_until):
            oldest = next((key for key in entries if not self._kept(key)), None)
            if oldest is not None:
                del entries[oldest]
                return

    def blocked_s(self, key: str, now: float) -> float:
        """The seconds until the end of the block of a key; 0 when it is not blocked."""
        self._drop_expired(now=now)
        until = self._blocked_until.get(key)
        return until - now if until is not None else 0.0

    def failed(self, key: str, now: float) -> bool:
        """Count a failed login. Return True when it starts a block. A blocked key gets no count."""
        self._drop_expired(now=now)
        if key in self._blocked_until:
            return False
        if key not in self._failed:
            self._make_room()
        times = self._failed.setdefault(key, [])
        self._failed.move_to_end(key)
        times.append(now)
        while times and times[0] <= now - self._window_s:
            times.pop(0)
        if len(times) < self._attempts_max:
            return False
        del self._failed[key]
        self._blocked_until[key] = now + self._block_s
        return True


@dataclass(frozen=True)
class LimitStart:
    """What a failed login started: the block of its address, the limit of its username."""
    address: bool
    user: bool


class LoginLimit:
    """The limit of the failed logins. All in memory.

    An address with ``attempts_max`` failed logins in ``window_s`` is blocked for ``block_s``: each login from
    it is refused. A username with ``user_attempts_max`` failed logins from all addresses in ``window_s`` is
    limited for ``block_s``: its logins are refused from each address that had no login of this username that
    succeeded. A login that succeeds changes no count: thus a user cannot clear the count of an address for
    the guesses of another username.

    A login with the address None has no known client address: the block and the count of an address do not
    apply to it, and it makes no known address. Else a proxy that the configuration does not name gives all
    clients one address, and the failed logins of one client block each client.

    The addresses and the usernames each have at most ``tracked_max`` entries. ``known`` names a username that
    exists: its entry stays when the memory is full.
    """

    def __init__(self, attempts_max: int, block_s: float, *, user_attempts_max: int = LOGIN_USER_ATTEMPTS_MAX,
                 window_s: float = LOGIN_WINDOW_S, clock: Callable[[], float] = time.monotonic,
                 tracked_max: int = LOGIN_TRACKED_MAX, known_addresses_max: int = LOGIN_KNOWN_ADDRESSES_MAX,
                 known: Callable[[str], bool] = lambda username: False):
        self._clock = clock
        self._known_addresses_max = known_addresses_max
        self._addresses = _Counts(attempts_max=attempts_max, block_s=block_s, window_s=window_s,
                                  tracked_max=tracked_max, kept=lambda address: False)
        self._users = _Counts(attempts_max=user_attempts_max, block_s=block_s, window_s=window_s,
                              tracked_max=tracked_max, kept=known)
        # The addresses with a login that succeeded, for each username; the address of the last login is last.
        self._known_addresses: dict[str, OrderedDict[str, None]] = {}

    @property
    def tracked_addresses(self) -> int:
        """The number of the addresses with a count or a block."""
        return self._addresses.tracked

    @property
    def tracked_users(self) -> int:
        """The number of the usernames with a count or a limit."""
        return self._users.tracked

    def refused_s(self, username: str, address: str | None) -> float:
        """The seconds in which a login of a username from an address is refused; 0 when it is not refused."""
        now = self._clock()
        address_s = self._addresses.blocked_s(key=address, now=now) if address is not None else 0.0
        if address in self._known_addresses.get(username, ()):
            return address_s
        return max(address_s, self._users.blocked_s(key=username, now=now))

    def failed(self, username: str, address: str | None) -> LimitStart:
        """Count a failed login. Return what it starts."""
        now = self._clock()
        return LimitStart(address=address is not None and self._addresses.failed(key=address, now=now),
                          user=self._users.failed(key=username, now=now))

    def succeeded(self, username: str, address: str | None) -> None:
        """A login succeeded: the address is a known address of the username."""
        if address is None:
            return
        known = self._known_addresses.setdefault(username, OrderedDict())
        known[address] = None
        known.move_to_end(address)
        while len(known) > self._known_addresses_max:
            known.popitem(last=False)


class RefusedLoginLog:
    """The log lines of refused logins: the first lines of an interval, then one line with the number of the
    other ones. A flood of logins must not push the useful lines out of the log."""

    def __init__(self, lines: int = LOGIN_LOG_LINES, interval_s: float = LOGIN_LOG_INTERVAL_S):
        self._lines = lines
        self._interval_s = interval_s
        self._written = 0
        self._other = 0
        self._timer: asyncio.TimerHandle | None = None

    def write(self, level: int, text: str, *args: object) -> None:
        if self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(self._interval_s, self._end_interval)
        if self._written < self._lines:
            self._written += 1
            log.log(level, text, *args)
        else:
            self._other += 1

    def _end_interval(self) -> None:
        self._timer = None
        other, self._written, self._other = self._other, 0, 0
        if other:
            log.warning("Logins: %d more refused logins in the last %.0f s", other, self._interval_s)
            # The flood goes on: the next interval starts with no free line.
            self._written = self._lines
            self._timer = asyncio.get_running_loop().call_later(self._interval_s, self._end_interval)

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._end_interval()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


__all__ = ["LOGIN_TRACKED_MAX", "LOGIN_WINDOW_S", "LimitStart", "LoginLimit", "RefusedLoginLog"]
