"""The user store: the users of the app, behind a provider interface.

The provider ``file`` reads a YAML file with the user IDs, the passwords as plain text and the administrator
flags. It reads the file again when the file changed. It compares the passwords in constant time.
"""
from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, Protocol

from gustaw_agent_broker_client import messages as broker_messages
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.jsontypes import JsonValue
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

log = logs.get("watchdog")

PASSWORD_MIN = 8                 # PASSWORD_MIN: the minimum length of a password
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


def is_user_id(value: str) -> bool:
    """True for a user ID: 1 to 32 characters of a-z, 0-9, _ and -."""
    return broker_messages.is_user_id(value=value)


@dataclass(frozen=True)
class _Record:
    password: str
    administrator: bool


class FileUserStore:
    """The provider ``file``: the users of a YAML file."""

    def __init__(self, path: Path):
        self.path = path
        self._stamp: tuple[int, int] | None = None       # the modification time and the size of the read file
        self._users: dict[str, _Record] = {}
        # An unknown user ID is compared with this value: it takes the same time as a wrong password.
        self._no_user = secrets.token_hex(16)

    def _load(self) -> None:
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            if stamp == self._stamp:
                return
            data: JsonValue = YAML(typ="safe").load(self.path.read_text(encoding="utf-8"))
        except (OSError, YAMLError) as exc:
            self._fail(f"the user store file {self.path} is not readable: {exc}")
        users = data.get("users") if isinstance(data, dict) else None
        if not isinstance(users, dict):
            self._fail(f"the user store file {self.path} is not valid: it has no mapping users")
        found: dict[str, _Record] = {}
        for user_id, entry in users.items():
            password = entry.get("password") if isinstance(entry, dict) else None
            administrator = entry.get("administrator", False) if isinstance(entry, dict) else False
            if not isinstance(user_id, str) or not is_user_id(value=user_id):
                log.error("User store: '%s' is not a user ID; the user is skipped", user_id)
            elif not isinstance(password, str) or len(password) < PASSWORD_MIN:
                log.error("User store: the password of the user %s has less than %d characters; the user is skipped",
                          user_id, PASSWORD_MIN)
            elif not isinstance(administrator, bool):
                log.error("User store: administrator of the user %s is not true or false; the user is skipped",
                          user_id)
            else:
                found[user_id] = _Record(password=password, administrator=administrator)
        self._users, self._stamp = found, stamp
        log.info("User store: %d users from %s", len(found), self.path)

    def _fail(self, text: str) -> NoReturn:
        """An unreadable file: no earlier content stays."""
        self._users, self._stamp = {}, None
        log.error("User store: %s", text)
        raise UserStoreError(text)

    def check(self, user: str, password: str) -> User | None:
        self._load()
        record = self._users.get(user)
        expected = record.password if record is not None else self._no_user
        same = hmac.compare_digest(password.encode(), expected.encode())
        if record is None or not same:
            return None
        return User(id=user, administrator=record.administrator)


def make_store(provider: str, file: Path) -> UserStore:
    """The user store of a provider name."""
    if provider != FILE_PROVIDER:
        raise UserStoreError(f"no user store provider {provider}")
    return FileUserStore(path=file)


__all__ = ["FILE_PROVIDER", "FileUserStore", "PASSWORD_MIN", "PROVIDERS", "User", "UserStore", "UserStoreError",
           "is_user_id", "make_store"]
