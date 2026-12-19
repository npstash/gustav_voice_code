"""The login endpoint of livekit_bot: ``POST /v1/login`` gives a token for the room of a user.

It checks the user with the user store. It counts the failed logins of each network address and of each user
ID: it blocks an address after too many, and it limits a user ID to its known addresses after too many. It
never writes a password or a token to the log. The endpoint is public: the memory of the counts and the log
lines of refused logins have a limit.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from aiohttp import web
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject

from . import messages
from .addresses import FORWARDED_FOR, Network, client_address
from .sdk import RoomError
from .tokens import TokenMaker, room_of
from .users import User, UserStore, UserStoreError, is_user_id

log = logs.get("watchdog")

LOGIN_PATH = "/v1/login"
LOGIN_BODY_MAX = 4 * 1024          # LOGIN_BODY_MAX
LOGIN_WINDOW_S = 30 * 60.0         # LOGIN_WINDOW: the time in which the failed logins count
LOGIN_USER_ATTEMPTS_MAX = 20       # LOGIN_USER_ATTEMPTS_MAX: the failed logins of one user ID from all addresses
LOGIN_KNOWN_ADDRESSES_MAX = 20     # LOGIN_KNOWN_ADDRESSES_MAX: the most known addresses of one user ID
LOGIN_TRACKED_MAX = 100000         # LOGIN_TRACKED_MAX: the most addresses, and the most user IDs, with a count
LOGIN_LOG_LINES = 5                # LOGIN_LOG_LINES: the lines of refused logins in LOGIN_LOG_INTERVAL
LOGIN_LOG_INTERVAL_S = 60.0        # LOGIN_LOG_INTERVAL: then one line gives the number of the other ones
LOGIN_BODY_TIMEOUT_S = 5.0         # LOGIN_BODY_TIMEOUT: the longest time to get the body of a login
LOGIN_IDLE_TIMEOUT_S = 15.0        # LOGIN_IDLE_TIMEOUT: a connection with no complete request closes after it
LOGIN_LINGER_S = 1.0               # then the connection of a body that is not complete closes after this time
LOGIN_LISTEN_RETRY_S = 30.0        # LOGIN_LISTEN_RETRY: the interval of the tries to open an address
NO_USER = "an unknown user ID"     # the log never gets a user ID that the user store does not have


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
    """What a failed login started: the block of its address, the limit of its user ID."""
    address: bool
    user: bool


class LoginLimit:
    """The limit of the failed logins. All in memory.

    An address with ``attempts_max`` failed logins in ``window_s`` is blocked for ``block_s``: each login from
    it is refused. A user ID with ``user_attempts_max`` failed logins from all addresses in ``window_s`` is
    limited for ``block_s``: its logins are refused from each address that had no login of this user ID that
    succeeded. A login that succeeds changes no count: thus a user cannot clear the count of an address for
    the guesses of another user ID.

    A login with the address None has no known client address: the block and the count of an address do not
    apply to it, and it makes no known address. Else a proxy that the configuration does not name gives all
    clients one address, and the failed logins of one client block each client.

    The addresses and the user IDs each have at most ``tracked_max`` entries. ``known`` names a user ID that
    exists: its entry stays when the memory is full.
    """

    def __init__(self, attempts_max: int, block_s: float, *, user_attempts_max: int = LOGIN_USER_ATTEMPTS_MAX,
                 window_s: float = LOGIN_WINDOW_S, clock: Callable[[], float] = time.monotonic,
                 tracked_max: int = LOGIN_TRACKED_MAX, known_addresses_max: int = LOGIN_KNOWN_ADDRESSES_MAX,
                 known: Callable[[str], bool] = lambda user: False):
        self._clock = clock
        self._known_addresses_max = known_addresses_max
        self._addresses = _Counts(attempts_max=attempts_max, block_s=block_s, window_s=window_s,
                                  tracked_max=tracked_max, kept=lambda address: False)
        self._users = _Counts(attempts_max=user_attempts_max, block_s=block_s, window_s=window_s,
                              tracked_max=tracked_max, kept=known)
        # The addresses with a login that succeeded, for each user ID; the address of the last login is last.
        self._known_addresses: dict[str, OrderedDict[str, None]] = {}

    @property
    def tracked_addresses(self) -> int:
        """The number of the addresses with a count or a block."""
        return self._addresses.tracked

    @property
    def tracked_users(self) -> int:
        """The number of the user IDs with a count or a limit."""
        return self._users.tracked

    def refused_s(self, user: str, address: str | None) -> float:
        """The seconds in which a login of a user ID from an address is refused; 0 when it is not refused."""
        now = self._clock()
        address_s = self._addresses.blocked_s(key=address, now=now) if address is not None else 0.0
        if address in self._known_addresses.get(user, ()):
            return address_s
        return max(address_s, self._users.blocked_s(key=user, now=now))

    def failed(self, user: str, address: str | None) -> LimitStart:
        """Count a failed login. Return what it starts."""
        now = self._clock()
        return LimitStart(address=address is not None and self._addresses.failed(key=address, now=now),
                          user=self._users.failed(key=user, now=now))

    def succeeded(self, user: str, address: str | None) -> None:
        """A login succeeded: the address is a known address of the user ID."""
        if address is None:
            return
        known = self._known_addresses.setdefault(user, OrderedDict())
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
            log.warning("Login endpoint: %d more refused logins in the last %.0f s", other, self._interval_s)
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


class _ServerLogger(logging.Logger):
    """The logger of the HTTP server. The text and the traceback of its errors can hold a part of a request: the
    log gets only the class and the place of an error, counted as a refused login."""

    def __init__(self, refused: RefusedLoginLog):
        super().__init__(name="login_endpoint", level=logging.WARNING)
        self._refused = refused

    def handle(self, record: logging.LogRecord) -> None:
        error = record.exc_info[1] if record.exc_info else None
        if error is None:
            self._refused.write(logging.WARNING, "Login endpoint: the HTTP server gave a message")
            return
        trace = error.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        place = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}" if trace is not None else "unknown"
        self._refused.write(logging.WARNING, "Login endpoint: a request failed: %s at %s", type(error).__name__, place)


def _answer(status: int, body: JsonObject, headers: dict[str, str] | None = None) -> web.Response:
    return web.json_response(body, status=status, headers=headers)


class LoginEndpoint:
    """The HTTP endpoint. ``join(user)`` makes livekit_bot a participant of the room of the user; it raises
    RoomError when that is not possible."""

    def __init__(self, users: UserStore, tokens: TokenMaker, limit: LoginLimit, public_url: str,
                 join: Callable[[User], Awaitable[None]], *, trusted_proxies: Sequence[Network] = (),
                 body_timeout_s: float = LOGIN_BODY_TIMEOUT_S, idle_timeout_s: float = LOGIN_IDLE_TIMEOUT_S,
                 listen_retry_s: float = LOGIN_LISTEN_RETRY_S, refused: RefusedLoginLog | None = None):
        self._trusted = list(trusted_proxies)
        self._body_timeout_s = body_timeout_s
        self._idle_timeout_s = idle_timeout_s
        self._listen_retry_s = listen_retry_s
        self._refused = refused if refused is not None else RefusedLoginLog()
        self._retry: asyncio.Task[None] | None = None
        self._users = users
        self._tokens = tokens
        self._limit = limit
        self._public_url = public_url
        self._join = join
        self._runner: web.AppRunner | None = None

    def app(self) -> web.Application:
        app = web.Application(client_max_size=LOGIN_BODY_MAX)
        app.router.add_post(LOGIN_PATH, self.handle)
        return app

    async def start(self, addresses: list[str], port: int, *, needed: bool = False) -> None:
        """Listen on each address. An address that is not available gives an ERROR; the endpoint tries it again
        every LOGIN_LISTEN_RETRY. The process goes on: the other front ends do not need the login.

        ``needed``: no other front end runs. Then OSError comes when no address is available.
        """
        self._runner = web.AppRunner(self.app(), access_log=None, lingering_time=LOGIN_LINGER_S,
                                     keepalive_timeout=self._idle_timeout_s,
                                     logger=_ServerLogger(refused=self._refused))
        await self._runner.setup()
        if self._trusted:
            log.info("Login endpoint: %s of the proxies %s gives the address of a login", FORWARDED_FOR,
                     ", ".join(str(network) for network in self._trusted))
        else:
            log.info("Login endpoint: no trusted proxy; the sender of each connection is the address of its login")
        errors: dict[str, str] = {}
        closed = await self._open(runner=self._runner, addresses=addresses, port=port, errors=errors)
        if needed and len(closed) == len(addresses):
            raise OSError("the login endpoint listens on no address: " + "; ".join(errors.values()))
        if closed:
            self._retry = asyncio.get_running_loop().create_task(
                self._open_later(runner=self._runner, addresses=closed, port=port, errors=errors))

    async def _open(self, runner: web.AppRunner, addresses: list[str], port: int,
                    errors: dict[str, str]) -> list[str]:
        """Open the addresses. Return the ones that are not available. ``errors``: the last reason of each one;
        the log gets a reason one time."""
        closed: list[str] = []
        for address in addresses:
            try:
                await web.TCPSite(runner, address, port).start()
                log.info("Login endpoint listens on %s:%d", address, port)
            except OSError as exc:
                closed.append(address)
                if errors.get(address) != str(exc):
                    errors[address] = str(exc)
                    log.error("Login endpoint: no listen on %s:%d: %s; the next try comes in %.0f s", address, port,
                              exc, self._listen_retry_s)
        return closed

    async def _open_later(self, runner: web.AppRunner, addresses: list[str], port: int,
                          errors: dict[str, str]) -> None:
        while addresses:
            await asyncio.sleep(self._listen_retry_s)
            addresses = await self._open(runner=runner, addresses=addresses, port=port, errors=errors)

    async def stop(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        self._refused.close()

    def known(self, user: str) -> bool:
        """The user ID exists. An unreadable store gives True: nothing is dropped for it."""
        try:
            return self._users.find(user=user) is not None
        except UserStoreError:
            return True

    def _shown(self, user: str) -> str:
        """The user ID for the log. A person can type a password into the field of the user ID: the log gets
        only a user ID of the user store."""
        try:
            return user if self._users.find(user=user) is not None else NO_USER
        except UserStoreError:
            return NO_USER

    def _address_of(self, request: web.Request) -> str | None:
        """The address that counts for a login; None when the address of the client is not known."""
        found = client_address(peer=request.remote, forwarded=request.headers.getall(FORWARDED_FOR, []),
                               trusted=self._trusted)
        if found.address is None:
            # The sender is a proxy of the host, not a client: its address helps to correct the configuration.
            self._refused.write(logging.WARNING, "Login endpoint: the address of a login is not known: %s. The "
                                "block of an address does not apply to this login", found.problem)
        return found.address

    def _start_lines(self, started: LimitStart, user: str, address: str | None) -> None:
        """The start of a block and of a limit. The line of a user that exists always comes; the others count
        as refused."""
        if started.address:
            self._refused.write(logging.WARNING, "Logins from %s are blocked: too many failed logins", address)
        if started.user:
            text = "Login of %s is limited to its known addresses: too many failed logins"
            shown = self._shown(user=user)
            if shown == user:
                log.warning(text, user)
            else:
                self._refused.write(logging.WARNING, text, shown)

    async def handle(self, request: web.Request) -> web.Response:
        try:
            async with asyncio.timeout(self._body_timeout_s):
                raw = await request.read()
            body = messages.LoginRequest.of(body=messages.parse(text=raw.decode()))
        except TimeoutError:
            answer = _answer(400, messages.login_error("bad_request", "The login is not complete."))
            answer.force_close()
            return answer
        except (web.RequestPayloadError, ConnectionError) as exc:
            self._refused.write(logging.INFO, "Login endpoint: a body is not readable: %s", type(exc).__name__)
            answer = _answer(400, messages.login_error("bad_request", "The login is not readable."))
            answer.force_close()
            return answer
        except web.HTTPRequestEntityTooLarge:
            return _answer(400, messages.login_error("bad_request", "The login is too large."))
        except (messages.MessageError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _answer(400, messages.login_error("bad_request", f"The login is not valid: {exc}"))
        user = body.user
        if not is_user_id(value=user):
            return _answer(400, messages.login_error("bad_request", "The user ID is not valid."))
        address = self._address_of(request=request)
        refused_s = self._limit.refused_s(user=user, address=address)
        if refused_s > 0:
            seconds = math.ceil(refused_s)
            self._refused.write(logging.INFO, "Login of %s refused: blocked for %d s more", self._shown(user=user),
                                seconds)
            return _answer(429, messages.login_error("blocked", "Too many failed logins. Try again later.",
                                                      retry_after_s=seconds), {"Retry-After": str(seconds)})
        try:
            found = self._users.check(user=user, password=body.password)
        except UserStoreError:
            return _answer(503, messages.login_error("unavailable", "The service is not available."))
        if found is None:
            self._refused.write(logging.INFO, "Login of %s failed", self._shown(user=user))
            self._start_lines(started=self._limit.failed(user=user, address=address), user=user, address=address)
            return _answer(401, messages.login_error("invalid_login", "The user ID or the password is wrong."))
        try:
            await self._join(found)
        except RoomError as exc:
            log.warning("Login of %s: no room: %s", user, exc)
            return _answer(503, messages.login_error("unavailable", "The service is not available."))
        self._limit.succeeded(user=user, address=address)
        log.info("Login of %s", user)
        return _answer(200, messages.login_result(
            url=self._public_url, room=room_of(user=user), identity=user, token=self._tokens.app_token(user=user),
            expires_in_s=int(self._tokens.ttl_s)))


__all__ = ["LOGIN_BODY_MAX", "LOGIN_PATH", "LOGIN_TRACKED_MAX", "LOGIN_WINDOW_S", "LimitStart", "LoginEndpoint",
           "LoginLimit", "RefusedLoginLog"]
