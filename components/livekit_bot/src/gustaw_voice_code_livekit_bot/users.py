"""The user store: the users of the app, behind a provider interface.

The provider ``file`` reads a YAML file with the user IDs, the passwords as plain text and the administrator
flags. It reads the file again when the file changed. It compares the passwords in constant time.
No text of the file goes to the log: an error of the YAML library quotes the line with the password.
"""
from __future__ import annotations

import hmac
import secrets
import stat as stat_module
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, Protocol

from gustaw_agent_broker_client import messages as broker_messages
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.jsontypes import JsonValue
from ruamel.yaml import YAML
from ruamel.yaml.error import MarkedYAMLError

log = logs.get("watchdog")

PASSWORD_MIN = 8                 # PASSWORD_MIN: the minimum length of a password
ERROR_REPEAT_S = 60.0            # USER_STORE_ERROR_REPEAT: the same error comes into the log again after this time
FILE_PROVIDER = "file"
PROVIDERS = (FILE_PROVIDER,)


class UserStoreError(Exception):
    """The user store is not readable or not valid."""


@dataclass(frozen=True)
class User:
    id: str
    administrator: bool


class UserStore(Protocol):
    """The users of voice code. FileUserStore implements it; tests give a fake."""

    def check(self, user: str, password: str) -> User | None:
        """The user of a user ID and its password; None for an unknown user ID or a wrong password.

        Raise UserStoreError when the store is not readable.
        """
        ...

    def find(self, user: str) -> User | None:
        """The user of a user ID with its present administrator flag; None for a user that does not exist.

        Raise UserStoreError when the store is not readable.
        """
        ...


def is_user_id(value: str) -> bool:
    """True for a user ID: 1 to 32 characters of a-z, 0-9, _ and -."""
    return broker_messages.is_user_id(value=value)


@dataclass(frozen=True)
class _Record:
    password: str
    administrator: bool


def _failure(exc: Exception) -> str:
    """The class and the place of an error, without its text: the text can hold a password."""
    mark = exc.problem_mark if isinstance(exc, MarkedYAMLError) else None
    place = f" in line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
    return f"{type(exc).__name__}{place}"


def _can_encode(text: str) -> bool:
    """UTF-8 can hold the text: YAML can escape a half of a surrogate pair."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


class FileUserStore:
    """The provider ``file``: the users of a YAML file."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic):
        self.path = path
        self._clock = clock
        self._logged: tuple[str, float] | None = None    # the last error in the log and its time
        self._warned_at = float("-inf")                  # the time of the last WARNING for the mode of the file
        self._stamp: tuple[int, int] | None = None       # the modification time and the size of the read file
        self._users: dict[str, _Record] = {}
        # An unknown user ID is compared with this value: it takes the same time as a wrong password.
        self._no_user = secrets.token_hex(16)

    def _load(self) -> None:
        failure: str | None = None
        data: JsonValue = None
        stamp = (0, 0)
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            if stamp == self._stamp:
                return
            now = self._clock()
            if stat.st_mode & stat_module.S_IROTH and now - self._warned_at >= ERROR_REPEAT_S:
                self._warned_at = now
                log.warning("User store: each user of the machine can read %s: set its mode to 640", self.path)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")          # a warning of the library quotes the line
                data = YAML(typ="safe").load(self.path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - the library raises also errors that are not its own, e.g. KeyError
            failure = _failure(exc=exc)
        if failure is not None:
            # Outside of the handler: the error has no link to the error of the library and its text.
            self._fail(f"the user store file {self.path} is not readable: {failure}")
        users = data.get("users") if isinstance(data, dict) else None
        if not isinstance(users, dict):
            self._fail(f"the user store file {self.path} is not valid: it has no mapping users")
        found: dict[str, _Record] = {}
        for number, (user_id, entry) in enumerate(users.items(), 1):
            password = entry.get("password") if isinstance(entry, dict) else None
            administrator = entry.get("administrator", False) if isinstance(entry, dict) else False
            if not isinstance(user_id, str) or not is_user_id(value=user_id):
                log.error("User store: the key of the entry %d is not a user ID; the user is skipped", number)
            elif not isinstance(password, str) or len(password) < PASSWORD_MIN:
                log.error("User store: the entry %d has no password of at least %d characters; the user is skipped",
                          number, PASSWORD_MIN)
            elif not _can_encode(text=password):
                log.error("User store: the password of the entry %d is not a text of UTF-8; the user is skipped",
                          number)
            elif not isinstance(administrator, bool):
                log.error("User store: administrator of the entry %d is not true or false; the user is skipped",
                          number)
            else:
                found[user_id] = _Record(password=password, administrator=administrator)
        self._users, self._stamp, self._logged = found, stamp, None
        log.info("User store: %d users from %s", len(found), self.path)

    def _fail(self, text: str) -> NoReturn:
        """An unreadable file: no earlier content stays. The same error is in the log at most one time in
        ERROR_REPEAT_S: each login reads the file."""
        self._users, self._stamp = {}, None
        now = self._clock()
        if self._logged is None or self._logged[0] != text or now - self._logged[1] >= ERROR_REPEAT_S:
            self._logged = (text, now)
            log.error("User store: %s", text)
        raise UserStoreError(text)

    def check(self, user: str, password: str) -> User | None:
        self._load()
        record = self._users.get(user)
        expected = record.password if record is not None else self._no_user
        same = hmac.compare_digest(password.encode(errors="surrogatepass"), expected.encode())
        if record is None or not same:
            return None
        return User(id=user, administrator=record.administrator)

    def find(self, user: str) -> User | None:
        self._load()
        record = self._users.get(user)
        return User(id=user, administrator=record.administrator) if record is not None else None


def make_store(provider: str, file: Path) -> UserStore:
    """The user store of a provider name."""
    if provider != FILE_PROVIDER:
        raise UserStoreError(f"no user store provider {provider}")
    return FileUserStore(path=file)


__all__ = ["FILE_PROVIDER", "FileUserStore", "PASSWORD_MIN", "PROVIDERS", "User", "UserStore", "UserStoreError",
           "is_user_id", "make_store"]
