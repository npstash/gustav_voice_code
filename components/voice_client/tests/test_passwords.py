"""CI tests of the hash of a password and of the password policy."""
import pytest

from gustav_voice_code_voice_client import passwords
from gustav_voice_code_voice_client.passwords import CharacterType, PasswordPolicy, PasswordRefusedError


def test_a_hash_holds_no_password_and_is_different_each_time() -> None:
    assert passwords.SCRYPT_R == 8 and passwords.SCRYPT_P == 3
    first, second = passwords.make_hash(password="a long password"), passwords.make_hash(password="a long password")
    assert first != second and "a long password" not in first and first.startswith("scrypt$")
    assert passwords.agrees(password="a long password", stored=first)
    assert not passwords.agrees(password="a long Password", stored=first)
    assert not passwords.agrees(password="", stored=first)
    assert passwords.agrees(password="half \ud83d", stored=passwords.make_hash(password="half \ud83d"))


def test_an_older_hash_with_other_costs_still_agrees(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(passwords, "SCRYPT_N", 4)
    stored = passwords.make_hash(password="a long password")
    monkeypatch.setattr(passwords, "SCRYPT_N", 2)
    assert passwords.agrees(password="a long password", stored=stored)


@pytest.mark.parametrize(("password", "problem"), [
    ("Short-1", "at least 12 characters"),
    ("x1-" + "X" * 254, "at most 256 characters"),
    ("no-digit-is-here", "uppercase, digit"),
    ("My-Name-is-OWNER-1", "must not contain the username"),
    ("A-good-password-1", None)])
def test_the_policy_refuses_a_password_and_tells_the_rule_only(password: str, problem: str | None) -> None:
    policy = PasswordPolicy(length_min=12, refuse_username=True, character_types=[
        CharacterType.LOWERCASE, CharacterType.UPPERCASE, CharacterType.DIGIT, CharacterType.SYMBOL])
    if problem is None:
        policy.check(password=password, username="owner")
        return
    with pytest.raises(PasswordRefusedError, match=problem) as refused:
        policy.check(password=password, username="owner")
    assert password not in str(refused.value)


def test_the_policy_can_permit_the_username() -> None:
    PasswordPolicy(length_min=1, character_types=[], refuse_username=False).check(password="owner", username="owner")
