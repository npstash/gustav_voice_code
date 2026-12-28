"""The users of the voice client: the logins, the sessions, the passwords and the administration of the accounts.

The accounts and the user settings are in memory, and each change goes to the database first. A session is only in
memory: it ends with the process. While the database does not answer, each login and each change is refused, and the
open sessions go on.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.accounts import ADMIN, USERNAME_HINT, Account, AccountStore, is_username
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.login_limit import LoginLimit, RefusedLoginLog
from gustav_voice_code_voice_client.passwords import PASSWORD_LENGTH_MAX, Hasher, PasswordPolicy

log = logs.get("watchdog")

NOBODY = "an unknown username"     # the log never gets a username that no account has
SESSION_BYTES = 32
LOGIN_QUEUE_MAX = 50               # LOGIN_QUEUE_MAX: the most logins that wait for the check of their password
DELETION_RETRY_S = 60.0            # USER_DELETION_RETRY: the interval of the tries to end a deletion


class LoginRefusedError(Exception):
    """The username or the password is wrong, or the account does not permit this login."""


class LoginBlockedError(Exception):
    """Too many failed logins. ``retry_after_s``: the seconds until the end of the block."""

    def __init__(self, retry_after_s: int):
        super().__init__("Too many failed logins. Try again later.")
        self.retry_after_s = retry_after_s


class LoginUnavailableError(Exception):
    """The login cannot be checked now: the database does not answer, or too many logins wait."""


class SessionEndedError(Exception):
    """The session ID is not valid, or its session ended."""


class AccountChangeRefusedError(Exception):
    """A change of an account that is not permitted."""


class DeletionWaitsError(Exception):
    """A part of the deletion of a user is not possible now. The deletion tries again later."""


class UserSession:
    """A session of one user at one front end. ``id`` is secret: who has it acts as the user."""

    def __init__(self, front_end: str, user_id: str, end: Callable[[UserSession, str], None]):
        self.id = secrets.token_urlsafe(SESSION_BYTES)
        self.front_end = front_end
        self.user_id = user_id
        self.ended = False
        self._end = end
        self._timer: asyncio.TimerHandle | None = None
        self._listeners: list[Callable[[str], None]] = []

    def __repr__(self) -> str:
        return f"UserSession({self.front_end}, {self.user_id})"

    def on_end(self, listener: Callable[[str], None]) -> None:
        """Call ``listener(reason)`` when the session ends."""
        self._listeners.append(listener)

    def end_after(self, seconds: float, reason: str) -> None:
        """End the session after this time. A new call and ``keep`` replace the time."""
        self.keep()
        if not self.ended:
            self._timer = asyncio.get_running_loop().call_later(seconds, self._end, self, reason)

    def keep(self) -> None:
        """The session has no end time."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def finish(self, reason: str) -> None:
        """The session ended: tell the listeners. ``Users`` calls it one time."""
        self.keep()
        self.ended = True
        for listener in self._listeners:
            listener(reason)
        self._listeners.clear()


