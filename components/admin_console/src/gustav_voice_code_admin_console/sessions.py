"""The sessions of the console: the session of the user, the form token, the end times and the notices."""
from __future__ import annotations

import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from aiohttp import web
from gustav_voice_code_voice_client.users import SessionEndedError, Users, UserSession
from gustav_voice_code_web.logins import Logins

FRONT_END = "console"            # the front end ID of a console session
TOKEN_BYTES = 32
IDLE_REASON = "no request for CONSOLE_IDLE"
MAX_REASON = "CONSOLE_SESSION_MAX"


@dataclass(frozen=True)
class Notice:
    """The result of a change, for the next page. ``error``: the change was refused."""
    text: str
    error: bool = False


@dataclass
class ConsoleSession:
    """A session at the console. ``token``: each form carries it, thus no other site can send a form.

    ``administrator``: the user was an administrator at the login. Only such a session can use the administration.
    """
    user: UserSession
    administrator: bool
    ends_at: float
    token: str = field(default_factory=lambda: secrets.token_urlsafe(TOKEN_BYTES), repr=False)
    notices: list[Notice] = field(default_factory=list)

    def is_token(self, value: str) -> bool:
        return hmac.compare_digest(self.token.encode(), value.encode(errors="surrogatepass"))

    def take_notices(self) -> list[Notice]:
        """The notices that no page showed yet."""
        taken, self.notices = self.notices, []
        return taken


class ConsoleSessions:
    """The open console sessions. ``idle_s``: CONSOLE_IDLE. ``max_s``: CONSOLE_SESSION_MAX."""

    def __init__(self, users: Users, logins: Logins, *, idle_s: float, max_s: float,
                 clock: Callable[[], float] = time.monotonic):
        self._users = users
        self._logins = logins
        self._idle_s = idle_s
        self._max_s = max_s
        self._clock = clock
        self._sessions: dict[str, ConsoleSession] = {}

    async def login(self, request: web.Request, username: str, password: str) -> ConsoleSession:
        """Log in a user through the login path of the web server. Raises as ``Logins.login``."""
        user = await self._logins.login(request=request, front_end=FRONT_END, username=username, password=password)
        made = self._sessions[user.id] = ConsoleSession(
            user=user, administrator=self._users.is_administrator(user_id=user.user_id),
            ends_at=self._clock() + self._max_s)
        user.on_end(lambda reason: self._drop(session_id=user.id))
        self._touch(session=made)
        return made

    def _drop(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def _touch(self, session: ConsoleSession) -> None:
        left_s = session.ends_at - self._clock()
        if left_s <= self._idle_s:
            session.user.end_after(max(0.0, left_s), MAX_REASON)
        else:
            session.user.end_after(self._idle_s, IDLE_REASON)

    def find(self, session_id: str) -> ConsoleSession | None:
        """The session of an ID, for one request: its idle time starts again. None: no session, or the user of a
        session of an administrator is no administrator any more."""
        found = self._sessions.get(session_id)
        if found is None:
            return None
        try:
            self._users.session(session_id=session_id, front_end=FRONT_END)
        except SessionEndedError:
            return None
        if found.administrator and not self._users.is_administrator(user_id=found.user.user_id):
            self._users.logout(session=found.user, reason="the user is no administrator any more")
            return None
        self._touch(session=found)
        return found

    def logout(self, session: ConsoleSession) -> None:
        self._users.logout(session=session.user)


__all__ = ["ConsoleSession", "ConsoleSessions", "FRONT_END", "Notice"]
