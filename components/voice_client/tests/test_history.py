"""CI tests of the history store: the conversation entries of all conversations in PostgreSQL."""
import asyncio
from collections.abc import Awaitable, Callable

import pytest
from postgres_server import PostgresServer
from store_rig import open_database

from gustav_voice_code_voice_client.accounts import AccountStore
from gustav_voice_code_voice_client.database import Database
from gustav_voice_code_voice_client.history import HistoryChannel, HistoryEntry, HistoryStore
from gustav_voice_code_voice_client.outputs import TEXT_MODE, VOICE_MODE, Output, OutputKind
from gustav_voice_code_voice_client.speech_filters import DEFAULT_NAMES, FilterContext, SpeechFilters
from gustav_voice_code_voice_client.timing import SpokenWord

EN = FilterContext(language="en", code_omitted="code omitted")

NOW = 1_796_000_000.0           # 2026-11-30 UTC
DAY = 86400.0
APP = "livekit"


def run(server: PostgresServer, scenario: Callable[[Database, str, str], Awaitable[None]]) -> None:
    """Run a scenario with the open database and the IDs of two users."""
    async def main() -> None:
        async with open_database(server=server) as opened:
            accounts = AccountStore(database=opened)
            ids = [(await accounts.add(username=name, administrator=False, password_hash="x")).user_id
                   for name in ("first", "second")]
            await scenario(opened, *ids)
    asyncio.run(main())


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def test_the_store_gives_the_last_entries_of_one_conversation_the_oldest_first(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        clock = Clock()
        store = HistoryStore(database=opened, clock=clock)
        assert await store.last(front_end=APP, user_id=app, count=5) == []
        ids = []
        for number in range(6):
            clock.now = NOW + number
            entry_id = await store.add(entry=HistoryEntry(front_end=APP, user_id=app, kind="reply", text=f"reply {number}",
                                                     agent="claude", language="en", agent_session="ses_1",
                                                     agent_chat="chat_1", command_id=f"cmd_{number}"))
            assert entry_id is not None
            ids.append(entry_id)
            await store.add(entry=HistoryEntry(front_end=APP, user_id=other, kind="typed", text=f"other {number}",
                                               agent="opencode"))
        assert ids == sorted(ids) and len(set(ids)) == 6                    # the IDs give the order
        last = await store.last(front_end=APP, user_id=app, count=4)
        assert [entry.text for entry in last] == ["reply 2", "reply 3", "reply 4", "reply 5"]
        assert [entry.id for entry in last] == ids[2:]
        assert last[-1] == HistoryEntry(front_end=APP, user_id=app, kind="reply", text="reply 5", agent="claude", language="en",
                                        agent_session="ses_1", agent_chat="chat_1", command_id="cmd_5",
                                        time="2026-11-30T00:53:25.000+00:00", id=ids[5])
        assert [entry.text for entry in await store.last(front_end=APP, user_id=other, count=50)] == [
            f"other {number}" for number in range(6)]
        assert await store.entry(front_end=APP, user_id=app, entry_id=ids[5]) == last[-1]
        assert await store.entry(front_end=APP, user_id=other, entry_id=ids[5]) is None      # an entry of another conversation
        assert await store.entry(front_end=APP, user_id=app, entry_id=9999) is None

    run(server=database, scenario=scenario)


def test_the_cleanup_deletes_the_entries_older_than_the_retention(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        clock = Clock()
        store = HistoryStore(database=opened, clock=clock)
        for age_days in (40, 31, 29, 1):
            clock.now = NOW - age_days * DAY
            await store.add(entry=HistoryEntry(front_end=APP, user_id=app, kind="notice", text=f"{age_days} days", agent="claude"))
        clock.now = NOW
        assert await store.delete_older(retention_days=30) == 2
        assert [entry.text for entry in await store.last(front_end=APP, user_id=app, count=50)] == ["29 days", "1 days"]
        assert await store.delete_older(retention_days=30) == 0

    run(server=database, scenario=scenario)


def test_the_channel_history_stores_inputs_replies_and_notices_with_their_original_texts(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        store = HistoryStore(database=opened, clock=Clock())
        channel = HistoryChannel(store=store, front_end=APP, user_id=app, agent_session=lambda: "ses_1",
                                 agent_chat=lambda: None)
        loop = asyncio.get_running_loop()
        outputs = [
            Output(OutputKind.INPUT, "git push", "en", mode=VOICE_MODE, original="git push, do it", agent="claude",
                   entry=loop.create_future()),
            Output(OutputKind.INPUT, "run the tests", "en", mode=TEXT_MODE, agent="claude",
                   entry=loop.create_future()),
            Output(OutputKind.REPLY, "Pushed.\n\n```\nmain -> main\n```", "en", command_id="cmd_1", agent="claude",
                   entry=loop.create_future()),
            Output(OutputKind.NOTICE, "The agent stopped.", "en", notice_kind="lifecycle", agent="claude",
                   entry=loop.create_future())]
        for kind in (OutputKind.MESSAGE, OutputKind.CUE, OutputKind.SOUND):
            assert not channel.accepts(Output(kind, "a text"))              # no cue, no message, no sound
        for output in outputs:
            assert channel.accepts(output)
            await (await channel.prepare(output))()
        entries = await store.last(front_end=APP, user_id=app, count=50)
        assert [(e.kind, e.text, e.original, e.notice_kind, e.command_id) for e in entries] == [
            ("spoken", "git push", "git push, do it", None, None),
            ("typed", "run the tests", None, None, None),
            ("reply", "Pushed.\n\n```\nmain -> main\n```", None, None, "cmd_1"),
            ("notice", "The agent stopped.", None, "lifecycle", None)]
        assert all((e.agent, e.agent_session, e.agent_chat, e.language) == ("claude", "ses_1", None, "en")
                   for e in entries)
        # Each output gets the ID of its entry, for a channel that sends the entry to a front end.
        assert [output.entry.result() for output in outputs if output.entry is not None] == [e.id for e in entries]

    run(server=database, scenario=scenario)


def test_a_failure_of_the_database_gives_no_entry_id_and_does_not_stop_the_output(
        database: PostgresServer, caplog: pytest.LogCaptureFixture) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        store = HistoryStore(database=opened, clock=Clock())
        channel = HistoryChannel(store=store, front_end=APP, user_id=app, agent_session=lambda: None,
                                 agent_chat=lambda: None)
        await asyncio.to_thread(database.stop)
        output = Output(OutputKind.REPLY, "Pushed.", "en", agent="claude",
                        entry=asyncio.get_running_loop().create_future())
        await (await channel.prepare(output))()
        assert output.entry is not None and output.entry.result() is None
        assert await store.last(front_end=APP, user_id=app, count=5) == []
        assert await store.entry(front_end=APP, user_id=app, entry_id=1) is None
        await asyncio.to_thread(database.start)
        after = Output(OutputKind.REPLY, "After.", "en", agent="claude",
                       entry=asyncio.get_running_loop().create_future())
        await (await channel.prepare(after))()
        assert after.entry is not None and after.entry.result() is not None         # the store works again
        assert [e.text for e in await store.last(front_end=APP, user_id=app, count=5)] == ["After."]

    run(server=database, scenario=scenario)
    assert "did not store a reply" in caplog.text


def test_a_text_that_the_database_cannot_hold_is_cleaned(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        store = HistoryStore(database=opened, clock=Clock())
        await store.add(entry=HistoryEntry(front_end=APP, user_id=app, kind="reply", text="half \ud83d and\x00 more",
                                           agent="claude"))
        entry, = await store.last(front_end=APP, user_id=app, count=5)
        assert entry.text.startswith("half ") and entry.text.endswith(" and more")

    run(server=database, scenario=scenario)


def test_an_entry_of_a_deleted_user_is_not_stored(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        store, accounts = HistoryStore(database=opened), AccountStore(database=opened)
        entry = HistoryEntry(front_end=APP, user_id=app, kind="reply", text="late", agent="claude")
        assert await store.add(entry=entry) is not None
        await accounts.start_deletion(user_id=app)
        assert await store.last(front_end=APP, user_id=app, count=5) == []         # the history goes at once
        assert await store.add(entry=entry) is None
        await accounts.remove(user_id=app)
        assert await store.add(entry=entry) is None

    run(server=database, scenario=scenario)


def test_the_words_of_a_speech_go_to_the_entry_of_the_conversation(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        store = HistoryStore(database=opened, clock=Clock())
        words = (SpokenWord(start=0, end=3, text_start=2, text_end=5, start_ms=0, end_ms=200),
                 SpokenWord(start=4, end=9, text_start=8, text_end=13, start_ms=250, end_ms=700))
        entry_id = await store.add(entry=HistoryEntry(front_end=APP, user_id=app, kind="reply", text="**New** reply",
                                                      agent="claude", spoken_text="New reply"))
        assert entry_id is not None
        assert await store.set_spoken_words(front_end=APP, user_id=app, entry_id=entry_id, words=words)
        assert not await store.set_spoken_words(front_end=APP, user_id=other, entry_id=entry_id, words=words)
        new = await store.entry(front_end=APP, user_id=app, entry_id=entry_id)
        assert new is not None and (new.spoken_text, new.spoken_words) == ("New reply", words)

    run(server=database, scenario=scenario)


def test_the_channel_history_stores_the_spoken_text_of_a_reply(database: PostgresServer) -> None:
    async def scenario(opened: Database, app: str, other: str) -> None:
        store = HistoryStore(database=opened, clock=Clock())
        channel = HistoryChannel(store=store, front_end=APP, user_id=app, agent_session=lambda: None, agent_chat=lambda: None)
        output = Output(OutputKind.REPLY, "See `src/main.py`.", "en", agent="claude",
                        spoken=SpeechFilters.of(DEFAULT_NAMES).apply(text="See `src/main.py`.", context=EN),
                        entry=asyncio.get_running_loop().create_future())
        await (await channel.prepare(output))()
        entry, = await store.last(front_end=APP, user_id=app, count=5)
        assert (entry.text, entry.spoken_text, entry.spoken_words) == ("See `src/main.py`.", "See main.", None)

    run(server=database, scenario=scenario)