class Users:
    """The accounts and the sessions.

    ``policy()`` gives the present password policy. ``release(user_id)`` removes the data of a user outside the
    database, e.g. its recordings and its data at the agents; it raises DeletionWaitsError when this is not possible
    now. ``passwordless``: the front ends that can log in a user with the Discord flag without a password.
    """

    def __init__(self, store: AccountStore, *, policy: Callable[[], PasswordPolicy], limit: LoginLimit,
                 release: Callable[[str], Awaitable[None]], refused: RefusedLoginLog,
                 passwordless: frozenset[str] = frozenset(), deletion_retry_s: float = DELETION_RETRY_S):
        self._store = store
        self._policy = policy
        self._limit = limit
        self._release = release
        self._refused = refused
        self._passwordless = passwordless
        self._deletion_retry_s = deletion_retry_s
        self._hasher = Hasher()
        # A login and a change of an account run one at a time: a login never opens a session with the state of the
        # account before a change, and the failed logins of a flood count before the next check.
        self._lock = asyncio.Lock()
        self._waiting = 0
        self._accounts: dict[str, Account] = {}              # by user ID
        self._settings: dict[str, dict[str, str]] = {}       # by user ID
        self._sessions: dict[str, UserSession] = {}          # by session ID
        self._deletion_wanted = asyncio.Event()
        self._deletions: asyncio.Task[None] | None = None

    # --- lifecycle -----------------------------------------------------------------------

    async def start(self, admin_password: str) -> None:
        """Read the accounts. Make the account ``admin``, or give it a changed password of the deployment."""
        self._accounts = {account.user_id: account for account in await self._store.accounts()}
        self._settings = await self._store.settings()
        await self._deploy_admin(password=admin_password)
        self._deletion_wanted.set()
        self._deletions = asyncio.get_running_loop().create_task(self._delete_loop())

    async def close(self) -> None:
        if self._deletions is not None:
            self._deletions.cancel()
            self._deletions = None
        for session in list(self._sessions.values()):
            self._end_session(session=session, reason="the service stops")

    async def _deploy_admin(self, password: str) -> None:
        if not password:
            raise AccountChangeRefusedError(f"the deployment gives no password of the account {ADMIN}")
        admin = self._by_name(username=ADMIN)
        deployed = await self._store.deployed_hash()
        if admin is not None and deployed is not None and await self._hasher.agrees(password=password, stored=deployed):
            return
        password_hash = await self._hasher.make(password=password)
        if admin is None:
            admin = await self._store.add(username=ADMIN, administrator=True, password_hash=password_hash)
            self._accounts[admin.user_id] = admin
            log.info("Users: the account %s is made", ADMIN)
        else:
            log.info("Users: the account %s gets the changed password of the deployment", ADMIN)
        await self._store.deploy_password(user_id=admin.user_id, password_hash=password_hash)

    # --- accounts --------------------------------------------------------------------------

    def accounts(self) -> list[Account]:
        """Each account, in the order of the usernames."""
        return sorted(self._accounts.values(), key=lambda account: account.username)

    def account(self, user_id: str) -> Account | None:
        return self._accounts.get(user_id)

    def _by_name(self, username: str) -> Account | None:
        return next((a for a in self._accounts.values() if a.username == username), None)

    def _usable(self, username: str) -> Account | None:
        found = self._by_name(username=username)
        return found if found is not None and not found.deleting else None

    def known(self, username: str) -> bool:
        """An account has this username."""
        return self._by_name(username=username) is not None

    def username(self, user_id: str) -> str:
        """The username for the log and for a list; the user ID when the account is gone."""
        found = self._accounts.get(user_id)
        return found.username if found is not None else user_id

    def is_administrator(self, user_id: str) -> bool:
        found = self._accounts.get(user_id)
        return found is not None and found.administrator and not found.deleting

    # --- login -------------------------------------------------------------------------------

    def _shown(self, username: str) -> str:
        """The username for the log. A person can type a password into the field of the username."""
        return username if self.known(username=username) else NOBODY

    def _refuse_blocked(self, username: str, address: str | None) -> None:
        refused_s = self._limit.refused_s(username=username, address=address)
        if refused_s > 0:
            seconds = math.ceil(refused_s)
            self._refused.write(logging.INFO, "Login of %s refused: blocked for %d s more",
                                self._shown(username=username), seconds)
            raise LoginBlockedError(retry_after_s=seconds)

    def _count_failed(self, username: str, address: str | None) -> None:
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

    async def _check_password(self, username: str, password: str, address: str | None) -> Account:
        """The account of a username with its password. Count a failed check. Call it with the lock."""
        self._refuse_blocked(username=username, address=address)       # the logins before it can have started a block
        account = self._usable(username=username)
        # Also an unknown username asks the database and makes a hash: the answer takes the same time.
        stored = await self._store.password_hash(user_id=account.user_id if account is not None else "")
        if len(password) > PASSWORD_LENGTH_MAX or not await self._hasher.agrees(password=password, stored=stored) \
                or account is None:
            self._count_failed(username=username, address=address)
            raise LoginRefusedError("The username or the password is wrong.")
        return account

    async def login(self, *, front_end: str, username: str, password: str | None = None, address: str | None = None,
                    administrator: bool = False) -> UserSession:
        """Log in a user at a front end. Give the new session.

        ``password`` None: a login without a password. Only a front end of ``passwordless`` can use it, for an account
        with the Discord flag. ``administrator``: only an administrator can log in. ``address``: the network address
        of the client, for the limit of the failed logins. Raise LoginRefusedError, LoginBlockedError or
        LoginUnavailableError.
        """
        if password is not None:
            self._refuse_blocked(username=username, address=address)
        if self._waiting >= LOGIN_QUEUE_MAX:
            self._refused.write(logging.WARNING, "Login refused: %d logins wait", self._waiting)
            raise LoginUnavailableError("Too many logins wait. Try again later.")
        self._waiting += 1
        try:
            async with self._lock:
                account = self._passwordless_account(front_end=front_end, username=username) if password is None \
                    else await self._check_password(username=username, password=password, address=address)
                if administrator and not account.administrator:
                    raise LoginRefusedError("This login needs an administrator.")
                moment = datetime.now(UTC)
                await self._store.set_last_login(user_id=account.user_id, moment=moment)
                self._accounts[account.user_id] = dataclasses.replace(account, last_login=moment)
                session = UserSession(front_end=front_end, user_id=account.user_id, end=self._timed_out)
                self._sessions[session.id] = session
        except DatabaseUnavailableError as exc:
            log.warning("Login refused: %s", exc)
            raise LoginUnavailableError("The service is not available.") from None
        finally:
            self._waiting -= 1
        if password is not None:
            self._limit.succeeded(username=username, address=address)
        log.info("Login of %s at %s", username, front_end)
        return session

    def _passwordless_account(self, front_end: str, username: str) -> Account:
        account = self._usable(username=username)
        if front_end not in self._passwordless:
            raise LoginRefusedError(f"The front end {front_end} cannot log in a user without a password.")
        if account is None:
            raise LoginRefusedError("There is no such user.")
        if not account.discord:
            raise LoginRefusedError("The account does not have the Discord flag.")
        return account

    # --- sessions ------------------------------------------------------------------------------

    def session(self, session_id: str, front_end: str) -> UserSession:
        """The session of an ID at this front end. Raise SessionEndedError."""
        found = self._sessions.get(session_id)
        if found is None or found.front_end != front_end:
            raise SessionEndedError("The session is not valid. Log in again.")
        return found

    def sessions(self, user_id: str) -> list[UserSession]:
        return [session for session in self._sessions.values() if session.user_id == user_id]

    def logout(self, session: UserSession, reason: str = "logout") -> None:
        """End one session."""
        self._end_session(session=session, reason=reason)

    def end_sessions(self, user_id: str, reason: str, *, keep: UserSession | None = None,
                     front_end: str | None = None) -> int:
        """End the sessions of a user, or only the ones at ``front_end``. ``keep`` stays. Give their number."""
        found = [s for s in self.sessions(user_id=user_id)
                 if s is not keep and (front_end is None or s.front_end == front_end)]
        for session in found:
            self._end_session(session=session, reason=reason)
        return len(found)

    def _timed_out(self, session: UserSession, reason: str) -> None:
        self._end_session(session=session, reason=reason)

    def _end_session(self, session: UserSession, reason: str) -> None:
        if self._sessions.pop(session.id, None) is None:
            return
        log.info("Session of %s at %s ended: %s", self.username(user_id=session.user_id), session.front_end, reason)
        session.finish(reason=reason)

    # --- the own password ------------------------------------------------------------------------

    async def change_password(self, session: UserSession, current: str, new: str, address: str | None = None) -> None:
        """Change the password of the user of a session, and end each other session of the user.

        A wrong current password counts as a failed login. Raise SessionEndedError, LoginRefusedError,
        LoginBlockedError, PasswordRefusedError or DatabaseUnavailableError.
        """
        async with self._lock:
            account = self._accounts.get(session.user_id)
            if session.ended or account is None:
                raise SessionEndedError("The session is not valid. Log in again.")
            self._policy().check(password=new, username=account.username)
            await self._check_password(username=account.username, password=current, address=address)
            password_hash = await self._hasher.make(password=new)
            await self._store.set_password(user_id=account.user_id, password_hash=password_hash)
            self.end_sessions(user_id=account.user_id, reason="the password changed", keep=session)
        log.info("Users: %s changed the own password", account.username)

    # --- user settings -----------------------------------------------------------------------------

    def setting(self, user_id: str, name: str) -> str | None:
        """The stored value of a user setting; None: the default of the service applies."""
        return self._settings.get(user_id, {}).get(name)

    async def set_setting(self, user_id: str, name: str, value: str | None) -> None:
        """Store the value of a user setting; None removes it. Raise DatabaseUnavailableError."""
        account = self._accounts.get(user_id)
        if account is None or account.deleting:
            raise SessionEndedError("There is no such user.")
        await self._store.set_setting(user_id=user_id, name=name, value=value)
        values = self._settings.setdefault(user_id, {})
        if value is None:
            values.pop(name, None)
        else:
            values[name] = value

    # --- administration ------------------------------------------------------------------------------

    def _changeable(self, user_id: str) -> Account:
        found = self._accounts.get(user_id)
        if found is None or found.deleting:
            raise AccountChangeRefusedError("There is no such user.")
        return found

    async def add(self, username: str, password: str, administrator: bool, discord: bool = False) -> Account:
        """Make an account. Raise AccountChangeRefusedError, UsernameTakenError, PasswordRefusedError or
        DatabaseUnavailableError."""
        if not is_username(value=username):
            raise AccountChangeRefusedError(f"The username is not valid: {USERNAME_HINT}.")
        self._policy().check(password=password, username=username)
        async with self._lock:
            password_hash = await self._hasher.make(password=password)
            account = await self._store.add(username=username, administrator=administrator,
                                            password_hash=password_hash, discord=discord)
            self._accounts[account.user_id] = account
        return account

    async def set_password(self, user_id: str, password: str) -> None:
        """Set the password of a user, and end each session of the user."""
        async with self._lock:
            account = self._changeable(user_id=user_id)
            self._policy().check(password=password, username=account.username)
            password_hash = await self._hasher.make(password=password)
            await self._store.set_password(user_id=user_id, password_hash=password_hash)
            self.end_sessions(user_id=user_id, reason="an administrator set the password")

    async def set_administrator(self, user_id: str, administrator: bool) -> None:
        """Set the account type. The account ``admin`` stays an administrator."""
        async with self._lock:
            account = self._changeable(user_id=user_id)
            if account.fixed and not administrator:
                raise AccountChangeRefusedError(f"The account {ADMIN} stays an administrator.")
            await self._store.set_administrator(user_id=user_id, administrator=administrator)
            self._accounts[user_id] = dataclasses.replace(account, administrator=administrator)

    async def set_discord(self, user_id: str, discord: bool) -> None:
        """Set the Discord flag. Without it, the sessions without a password end."""
        async with self._lock:
            account = self._changeable(user_id=user_id)
            await self._store.set_discord(user_id=user_id, discord=discord)
            self._accounts[user_id] = dataclasses.replace(account, discord=discord)
            if not discord:
                for front_end in self._passwordless:
                    self.end_sessions(user_id=user_id, reason="the Discord flag is off", front_end=front_end)

    async def delete(self, user_id: str) -> None:
        """Lock the account and end its sessions at once. The other data goes in the background."""
        async with self._lock:
            account = self._changeable(user_id=user_id)
            if account.fixed:
                raise AccountChangeRefusedError(f"The account {ADMIN} cannot be deleted.")
            await self._store.start_deletion(user_id=user_id)
            self._accounts[user_id] = dataclasses.replace(account, deleting=True, discord=False)
            self._settings.pop(user_id, None)
            self.end_sessions(user_id=user_id, reason="the user is deleted")
        self._deletion_wanted.set()

    async def _delete_loop(self) -> None:
        """End the open deletions: at once after a request, and again every USER_DELETION_RETRY."""
        while True:
            try:
                open_ones = any(account.deleting for account in self._accounts.values())
                await asyncio.wait_for(self._deletion_wanted.wait(), self._deletion_retry_s if open_ones else None)
            except TimeoutError:
                pass
            self._deletion_wanted.clear()
            for account in [a for a in self._accounts.values() if a.deleting]:
                try:
                    await self._release(account.user_id)
                    await self._store.remove(user_id=account.user_id)
                except (DeletionWaitsError, DatabaseUnavailableError) as exc:
                    log.warning("The deletion of the user %s waits: %s; the next try comes in %.0f s",
                                account.username, exc, self._deletion_retry_s)
                    continue
                except Exception:  # noqa: BLE001 - an error of one deletion must not end the loop
                    log.exception("The deletion of the user %s failed; the next try comes in %.0f s",
                                  account.username, self._deletion_retry_s)
                    continue
                del self._accounts[account.user_id]
                log.info("The user %s is deleted", account.username)


__all__ = ["AccountChangeRefusedError", "DeletionWaitsError", "LoginBlockedError", "LoginRefusedError",
           "LoginUnavailableError", "SessionEndedError", "UserSession", "Users"]
