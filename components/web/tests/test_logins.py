"""CI tests of the login path of the web server: the limit of the failed logins around the password check of the
service."""
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from postgres_server import PostgresServer
from store_rig import open_database

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import passwords
from gustav_voice_code_voice_client.accounts import AccountStore
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.passwords import PasswordPolicy
from gustav_voice_code_voice_client.users import (LoginBlockedError, LoginRefusedError, LoginUnavailableError, Users,
                                                  WrongPasswordError)
from gustav_voice_code_web import settings as web_settings
from gustav_voice_code_web.login_limit import LoginLimit, RefusedLoginLog
from gustav_voice_code_web.logins import Logins
from gustav_voice_code_web.server import WebServer

ADMIN_SECRET, SECRET = "the-secret-of-the-deployment", "the-secret-of-a-person"


async def no_release(user_id: str) -> None:
    pass


@asynccontextmanager
async def started(server: PostgresServer, queue_max: int = 50) -> AsyncIterator[tuple[Users, Logins]]:
    async with open_database(server=server) as opened:
        refused = RefusedLoginLog(lines=50)
        users = Users(AccountStore(database=opened), policy=lambda: PasswordPolicy(12, [], True), release=no_release)
        await users.start(admin_password=ADMIN_SECRET)
        logins = Logins(server=WebServer(trusted_proxies=[], refused=refused), users=users,
                        limit=LoginLimit(attempts_max=3, block_s=60, user_attempts_max=6), refused=refused,
                        queue_max=queue_max)
        users.limit_logins(failed_logins=logins)
        try:
            yield users, logins
        finally:
            await users.close()
            refused.close()


def run(server: PostgresServer, scenario: Callable[[Users, Logins], Awaitable[None]], queue_max: int = 50) -> None:
    async def main() -> None:
        async with started(server=server, queue_max=queue_max) as (users, logins):
            await scenario(users, logins)

    passwords.SCRYPT_N = 2
    asyncio.run(main())


def test_a_wrong_password_and_an_unknown_username_give_the_same_answer_and_count(
        database: PostgresServer, caplog: pytest.LogCaptureFixture) -> None:
    async def scenario(users: Users, logins: Logins) -> None:
        await users.add(username="owner", password=SECRET, administrator=False)
        reasons = []
        for username, password in (("owner", "wrong-hunter2"), ("hunter2", SECRET), ("owner", "x" * 300)):
            with pytest.raises(LoginRefusedError) as refused:
                await logins.login_from(address="a", front_end="livekit", username=username, password=password)
            reasons.append(str(refused.value))
        assert len(set(reasons)) == 1
        with pytest.raises(LoginBlockedError) as blocked:
            await logins.login_from(address="a", front_end="livekit", username="owner", password=SECRET)
        assert 0 < blocked.value.retry_after_s <= 60
        await logins.login_from(address="b", front_end="livekit", username="owner", password=SECRET)

    run(database, scenario)
    assert "hunter2" not in caplog.text and SECRET not in caplog.text


def test_a_refused_login_that_is_no_wrong_password_does_not_count(database: PostgresServer) -> None:
    async def scenario(users: Users, logins: Logins) -> None:
        await users.add(username="guest", password=SECRET, administrator=False)
        for _ in range(4):
            with pytest.raises(LoginRefusedError, match="administrator") as refused:
                await logins.login_from(address="a", front_end="console", username="guest", password=SECRET,
                                        administrator=True)
            assert not isinstance(refused.value, WrongPasswordError)
        await logins.login_from(address="a", front_end="livekit", username="guest", password=SECRET)

    run(database, scenario)


def test_a_flood_of_logins_at_the_same_time_gets_no_more_checks_than_the_limit(database: PostgresServer) -> None:
    async def scenario(users: Users, logins: Logins) -> None:
        await users.add(username="owner", password=SECRET, administrator=False)
        results = await asyncio.gather(*(logins.login_from(address="a", front_end="livekit", username="owner",
                                                           password="wrong") for _ in range(30)),
                                       return_exceptions=True)
        kinds = [type(result) for result in results]
        assert kinds.count(WrongPasswordError) == 3                          # the limit of the address
        assert set(kinds) == {WrongPasswordError, LoginBlockedError, LoginUnavailableError}
        assert kinds.count(LoginUnavailableError) == 20

    run(database, scenario, queue_max=10)


def test_a_wrong_current_password_at_a_change_counts_as_a_failed_login(database: PostgresServer) -> None:
    async def scenario(users: Users, logins: Logins) -> None:
        await users.add(username="owner", password=SECRET, administrator=False)
        session = await logins.login_from(address="a", front_end="livekit", username="owner", password=SECRET)
        for _ in range(6):
            with pytest.raises(LoginRefusedError):
                await users.change_password(session=session, current="wrong", new="a-new-long-secret")
        with pytest.raises(LoginBlockedError):                       # the limit of the username
            await users.change_password(session=session, current=SECRET, new="a-new-long-secret")
        with pytest.raises(LoginBlockedError):                       # from an address with no login of the username
            await logins.login_from(address="c", front_end="livekit", username="owner", password=SECRET)
        await logins.login_from(address="a", front_end="livekit", username="owner", password=SECRET)  # a known one

    run(database, scenario)


def test_the_configuration_of_web_has_the_server_and_the_limit_and_takes_only_its_own_keys(tmp_path: Path) -> None:
    local = tmp_path / "web.yaml"
    local.write_text("web:\n  trusted_proxies: [172.18.0.0/16]\nlogin:\n  attempts_max: 3\n"
                     "server:\n  url: x\n", encoding="utf-8")
    component = web_settings.config(local_path=local)
    assert component.name == "web" and component.conf.unknown_keys == ["server.url"]
    assert [str(network) for network in web_settings.trusted_proxies(values=component.values)] == ["172.18.0.0/16"]
    assert component.values.get_int("login.attempts_max") == 3 and component.values.get_int("web.port") == 38447
    assert all(component.at_restart(key) for key, _ in component.conf.items())
    local.write_text("web:\n  port: 70000\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match=f"^{local}: web.port: "):         # the error names the local file
        web_settings.config(local_path=local)
    cases: list[tuple[str, JsonValue, JsonValue]] = [
        ("web.trusted_proxies", ["0.0.0.0/0"], ["172.18.0.0/16"]), ("web.listen", [], ["127.0.0.1"]),
        ("web.port", 70000, 38447), ("login.block_min", 0, 1.0)]
    for key, wrong, right in cases:
        with pytest.raises(cfg.ConfigError):
            web_settings.VALIDATORS[key](wrong)
        web_settings.VALIDATORS[key](right)
