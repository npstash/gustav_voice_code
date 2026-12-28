"""CI tests of the stored state of the conversations."""
import asyncio
from collections.abc import Awaitable, Callable

import pytest
from postgres_server import PostgresServer
from store_rig import open_database

from gustav_voice_code_voice_client.accounts import AccountStore
from gustav_voice_code_voice_client.database import Database
from gustav_voice_code_voice_client.state import ConversationState


def run(server: PostgresServer, scenario: Callable[[Database, AccountStore], Awaitable[None]]) -> None:
    async def main() -> None:
        async with open_database(server=server) as opened:
            await scenario(opened, AccountStore(database=opened))
    asyncio.run(main())


async def loaded(opened: Database, front_end: str, user_id: str) -> tuple[str | None, dict[str, str]]:
    state = ConversationState(database=opened, front_end=front_end, user_id=user_id)
    await state.load()
    return state.agent, state.sessions


def test_each_conversation_has_its_own_entry(database: PostgresServer) -> None:
    async def scenario(opened: Database, accounts: AccountStore) -> None:
        first = (await accounts.add(username="first", administrator=False, password_hash="x")).user_id
        second = (await accounts.add(username="second", administrator=False, password_hash="x")).user_id
        assert await loaded(opened=opened, front_end="discord", user_id=first) == (None, {})
        state = ConversationState(database=opened, front_end="discord", user_id=first)
        state.agent, state.sessions = "claude", {"claude": "ses_1", "opencode": "ses_2"}
        await state.save()
        other = ConversationState(database=opened, front_end="livekit", user_id=first)
        other.sessions = {"opencode": "ses_3"}
        await other.save()
        state.sessions.pop("claude")
        await state.save()                                      # a session that is gone is not stored any more
        assert await loaded(opened=opened, front_end="discord", user_id=first) == ("claude", {"opencode": "ses_2"})
        assert await loaded(opened=opened, front_end="livekit", user_id=first) == (None, {"opencode": "ses_3"})
        assert await loaded(opened=opened, front_end="discord", user_id=second) == (None, {})
    run(server=database, scenario=scenario)


def test_a_deleted_user_gets_no_entry(database: PostgresServer) -> None:
    async def scenario(opened: Database, accounts: AccountStore) -> None:
        user_id = (await accounts.add(username="first", administrator=False, password_hash="x")).user_id
        state = ConversationState(database=opened, front_end="livekit", user_id=user_id)
        state.agent, state.sessions = "claude", {"claude": "ses_1"}
        await state.save()
        await accounts.start_deletion(user_id=user_id)
        await state.save()                                      # the conversation closes after the deletion
        assert await loaded(opened=opened, front_end="livekit", user_id=user_id) == (None, {})
        await accounts.remove(user_id=user_id)
        await state.save()
        assert await loaded(opened=opened, front_end="livekit", user_id=user_id) == (None, {})
    run(server=database, scenario=scenario)


def test_a_failed_write_gives_a_warning_and_the_next_write_has_all(database: PostgresServer,
                                                                   caplog: pytest.LogCaptureFixture) -> None:
    async def scenario(opened: Database, accounts: AccountStore) -> None:
        user_id = (await accounts.add(username="first", administrator=False, password_hash="x")).user_id
        state = ConversationState(database=opened, front_end="livekit", user_id=user_id)
        state.sessions = {"claude": "ses_1"}
        await asyncio.to_thread(database.stop)
        await state.save()
        await asyncio.to_thread(database.start)
        assert "are not stored" in caplog.text
        state.sessions["opencode"] = "ses_2"
        await state.save()
        assert await loaded(opened=opened, front_end="livekit", user_id=user_id) == (
            None, {"claude": "ses_1", "opencode": "ses_2"})
    run(server=database, scenario=scenario)
