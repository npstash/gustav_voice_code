"""The login endpoint of livekit_bot: ``POST /v1/login`` gives a token for the room of a user.

It checks the user with the user store, counts the failed logins of each user ID and blocks a user ID after
too many. It never writes a password or a token to the log. The endpoint is public: the memory of the counts
and the log lines of refused logins have a limit.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import Path

from aiohttp import web
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.jsontypes import JsonObject

from . import messages
from .sdk import RoomError
from .tokens import TokenMaker, room_of
from .users import User, UserStore, UserStoreError, is_user_id

log = logs.get("watchdog")

LOGIN_PATH = "/v1/login"
LOGIN_BODY_MAX = 4 * 1024          # LOGIN_BODY_MAX
LOGIN_WINDOW_S = 60.0              # LOGIN_WINDOW: the time in which the failed logins count
LOGIN_TRACKED_MAX = 100000         # LOGIN_TRACKED_MAX: the most user IDs with a count or a block
LOGIN_LOG_LINES = 5                # LOGIN_LOG_LINES: the lines of refused logins in LOGIN_LOG_INTERVAL
LOGIN_LOG_INTERVAL_S = 60.0        # LOGIN_LOG_INTERVAL: then one line gives the number of the other ones
LOGIN_BODY_TIMEOUT_S = 5.0         # LOGIN_BODY_TIMEOUT: the longest time to get the body of a login
LOGIN_LINGER_S = 1.0               # then the connection of a body that is not complete closes after this time
LOGIN_LISTEN_RETRY_S = 30.0        # LOGIN_LISTEN_RETRY: the interval of the tries to open an address


class LoginLimit:
    """The failed logins of each user ID in a sliding time, and the blocks. All in memory.

    It holds at most ``tracked_max`` user IDs. When it is full, the oldest count goes, then the oldest block;
    the entry of a user ID that exists (``known``) stays.
    """

    def __init__(self, attempts_max: int, block_s: float, window_s: float = LOGIN_WINDOW_S,
                 clock: Callable[[], float] = time.monotonic, *, tracked_max: int = LOGIN_TRACKED_MAX,
                 known: Callable[[str], bool] = lambda user: False):
        self._attempts_max = attempts_max
        self._block_s = block_s
        self._window_s = window_s
        self._clock = clock
        self._tracked_max = tracked_max
        self._known = known
        # Both are in the order of their time: the first entry ends first.
        self._failed: OrderedDict[str, list[float]] = OrderedDict()
        self._blocked_until: OrderedDict[str, float] = OrderedDict()

    @property
    def tracked(self) -> int:
        """The number of the user IDs with a count or a block."""
        return len(self._failed) + len(self._blocked_until)

    def _drop_expired(self, now: float) -> None:
        while self._blocked_until and next(iter(self._blocked_until.values())) <= now:
            self._blocked_until.popitem(last=False)
        while self._failed and next(iter(self._failed.values()))[-1] <= now - self._window_s:
            self._failed.popitem(last=False)

    def _make_room(self) -> None:
        """Drop the oldest entry of a user ID that does not exist, when the limit is full."""
        if self.tracked < self._tracked_max:
            return
        for entries in (self._failed, self._blocked_until):
            oldest = next((user for user in entries if not self._known(user)), None)
            if oldest is not None:
                del entries[oldest]
                return

    def blocked_s(self, user: str) -> float:
        """The seconds until the end of the block of a user ID; 0 when it is not blocked."""
        now = self._clock()
        self._drop_expired(now=now)
        until = self._blocked_until.get(user)
        return until - now if until is not None else 0.0

    def failed(self, user: str) -> bool:
        """Count a failed login. Return True when it starts a block."""
        now = self._clock()
        self._drop_expired(now=now)
        if user not in self._failed:
            self._make_room()
        times = self._failed.setdefault(user, [])
        self._failed.move_to_end(user)
        times.append(now)
        while times and times[0] <= now - self._window_s:
            times.pop(0)
        if len(times) < self._attempts_max:
            return False
        del self._failed[user]
        self._blocked_until[user] = now + self._block_s
        self._blocked_until.move_to_end(user)
        return True

    def succeeded(self, user: str) -> None:
        """A login succeeded: the count of the user ID starts again at 0."""
        self._failed.pop(user, None)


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
                 join: Callable[[User], Awaitable[None]], *, body_timeout_s: float = LOGIN_BODY_TIMEOUT_S,
                 listen_retry_s: float = LOGIN_LISTEN_RETRY_S, refused: RefusedLoginLog | None = None):
        self._body_timeout_s = body_timeout_s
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
                                     logger=_ServerLogger(refused=self._refused))
        await self._runner.setup()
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

    def _block_line(self, user: str) -> None:
        """The start of a block. The line of a user that exists always comes; the others count as refused."""
        text = "Login of %s is blocked: too many failed logins"
        if self.known(user=user):
            log.warning(text, user)
        else:
            self._refused.write(logging.WARNING, text, user)

    def known(self, user: str) -> bool:
        """The user ID exists. An unreadable store gives True: nothing is dropped for it."""
        try:
            return self._users.find(user=user) is not None
        except UserStoreError:
            return True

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
        blocked_s = self._limit.blocked_s(user=user)
        if blocked_s > 0:
            seconds = math.ceil(blocked_s)
            self._refused.write(logging.INFO, "Login of %s refused: blocked for %d s more", user, seconds)
            return _answer(429, messages.login_error("blocked", "Too many failed logins. Try again later.",
                                                      retry_after_s=seconds), {"Retry-After": str(seconds)})
        try:
            found = self._users.check(user=user, password=body.password)
        except UserStoreError:
            return _answer(503, messages.login_error("unavailable", "The service is not available."))
        if found is None:
            self._refused.write(logging.INFO, "Login of %s failed", user)
            if self._limit.failed(user=user):
                self._block_line(user=user)
            return _answer(401, messages.login_error("invalid_login", "The user ID or the password is wrong."))
        try:
            await self._join(found)
        except RoomError as exc:
            log.warning("Login of %s: no room: %s", user, exc)
            return _answer(503, messages.login_error("unavailable", "The service is not available."))
        self._limit.succeeded(user=user)
        log.info("Login of %s", user)
        return _answer(200, messages.login_result(
            url=self._public_url, room=room_of(user=user), identity=user, token=self._tokens.app_token(user=user),
            expires_in_s=int(self._tokens.ttl_s)))


__all__ = ["LOGIN_BODY_MAX", "LOGIN_PATH", "LOGIN_TRACKED_MAX", "LOGIN_WINDOW_S", "LoginEndpoint", "LoginLimit",
           "RefusedLoginLog"]
