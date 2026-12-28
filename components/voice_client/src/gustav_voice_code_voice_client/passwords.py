"""The passwords of the accounts: the salted hash with scrypt, and the password policy."""
from __future__ import annotations

import asyncio
import base64
import enum
import hashlib
import hmac
import secrets
from collections.abc import Sequence
from dataclasses import dataclass

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 3     # one hash uses 32 MiB
SCRYPT_MEMORY_MAX = 64 * 1024 * 1024
SALT_BYTES, HASH_BYTES = 16, 32
SCHEME = "scrypt"
HASHES_AT_ONCE = 2                               # a flood of logins must not use all the memory and all CPUs
PASSWORD_LENGTH_MAX = 256                        # PASSWORD_LENGTH_MAX: characters


class CharacterType(enum.StrEnum):
    """A type of characters that the password policy can need."""
    LOWERCASE = "lowercase"
    UPPERCASE = "uppercase"
    DIGIT = "digit"
    SYMBOL = "symbol"

    def is_in(self, password: str) -> bool:
        if self is CharacterType.LOWERCASE:
            return any(char.islower() for char in password)
        if self is CharacterType.UPPERCASE:
            return any(char.isupper() for char in password)
        if self is CharacterType.DIGIT:
            return any(char.isdigit() for char in password)
        return any(not char.isalnum() and not char.isspace() for char in password)


class PasswordRefusedError(Exception):
    """A new password does not agree with the password policy. The text tells the rule, never the password."""


@dataclass(frozen=True)
class PasswordPolicy:
    """The rules for a new password: PASSWORD_MIN, PASSWORD_CHARACTER_TYPES and PASSWORD_REFUSE_USERNAME."""
    length_min: int
    character_types: Sequence[CharacterType]
    refuse_username: bool

    def check(self, password: str, username: str) -> None:
        """Raise PasswordRefusedError for a password that does not agree with a rule."""
        if len(password) < self.length_min:
            raise PasswordRefusedError(f"The password must have at least {self.length_min} characters.")
        if len(password) > PASSWORD_LENGTH_MAX:
            raise PasswordRefusedError(f"The password must have at most {PASSWORD_LENGTH_MAX} characters.")
        missing = [kind.value for kind in self.character_types if not kind.is_in(password=password)]
        if missing:
            raise PasswordRefusedError(f"The password must have a character of each type: {', '.join(missing)}.")
        if self.refuse_username and username.lower() in password.lower():
            raise PasswordRefusedError("The password must not contain the username.")


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(errors="surrogatepass"), salt=salt, n=n, r=r, p=p,
                          maxmem=SCRYPT_MEMORY_MAX, dklen=HASH_BYTES)


def make_hash(password: str) -> str:
    """The text ``scrypt$N$r$p$salt$hash`` of a password, with a new random salt."""
    salt = secrets.token_bytes(SALT_BYTES)
    derived = _derive(password=password, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return "$".join((SCHEME, str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P),
                     base64.b64encode(salt).decode(), base64.b64encode(derived).decode()))


def agrees(password: str, stored: str) -> bool:
    """True if ``stored`` is the hash of the password. The comparison takes constant time."""
    scheme, n, r, p, salt, expected = stored.split("$")
    if scheme != SCHEME:
        raise ValueError("the stored password has an unknown scheme")
    derived = _derive(password=password, salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p))
    return hmac.compare_digest(derived, base64.b64decode(expected))


class Hasher:
    """The hash functions in worker threads, at most HASHES_AT_ONCE at a time."""

    def __init__(self) -> None:
        self._slots = asyncio.Semaphore(HASHES_AT_ONCE)
        # The check of an unknown username uses this hash: it takes the same time as a wrong password.
        self._nobody: str | None = None

    async def make(self, password: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(make_hash, password)

    async def agrees(self, password: str, stored: str | None) -> bool:
        """``stored`` None: no such account. The answer is False after the time of a real check."""
        if stored is None and self._nobody is None:
            self._nobody = await self.make(password=secrets.token_hex(SALT_BYTES))
        async with self._slots:
            same = await asyncio.to_thread(agrees, password, stored or self._nobody or "")
        return same and stored is not None


__all__ = ["CharacterType", "Hasher", "PASSWORD_LENGTH_MAX", "PasswordPolicy", "PasswordRefusedError", "agrees",
           "make_hash"]
