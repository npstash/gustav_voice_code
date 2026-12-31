"""The login endpoint of livekit_bot: ``POST /v1/login`` gives a session ID and a token for the room of a user.

It is a route of the web server of the process. The login path of the web server applies the limit of the failed
logins; ``Users`` checks the account and the password. The endpoint
never writes a password, a session ID or a token to the log.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiohttp import web
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.accounts import is_username
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.users import (LoginBlockedError, LoginRefusedError, LoginUnavailableError, Users)
from gustav_voice_code_web.logins import Logins
from gustav_voice_code_web.server import BodyRefusedError, WebServer, read_body

from . import messages
from .connection import FRONT_END
from .sdk import RoomError
from .tokens import TokenMaker, room_of

log = logs.get("watchdog")

LOGIN_PATH = "/v1/login"
LOGIN_BODY_MAX = 4 * 1024          # LOGIN_BODY_MAX
SESSION_START_WAIT_S = 60.0        # SESSION_START_WAIT: a session with no Hello ends after it
NOT_STARTED = "the app sent no Hello"


def _answer(status: int, body: JsonObject, headers: dict[str, str] | None = None) -> web.Response:
    return web.json_response(body, status=status, headers=headers)


def _bad_request(text: str) -> web.Response:
    return _answer(400, messages.login_error("bad_request", text))


class LoginEndpoint:
    """The route of the login. ``join(user_id)`` makes livekit_bot a participant of the room of the user; it raises
    RoomError when that is not possible."""

    def __init__(self, server: WebServer, logins: Logins, users: Users, tokens: TokenMaker, public_url: str,
                 join: Callable[[str], Awaitable[None]], *, session_wait_s: float = SESSION_START_WAIT_S):
        self._logins = logins
        self._users = users
        self._tokens = tokens
        self._public_url = public_url
        self._join = join
        self._session_wait_s = session_wait_s
        server.add_routes([web.post(LOGIN_PATH, self.handle)])

    async def handle(self, request: web.Request) -> web.Response:
        try:
            raw = await read_body(request, size_max=LOGIN_BODY_MAX)
        except BodyRefusedError as exc:
            answer = _bad_request(text=f"The login {exc}.")
            answer.force_close()
            return answer
        try:
            body = messages.LoginRequest.of(body=messages.parse(text=raw.decode()))
        except (messages.MessageError, UnicodeDecodeError) as exc:
            return _bad_request(text=f"The login is not valid: {exc}")
        if not is_username(value=body.username):
            return _bad_request(text="The username is not valid.")
        try:
            session = await self._logins.login(request=request, front_end=FRONT_END, username=body.username,
                                               password=body.password)
        except LoginBlockedError as exc:
            return _answer(429, messages.login_error("blocked", str(exc), retry_after_s=exc.retry_after_s),
                           {"Retry-After": str(exc.retry_after_s)})
        except LoginRefusedError as exc:
            return _answer(401, messages.login_error("invalid_login", str(exc)))
        except LoginUnavailableError as exc:
            return _answer(503, messages.login_error("unavailable", str(exc)))
        try:
            await self._join(session.user_id)
        except RoomError as exc:
            log.warning("Login of %s: no room: %s", body.username, exc)
            self._users.logout(session=session, reason="no room")
            return _answer(503, messages.login_error("unavailable", "The service is not available."))
        except BaseException:
            self._users.logout(session=session, reason="the login did not end")
            raise
        session.end_after(self._session_wait_s, NOT_STARTED)
        return _answer(200, messages.login_result(
            url=self._public_url, room=room_of(user_id=session.user_id), identity=session.user_id,
            token=self._tokens.app_token(user_id=session.user_id), session=session.id,
            expires_in_s=int(self._tokens.ttl_s)))


__all__ = ["LOGIN_BODY_MAX", "LOGIN_PATH", "LoginEndpoint", "SESSION_START_WAIT_S"]
