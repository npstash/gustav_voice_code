"""CI tests of the users: the accounts, the logins, the sessions, the passwords and the deletion of a user."""
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest
from postgres_server import PostgresServer
from store_rig import open_database

from gustav_voice_code_voice_client import passwords, users as users_module
from gustav_voice_code_voice_client.accounts import AccountStore, UsernameTakenError
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.login_limit import LoginLimit, RefusedLoginLog
from gustav_voice_code_voice_client.passwords import PasswordPolicy, PasswordRefusedError
from gustav_voice_code_voice_client.users import (AccountChangeRefusedError, DeletionWaitsError, LoginBlockedError,
                                                  LoginRefusedError, LoginUnavailableError, SessionEndedError, Users)

ADMIN_SECRET, SECRET = "the-secret-of-the-deployment", "the-secret-of-a-person"


@dataclass
class Release:
    """The removal of the data of a user outside the database. ``error``: it is not possible now."""
    error: Exception | None = None
    released: list[str] = field(default_factory=list)

    async def __call__(self, user_id: str) -> None:
        if self.error is not None:
            raise self.error
        self.released.append(user_id)


@asynccontextmanager
async def started(server: PostgresServer, release: Release, admin_password: str = ADMIN_SECRET) -> AsyncIterator[Users]:
    async with open_database(server=server) as opened:
        refused = RefusedLoginLog(lines=50)
        users = Users(AccountStore(database=opened), policy=lambda: PasswordPolicy(12, [], True),
                      limit=LoginLimit(attempts_max=3, block_s=60, user_attempts_max=6), release=release,
                      refused=refused, passwordless=frozenset({"discord"}), deletion_retry_s=0.1)
        await users.start(admin_password=admin_password)
        try:
            yield users
        finally:
            await users.close()
            refused.close()


def run(server: PostgresServer, scenario: Callable[[Users, Release], Awaitable[None]],
        admin_password: str = ADMIN_SECRET) -> None:
    async def main() -> None:
        release = Release()
        async with started(server=server, release=release, admin_password=admin_password) as users:
            await scenario(users, release)

    passwords.SCRYPT_N = 2
    asyncio.run(main())


