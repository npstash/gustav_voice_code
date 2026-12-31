"""The login path of the web server: the limit of the failed logins around the password check of the service.

The login page of the app and the login of the console come through it. The service checks the account and the
password; this path finds the address of the client, refuses a blocked login, counts each failed check and limits the
logins that wait.
"""
from __future__ import annotations

import asyncio
import logging
import math

from aiohttp import web

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.users import (LoginBlockedError, LoginUnavailableError, UserSession, Users,
                                                  WrongPasswordError)
from gustav_voice_code_web.login_limit import LoginLimit, RefusedLoginLog
from gustav_voice_code_web.server import WebServer

log = logs.get("watchdog")

NOBODY = "an unknown username"     # the log never gets a username that no account has
LOGIN_QUEUE_MAX = 50               # LOGIN_QUEUE_MAX: the most logins that wait for the check of their password


class Logins:
    """The login path. ``server`` gives the address of a client; ``users`` checks the account and the password."""

    def __init__(self, server: WebServer, users: Users, limit: LoginLimit, refused: RefusedLoginLog, *,
                 queue_max: int = LOGIN_QUEUE_MAX):
        self._server = server
        self._users = users
        self._limit = limit
        self._refused = refused
        self._queue_max = queue_max
        # One login at a time: the failed logins of a flood count before the next check.
        self._lock = asyncio.Lock()
        self._waiting = 0

    def _shown(self, username: str) -> str:
        """The username for the log. A person can type a password into the field of the username."""
        return username if self._users.known(username=username) else NOBODY

    def _refuse(self, username: str, address: str | None) -> None:
        refused_s = self._limit.refused_s(username=username, address=address)
        if refused_s > 0:
            seconds = math.ceil(refused_s)
            self._refused.write(logging.INFO, "Login of %s refused: blocked for %d s more",
                                self._shown(username=username), seconds)
            raise LoginBlockedError(retry_after_s=seconds)

    def _count(self, username: str, address: str | None) -> None:
        shown = self._shown(username=username)
        self._refused.write(logging.INFO, "Login of %s failed", shown)
        started = self._limit.failed(username=username, address=address)
        if started.address:
            self._refused.write(logging.WARNING, "Logins from %s are blocked: too many failed logins", address)
        if started.user:
            text = "Login of %s is limited to its known addresses: too many failed logins"
            if shown == username:
                log.warning(text, username)        # the line of a user that exists always comes
            else:
                self._refused.write(logging.WARNING, text, shown)

    async def login(self, request: web.Request, *, front_end: str, username: str, password: str,
                    administrator: bool = False) -> UserSession:
        """Log in a user with a password, from the client of a request. Raise as ``login_from``."""
        return await self.login_from(address=self._server.address_of(request=request), front_end=front_end,
                                     username=username, password=password, administrator=administrator)

    async def login_from(self, address: str | None, *, front_end: str, username: str, password: str,
                         administrator: bool = False) -> UserSession:
        """Log in a user with a password, from ``address``; None: the address of the client is not known. Raise
        LoginRefusedError, LoginBlockedError or LoginUnavailableError."""
        self._refuse(username=username, address=address)
        if self._waiting >= self._queue_max:
            self._refused.write(logging.WARNING, "Login refused: %d logins wait", self._waiting)
            raise LoginUnavailableError("Too many logins wait. Try again later.")
        self._waiting += 1
        try:
            async with self._lock:
                self._refuse(username=username, address=address)    # the logins before it can have started a block
                try:
                    session = await self._users.login(front_end=front_end, username=username, password=password,
                                                      administrator=administrator)
                except WrongPasswordError:
                    self._count(username=username, address=address)
                    raise
        finally:
            self._waiting -= 1
        self._limit.succeeded(username=username, address=address)
        return session

    # --- the check of the current password at a change of the own password --------------------------------------

    def refuse_blocked(self, username: str) -> None:
        self._refuse(username=username, address=None)

    def count_failed(self, username: str) -> None:
        self._count(username=username, address=None)


__all__ = ["LOGIN_QUEUE_MAX", "Logins"]
