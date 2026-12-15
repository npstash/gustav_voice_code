"""The login endpoint of livekit_bot: ``POST /v1/login`` gives a token for the room of a user.

It checks the user with the user store, counts the failed logins of each user ID and blocks a user ID after
too many. It never writes a password or a token to the log.
"""
from __future__ import annotations

import json
import math
import time
from collections import deque
from collections.abc import Awaitable, Callable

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


class LoginLimit:
    """The failed logins of each user ID in a sliding time, and the blocks. All in memory."""

    def __init__(self, attempts_max: int, block_s: float, window_s: float = LOGIN_WINDOW_S,
                 clock: Callable[[], float] = time.monotonic):
        self._attempts_max = attempts_max
        self._block_s = block_s
        self._window_s = window_s
        self._clock = clock
        self._failed: dict[str, deque[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def blocked_s(self, user: str) -> float:
        """The seconds until the end of the block of a user ID; 0 when it is not blocked."""
        until = self._blocked_until.get(user)
        if until is None:
            return 0.0
        left = until - self._clock()
        if left <= 0:
            del self._blocked_until[user]
            return 0.0
        return left

    def failed(self, user: str) -> bool:
        """Count a failed login. Return True when it starts a block."""
        now = self._clock()
        times = self._failed.setdefault(user, deque())
        times.append(now)
        while times and times[0] <= now - self._window_s:
            times.popleft()
        if len(times) < self._attempts_max:
            return False
        del self._failed[user]
        self._blocked_until[user] = now + self._block_s
        return True

    def succeeded(self, user: str) -> None:
        """A login succeeded: the count of the user ID starts again at 0."""
        self._failed.pop(user, None)


def _answer(status: int, body: JsonObject, headers: dict[str, str] | None = None) -> web.Response:
    return web.json_response(body, status=status, headers=headers)


class LoginEndpoint:
    """The HTTP endpoint. ``join(user)`` makes livekit_bot a participant of the room of the user; it raises
    RoomError when that is not possible."""

    def __init__(self, users: UserStore, tokens: TokenMaker, limit: LoginLimit, public_url: str,
                 join: Callable[[User], Awaitable[None]]):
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

    async def start(self, addresses: list[str], port: int) -> None:
        """Listen on each address. An address that is not available gives a WARNING; no address raises OSError."""
        self._runner = web.AppRunner(self.app(), access_log=None)
        await self._runner.setup()
        failures: list[str] = []
        for address in addresses:
            try:
                await web.TCPSite(self._runner, address, port).start()
                log.info("Login endpoint listens on %s:%d", address, port)
            except OSError as exc:
                failures.append(f"{address}:{port}: {exc}")
                log.warning("Login endpoint: no listen on %s:%d: %s", address, port, exc)
        if len(failures) == len(addresses):
            raise OSError("the login endpoint listens on no address: " + "; ".join(failures))

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def handle(self, request: web.Request) -> web.Response:
        try:
            raw = await request.read()
            body = messages.LoginRequest.of(body=messages.parse(text=raw.decode()))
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
            log.info("Login of %s refused: blocked for %d s more", user, seconds)
            return _answer(429, messages.login_error("blocked", "Too many failed logins. Try again later.",
                                                      retry_after_s=seconds), {"Retry-After": str(seconds)})
        try:
            found = self._users.check(user=user, password=body.password)
        except UserStoreError:
            return _answer(503, messages.login_error("unavailable", "The service is not available."))
        if found is None:
            log.info("Login of %s failed", user)
            if self._limit.failed(user=user):
                log.warning("Login of %s is blocked: too many failed logins", user)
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


__all__ = ["LOGIN_BODY_MAX", "LOGIN_PATH", "LOGIN_WINDOW_S", "LoginEndpoint", "LoginLimit"]
