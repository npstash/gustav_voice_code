"""The account store: the accounts and the user settings in PostgreSQL."""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime

from psycopg.errors import UniqueViolation
from psycopg.rows import class_row

from gustav_voice_code_voice_client.database import Database

ADMIN = "admin"                  # the username of the fixed account
USERNAME_PATTERN = re.compile(r"[a-z0-9_-]{1,32}")
USERNAME_HINT = "give a username: 1 to 32 characters of a-z, 0-9, _ and -"
USER_ID_BYTES = 16               # a user ID has 32 hexadecimal digits


class UsernameTakenError(Exception):
    """Another account has this username."""


@dataclass(frozen=True)
class Account:
    """An account of a user. ``user_id`` is random and never used again. ``discord``: the front end discord_bot can
    log in without a password. ``deleting``: the deletion waits for the Agent Broker; nobody can log in."""
    user_id: str
    username: str
    administrator: bool
    discord: bool
    deleting: bool
    last_login: datetime | None

    @property
    def fixed(self) -> bool:
        """The account of the deployment: it stays, and it stays an administrator."""
        return self.username == ADMIN


def is_username(value: str) -> bool:
    return USERNAME_PATTERN.fullmatch(value) is not None


class AccountStore:
    """The accounts. Each call raises DatabaseUnavailableError if the database does not answer."""

    def __init__(self, database: Database):
        self._database = database

    async def accounts(self) -> list[Account]:
        async with self._database.transaction() as connection, connection.cursor(row_factory=class_row(Account)) as rows:
            await rows.execute("SELECT user_id, username, administrator, discord, deleting, last_login "
                               "FROM account ORDER BY username")
            return await rows.fetchall()

    async def settings(self) -> dict[str, dict[str, str]]:
        """The stored user settings by user ID."""
        found: dict[str, dict[str, str]] = {}
        async with self._database.transaction() as connection:
            rows = await connection.execute("SELECT user_id, name, value FROM user_setting")
            for user_id, name, value in await rows.fetchall():
                found.setdefault(str(user_id), {})[str(name)] = str(value)
        return found

    async def add(self, username: str, administrator: bool, password_hash: str, discord: bool = False) -> Account:
        """Make an account with a new user ID. Raise UsernameTakenError."""
        account = Account(user_id=secrets.token_hex(USER_ID_BYTES), username=username, administrator=administrator,
                          discord=discord, deleting=False, last_login=None)
        try:
            async with self._database.transaction() as connection:
                await connection.execute(
                    "INSERT INTO account (user_id, username, administrator, password_hash, discord) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (account.user_id, username, administrator, password_hash, discord))
        except UniqueViolation:
            raise UsernameTakenError(f"The username {username} exists.") from None
        return account

    async def password_hash(self, user_id: str) -> str | None:
        """The hash of the password; None for an account that does not exist or that is deleted."""
        async with self._database.transaction() as connection:
            rows = await connection.execute("SELECT password_hash FROM account WHERE user_id = %s AND NOT deleting",
                                            (user_id,))
            row = await rows.fetchone()
        return str(row[0]) if row is not None else None

    async def set_password(self, user_id: str, password_hash: str) -> None:
        async with self._database.transaction() as connection:
            await connection.execute("UPDATE account SET password_hash = %s WHERE user_id = %s",
                                     (password_hash, user_id))

    async def deployed_hash(self) -> str | None:
        """The hash of the password that the last deployment gave to the account ``admin``."""
        async with self._database.transaction() as connection:
            rows = await connection.execute("SELECT password_hash FROM deployed_password WHERE username = %s", (ADMIN,))
            row = await rows.fetchone()
        return str(row[0]) if row is not None else None

    async def deploy_password(self, user_id: str, password_hash: str) -> None:
        """Give the account ``admin`` the password of the deployment, and keep its hash for the next start."""
        async with self._database.transaction() as connection:
            await connection.execute("UPDATE account SET password_hash = %s WHERE user_id = %s",
                                     (password_hash, user_id))
            await connection.execute(
                "INSERT INTO deployed_password (username, password_hash) VALUES (%s, %s) "
                "ON CONFLICT (username) DO UPDATE SET password_hash = excluded.password_hash", (ADMIN, password_hash))

    async def set_administrator(self, user_id: str, administrator: bool) -> None:
        async with self._database.transaction() as connection:
            await connection.execute("UPDATE account SET administrator = %s WHERE user_id = %s",
                                     (administrator, user_id))

    async def set_discord(self, user_id: str, discord: bool) -> None:
        async with self._database.transaction() as connection:
            await connection.execute("UPDATE account SET discord = %s WHERE user_id = %s", (discord, user_id))

    async def set_last_login(self, user_id: str, moment: datetime) -> None:
        async with self._database.transaction() as connection:
            await connection.execute("UPDATE account SET last_login = %s WHERE user_id = %s", (moment, user_id))

    async def set_setting(self, user_id: str, name: str, value: str | None) -> None:
        """Store a user setting. None removes it: the default of the service applies."""
        async with self._database.transaction() as connection:
            if value is None:
                await connection.execute("DELETE FROM user_setting WHERE user_id = %s AND name = %s", (user_id, name))
                return
            await connection.execute(
                "INSERT INTO user_setting (user_id, name, value) VALUES (%s, %s, %s) "
                "ON CONFLICT (user_id, name) DO UPDATE SET value = excluded.value", (user_id, name, value))

    async def start_deletion(self, user_id: str) -> None:
        """Lock the account, and delete its settings, its conversations and its history."""
        async with self._database.transaction() as connection:
            await connection.execute("UPDATE account SET deleting = true, discord = false WHERE user_id = %s",
                                     (user_id,))
            await connection.execute("DELETE FROM user_setting WHERE user_id = %s", (user_id,))
            await connection.execute("DELETE FROM conversation WHERE user_id = %s", (user_id,))
            await connection.execute("DELETE FROM history_entry WHERE user_id = %s", (user_id,))

    async def remove(self, user_id: str) -> None:
        """Remove the account and each row of the user that still exists."""
        async with self._database.transaction() as connection:
            await connection.execute("DELETE FROM account WHERE user_id = %s", (user_id,))


__all__ = ["ADMIN", "Account", "AccountStore", "USERNAME_HINT", "UsernameTakenError", "is_username"]