async def until(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


async def can_log_in(users: Users, username: str, password: str) -> bool:
    try:
        await users.login(front_end="livekit", username=username, password=password)
    except LoginRefusedError:
        return False
    return True


def test_the_deployment_makes_the_account_admin_and_changes_its_password_only_with_a_new_one(
        database: PostgresServer) -> None:
    ids: list[str] = []

    async def first(users: Users, release: Release) -> None:
        admin, = users.accounts()
        assert (admin.username, admin.administrator, admin.discord, admin.fixed) == ("admin", True, False, True)
        session = await users.login(front_end="console", username="admin", password=ADMIN_SECRET, administrator=True)
        await users.change_password(session=session, current=ADMIN_SECRET, new="an-own-long-secret")
        ids.append(admin.user_id)

    async def same_deployment(users: Users, release: Release) -> None:
        assert await can_log_in(users, "admin", "an-own-long-secret")        # the own password stays
        assert not await can_log_in(users, "admin", ADMIN_SECRET)

    async def new_deployment(users: Users, release: Release) -> None:
        assert await can_log_in(users, "admin", "another-deployed-secret")
        assert not await can_log_in(users, "admin", "an-own-long-secret")
        assert [account.user_id for account in users.accounts()] == ids

    run(database, first)
    run(database, same_deployment)
    run(database, new_deployment, admin_password="another-deployed-secret")


def test_the_account_admin_stays_an_administrator_and_cannot_be_deleted(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        admin, = users.accounts()
        with pytest.raises(AccountChangeRefusedError, match="stays an administrator"):
            await users.set_administrator(user_id=admin.user_id, administrator=False)
        with pytest.raises(AccountChangeRefusedError, match="cannot be deleted"):
            await users.delete(user_id=admin.user_id)
        assert users.is_administrator(user_id=admin.user_id)

    run(database, scenario)


def test_an_account_has_a_random_id_and_a_unique_username(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        first = await users.add(username="owner", password=SECRET, administrator=False)
        assert len(first.user_id) == 32 and int(first.user_id, 16) >= 0 and "owner" not in first.user_id
        with pytest.raises(UsernameTakenError):
            await users.add(username="owner", password=SECRET, administrator=True)
        for name in ("", "Owner", "a b", "ä", "x" * 33, "../x"):
            with pytest.raises(AccountChangeRefusedError, match="not valid"):
                await users.add(username=name, password=SECRET, administrator=False)
        with pytest.raises(PasswordRefusedError):
            await users.add(username="guest", password="short", administrator=False)
        await users.delete(user_id=first.user_id)
        await until(lambda: not users.known(username="owner"))
        second = await users.add(username="owner", password=SECRET, administrator=False)
        assert second.user_id != first.user_id                    # the new user gets nothing of the earlier one

    run(database, scenario)


def test_a_login_gives_a_session_of_its_front_end_only(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=False, discord=True)
        assert owner.last_login is None
        app = await users.login(front_end="livekit", username="owner", password=SECRET)
        bot = await users.login(front_end="discord", username="owner")       # the Discord flag: no password
        assert app.id != bot.id and len(app.id) >= 32 and app.id not in repr(app)
        assert users.session(session_id=app.id, front_end="livekit") is app
        with pytest.raises(SessionEndedError):
            users.session(session_id=app.id, front_end="discord")
        with pytest.raises(SessionEndedError):
            users.session(session_id="unknown", front_end="livekit")
        found = users.account(user_id=owner.user_id)
        assert found is not None and found.last_login is not None
        ends: list[str] = []
        app.on_end(ends.append)
        users.logout(session=app)
        users.logout(session=app)
        assert ends == ["logout"] and app.ended and users.sessions(user_id=owner.user_id) == [bot]
        with pytest.raises(LoginRefusedError, match="administrator"):
            await users.login(front_end="console", username="owner", password=SECRET, administrator=True)
        assert len(users.sessions(user_id=owner.user_id)) == 1

    run(database, scenario)


def test_only_discord_and_only_with_the_flag_logs_in_without_a_password(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=False)
        for front_end, username, reason in (("discord", "owner", "does not have the Discord flag"),
                                            ("discord", "nobody", "no such user"),
                                            ("discord", "admin", "does not have the Discord flag"),
                                            ("livekit", "owner", "without a password"),
                                            ("console", "admin", "without a password")):
            with pytest.raises(LoginRefusedError, match=reason):
                await users.login(front_end=front_end, username=username)
        await users.set_discord(user_id=owner.user_id, discord=True)
        with pytest.raises(LoginRefusedError, match="without a password"):
            await users.login(front_end="livekit", username="owner")
        bot = await users.login(front_end="discord", username="owner")
        app = await users.login(front_end="livekit", username="owner", password=SECRET)
        await users.set_discord(user_id=owner.user_id, discord=False)       # it ends the Discord session only
        assert bot.ended and not app.ended

    run(database, scenario)


def test_a_wrong_password_and_an_unknown_username_give_the_same_answer_and_count(
        database: PostgresServer, caplog: pytest.LogCaptureFixture) -> None:
    async def scenario(users: Users, release: Release) -> None:
        await users.add(username="owner", password=SECRET, administrator=False)
        reasons = []
        for username, password in (("owner", "wrong-hunter2"), ("hunter2", SECRET), ("owner", "x" * 300)):
            with pytest.raises(LoginRefusedError) as refused:
                await users.login(front_end="livekit", username=username, password=password, address="a")
            reasons.append(str(refused.value))
        assert len(set(reasons)) == 1
        with pytest.raises(LoginBlockedError) as blocked:
            await users.login(front_end="livekit", username="owner", password=SECRET, address="a")
        assert 0 < blocked.value.retry_after_s <= 60
        await users.login(front_end="livekit", username="owner", password=SECRET, address="b")

    run(database, scenario)
    assert "hunter2" not in caplog.text and SECRET not in caplog.text


def test_a_flood_of_logins_at_the_same_time_gets_no_more_checks_than_the_limit(
        database: PostgresServer, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(users: Users, release: Release) -> None:
        await users.add(username="owner", password=SECRET, administrator=False)
        results = await asyncio.gather(*(users.login(front_end="livekit", username="owner", password="wrong",
                                                     address="a") for _ in range(30)), return_exceptions=True)
        kinds = [type(result) for result in results]
        assert kinds.count(LoginRefusedError) == 3                           # the limit of the address
        assert set(kinds) == {LoginRefusedError, LoginBlockedError, LoginUnavailableError}
        assert kinds.count(LoginUnavailableError) == 20

    monkeypatch.setattr(users_module, "LOGIN_QUEUE_MAX", 10)
    run(database, scenario)


def test_the_own_password_needs_the_current_one_and_ends_the_other_sessions(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=False)
        session = await users.login(front_end="livekit", username="owner", password=SECRET)
        other = await users.login(front_end="livekit", username="owner", password=SECRET)
        with pytest.raises(PasswordRefusedError):
            await users.change_password(session=session, current=SECRET, new="short")
        for _ in range(3):
            with pytest.raises(LoginRefusedError):
                await users.change_password(session=session, current="wrong", new="a-new-long-secret", address="a")
        with pytest.raises(LoginBlockedError):                                 # a wrong one counts as a login
            await users.change_password(session=session, current=SECRET, new="a-new-long-secret", address="a")
        assert not other.ended
        await users.change_password(session=session, current=SECRET, new="a-new-long-secret", address="b")
        assert other.ended and not session.ended and users.sessions(user_id=owner.user_id) == [session]
        assert await can_log_in(users, "owner", "a-new-long-secret")
        assert not await can_log_in(users, "owner", SECRET)
        users.logout(session=session)
        with pytest.raises(SessionEndedError):
            await users.change_password(session=session, current="a-new-long-secret", new="one-more-long-secret")

    run(database, scenario)


def test_an_administrator_sets_a_password_and_ends_each_session(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=False, discord=True)
        sessions = [await users.login(front_end="livekit", username="owner", password=SECRET),
                    await users.login(front_end="discord", username="owner")]
        with pytest.raises(PasswordRefusedError):
            await users.set_password(user_id=owner.user_id, password="owner-owner-owner")
        assert not any(session.ended for session in sessions)
        await users.set_password(user_id=owner.user_id, password="a-new-long-secret")
        assert all(session.ended for session in sessions)
        assert await can_log_in(users, "owner", "a-new-long-secret")

    run(database, scenario)


def test_a_session_ends_after_its_time_or_stays(database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        await users.add(username="owner", password=SECRET, administrator=False)
        unused = await users.login(front_end="livekit", username="owner", password=SECRET)
        used = await users.login(front_end="livekit", username="owner", password=SECRET)
        for session in (unused, used):
            session.end_after(0.1, "no Hello")
        used.keep()
        await asyncio.sleep(0.2)
        assert unused.ended and not used.ended

    run(database, scenario)


def test_without_the_database_each_login_and_change_is_refused_and_a_session_goes_on(
        database: PostgresServer) -> None:
    async def scenario(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=False, discord=True)
        session = await users.login(front_end="livekit", username="owner", password=SECRET)
        await asyncio.to_thread(database.stop)
        with pytest.raises(LoginUnavailableError):
            await users.login(front_end="livekit", username="owner", password=SECRET)
        with pytest.raises(LoginUnavailableError):
            await users.login(front_end="discord", username="owner")
        with pytest.raises(DatabaseUnavailableError):
            await users.set_setting(user_id=owner.user_id, name="agent", value="claude")
        with pytest.raises(DatabaseUnavailableError):
            await users.delete(user_id=owner.user_id)
        assert users.setting(user_id=owner.user_id, name="agent") is None
        assert users.session(session_id=session.id, front_end="livekit") is session and not session.ended
        await asyncio.to_thread(database.start)
        await users.login(front_end="livekit", username="owner", password=SECRET)
        assert await can_log_in(users, "owner", SECRET)

    run(database, scenario)


def test_a_deletion_locks_the_account_at_once_and_tries_again_until_the_data_is_gone(
        database: PostgresServer) -> None:
    ids: list[str] = []

    async def scenario(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=True, discord=True)
        ids.append(owner.user_id)
        await users.set_setting(user_id=owner.user_id, name="agent", value="claude")
        session = await users.login(front_end="livekit", username="owner", password=SECRET)
        release.error = DeletionWaitsError("the Agent Broker is not reachable")
        await users.delete(user_id=owner.user_id)
        assert session.ended and not users.is_administrator(user_id=owner.user_id)
        assert users.setting(user_id=owner.user_id, name="agent") is None
        with pytest.raises(LoginRefusedError):
            await users.login(front_end="livekit", username="owner", password=SECRET)
        with pytest.raises(LoginRefusedError):
            await users.login(front_end="discord", username="owner")
        with pytest.raises(UsernameTakenError):
            await users.add(username="owner", password=SECRET, administrator=False)
        with pytest.raises(AccountChangeRefusedError):
            await users.set_password(user_id=owner.user_id, password="a-new-long-secret")
        release.error = RuntimeError("an error of the program")              # it does not end the tries
        await asyncio.sleep(0.25)
        locked = users.account(user_id=owner.user_id)
        assert locked is not None and locked.deleting

    async def after_the_restart(users: Users, release: Release) -> None:
        await until(lambda: not users.known(username="owner"))
        assert release.released == ids

    run(database, scenario)
    run(database, after_the_restart)


def test_the_settings_and_the_accounts_stay_after_a_restart(database: PostgresServer) -> None:
    async def first(users: Users, release: Release) -> None:
        owner = await users.add(username="owner", password=SECRET, administrator=False)
        await users.set_administrator(user_id=owner.user_id, administrator=True)
        await users.set_discord(user_id=owner.user_id, discord=True)
        for name, value in (("agent", "claude"), ("agent", "opencode"), ("guard_phrase", "x"), ("guard_phrase", None)):
            await users.set_setting(user_id=owner.user_id, name=name, value=value)

    async def second(users: Users, release: Release) -> None:
        owner = next(account for account in users.accounts() if account.username == "owner")
        assert owner.administrator and owner.discord
        assert users.setting(user_id=owner.user_id, name="agent") == "opencode"
        assert users.setting(user_id=owner.user_id, name="guard_phrase") is None

    run(database, first)
    run(database, second)
