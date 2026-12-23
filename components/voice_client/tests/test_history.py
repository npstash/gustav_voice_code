"""CI tests of the history store: the conversation entries of all conversations in one SQLite file."""
import asyncio
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from gustav_voice_code_voice_client.history import HistoryChannel, HistoryEntry, HistoryStore
from gustav_voice_code_voice_client.outputs import TEXT_MODE, VOICE_MODE, EntryKey, Output, OutputKind
from gustav_voice_code_voice_client.timing import SpokenWord

NOW = 1_796_000_000.0           # 2026-11-30 UTC
DAY = 86400.0
APP, OTHER = "livekit/user-1", "livekit/user-2"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def test_the_store_gives_the_last_entries_of_one_conversation_the_oldest_first(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = Clock()
        store = HistoryStore(path=tmp_path / "state" / "history.sqlite", clock=clock)
        assert await store.last(conversation=APP, count=5) == []           # no file yet
        ids = []
        for number in range(6):
            clock.now = NOW + number
            key = await store.add(entry=HistoryEntry(conversation=APP, kind="reply", text=f"reply {number}",
                                                     agent="claude", language="en", agent_session="ses_1",
                                                     agent_chat="chat_1", command_id=f"cmd_{number}"))
            ids.append(key.id)
            await store.add(entry=HistoryEntry(conversation=OTHER, kind="typed", text=f"other {number}",
                                               agent="opencode"))
        assert ids == sorted(ids) and len(set(ids)) == 6                    # the IDs give the order
        last = await store.last(conversation=APP, count=4)
        assert [entry.text for entry in last] == ["reply 2", "reply 3", "reply 4", "reply 5"]
        assert [entry.id for entry in last] == ids[2:]
        assert last[-1] == HistoryEntry(conversation=APP, kind="reply", text="reply 5", agent="claude", language="en",
                                        agent_session="ses_1", agent_chat="chat_1", command_id="cmd_5",
                                        time="2026-11-30T00:53:25.000+00:00", id=ids[5])
        assert [entry.text for entry in await store.last(conversation=OTHER, count=50)] == [
            f"other {number}" for number in range(6)]
        assert await store.entry(conversation=APP, entry_id=ids[5]) == last[-1]
        assert await store.entry(conversation=OTHER, entry_id=ids[5]) is None      # an entry of another conversation
        assert await store.entry(conversation=APP, entry_id=9999) is None
        path = tmp_path / "state" / "history.sqlite"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600                   # only the process user reads it
        connection = sqlite3.connect(path)
        try:
            assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone() == ("2",)
        finally:
            connection.close()
        await store.close()

    asyncio.run(scenario())


def test_a_read_makes_no_history_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                      caplog: pytest.LogCaptureFixture) -> None:
    """A file that a read makes has the mode of the process, not the mode of the history file."""
    is_file = Path.is_file
    checks: list[Path] = []

    def gone_after_the_check(self: Path) -> bool:
        """The file gets another name between the first check of the read and its open."""
        checks.append(self)
        return len(checks) == 1 or is_file(self)

    async def scenario() -> None:
        path = tmp_path / "history.sqlite"
        store = HistoryStore(path=path)
        monkeypatch.setattr(Path, "is_file", gone_after_the_check)
        assert await store.last(conversation=APP, count=5) == [] and not path.exists()
        assert checks[0] == path and not caplog.records                     # no ERROR: there is no history
        monkeypatch.undo()
        await store.add(entry=HistoryEntry(conversation=APP, kind="reply", text="first", agent="claude"))
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert [entry.text for entry in await store.last(conversation=APP, count=5)] == ["first"]
        await store.close()

    earlier = os.umask(0o022)
    try:
        asyncio.run(scenario())
    finally:
        os.umask(earlier)


def test_the_cleanup_deletes_the_entries_older_than_the_retention(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = Clock()
        store = HistoryStore(path=tmp_path / "history.sqlite", clock=clock)
        for age_days in (40, 31, 29, 1):
            clock.now = NOW - age_days * DAY
            await store.add(entry=HistoryEntry(conversation=APP, kind="notice", text=f"{age_days} days", agent="claude"))
        clock.now = NOW
        assert await store.delete_older(retention_days=30) == 2
        assert [entry.text for entry in await store.last(conversation=APP, count=50)] == ["29 days", "1 days"]
        assert await store.delete_older(retention_days=30) == 0
        await store.close()

    asyncio.run(scenario())


def test_the_channel_history_stores_inputs_replies_and_notices_with_their_original_texts(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = HistoryStore(path=tmp_path / "history.sqlite", clock=Clock())
        channel = HistoryChannel(store=store, conversation=APP, agent_session=lambda: "ses_1",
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
        entries = await store.last(conversation=APP, count=50)
        assert [(e.kind, e.text, e.original, e.notice_kind, e.command_id) for e in entries] == [
            ("spoken", "git push", "git push, do it", None, None),
            ("typed", "run the tests", None, None, None),
            ("reply", "Pushed.\n\n```\nmain -> main\n```", None, None, "cmd_1"),
            ("notice", "The agent stopped.", None, "lifecycle", None)]
        assert all((e.agent, e.agent_session, e.agent_chat, e.language) == ("claude", "ses_1", None, "en")
                   for e in entries)
        # Each output gets the ID of its entry, for a channel that sends the entry to a front end.
        assert [output.entry.result() for output in outputs if output.entry is not None] == [e.key for e in entries]
        await store.close()

    asyncio.run(scenario())


def test_a_failure_of_the_store_gives_no_entry_id_and_does_not_stop_the_output(tmp_path: Path) -> None:
    async def scenario() -> None:
        folder = tmp_path / "history.sqlite"
        folder.mkdir()                                                       # the file cannot be made
        store = HistoryStore(path=folder, clock=Clock())
        channel = HistoryChannel(store=store, conversation=APP, agent_session=lambda: None, agent_chat=lambda: None)
        output = Output(OutputKind.REPLY, "Pushed.", "en", agent="claude",
                        entry=asyncio.get_running_loop().create_future())
        await (await channel.prepare(output))()
        assert output.entry is not None and output.entry.result() is None
        await store.close()

    asyncio.run(scenario())


def test_each_failure_of_a_store_gives_the_output_an_answer(tmp_path: Path) -> None:
    """A text that SQLite cannot store: without an answer, the channel that waits for the ID stops for ever."""
    async def scenario() -> None:
        store = HistoryStore(path=tmp_path / "history.sqlite", clock=Clock())
        channel = HistoryChannel(store=store, conversation=APP, agent_session=lambda: None, agent_chat=lambda: None)
        output = Output(OutputKind.REPLY, "half \ud83d", "en", agent="claude",
                        entry=asyncio.get_running_loop().create_future())
        await (await channel.prepare(output))()
        assert output.entry is not None and output.entry.done() and output.entry.result() is None
        await store.close()

    asyncio.run(scenario())


def test_a_damaged_file_gets_another_name_and_a_new_file_starts(tmp_path: Path,
                                                               caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> None:
        for first in ("write", "read"):
            folder = tmp_path / first
            folder.mkdir()
            path = folder / "history.sqlite"
            path.write_bytes(b"this is no database " * 500)
            store = HistoryStore(path=path, clock=Clock())
            if first == "read":
                assert await store.last(conversation=APP, count=5) == []
            entry = HistoryEntry(conversation=APP, kind="reply", text="after", agent="claude")
            assert await store.add(entry=entry) == EntryKey(generation=1, id=1)
            assert [e.text for e in await store.last(conversation=APP, count=5)] == ["after"]
            aside = folder / "history.sqlite.damaged-20261130-005320"
            assert aside.read_bytes().startswith(b"this is no database")
            assert await store.add(entry=entry) == EntryKey(generation=1, id=2)               # the new file stays
            await store.close()

    with caplog.at_level("ERROR", logger="voice_code"):
        asyncio.run(scenario())
    assert sum("is damaged" in record.getMessage() for record in caplog.records) == 2


V1_SCHEMA = """
CREATE TABLE entry (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL,
    text TEXT NOT NULL, original TEXT, language TEXT, notice_kind TEXT, agent TEXT NOT NULL, agent_session TEXT,
    agent_chat TEXT, command_id TEXT
);
CREATE INDEX entry_conversation ON entry (conversation, id);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO meta (key, value) VALUES ('schema_version', '1');
INSERT INTO entry (conversation, time, kind, text, agent) VALUES ('livekit/user-1', '2026-11-29T00:00:00.000+00:00',
    'reply', 'an old reply', 'claude');
"""


def test_a_file_of_schema_version_1_gets_the_columns_of_version_2_when_the_store_opens(tmp_path: Path) -> None:
    """The old entries keep empty spoken texts and words; a new entry has them."""
    async def scenario() -> None:
        path = tmp_path / "history.sqlite"
        connection = sqlite3.connect(path)
        connection.executescript(V1_SCHEMA)
        connection.close()
        store = HistoryStore(path=path, clock=Clock())
        await store.open()
        connection = sqlite3.connect(path)
        try:
            assert connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone() == ("2",)
            columns = [row[1] for row in connection.execute("PRAGMA table_info(entry)").fetchall()]
            assert columns[-2:] == ["spoken_text", "spoken_words"]
        finally:
            connection.close()
        old, = await store.last(conversation=APP, count=5)
        assert (old.text, old.spoken_text, old.spoken_words) == ("an old reply", None, None)
        words = (SpokenWord(start=0, end=3, start_ms=0, end_ms=200), SpokenWord(start=4, end=9, start_ms=250, end_ms=700))
        key = await store.add(entry=HistoryEntry(conversation=APP, kind="reply", text="**New** reply", agent="claude",
                                                 spoken_text="New reply"))
        assert key.id == 2
        assert await store.set_spoken_words(conversation=APP, entry_id=key.id, words=words)
        assert not await store.set_spoken_words(conversation=OTHER, entry_id=key.id, words=words)   # not its entry
        new = await store.entry(conversation=APP, entry_id=key.id)
        assert new is not None and (new.spoken_text, new.spoken_words) == ("New reply", words)
        await store.open()                                                   # a second open changes nothing
        assert await store.entry(conversation=APP, entry_id=1) == old
        await store.close()

    asyncio.run(scenario())


def test_the_channel_history_stores_the_spoken_text_of_a_reply(tmp_path: Path) -> None:
    async def scenario() -> None:
        store = HistoryStore(path=tmp_path / "history.sqlite", clock=Clock())
        channel = HistoryChannel(store=store, conversation=APP, agent_session=lambda: None, agent_chat=lambda: None)
        output = Output(OutputKind.REPLY, "See `main.py`.", "en", agent="claude", spoken_text="See main.",
                        entry=asyncio.get_running_loop().create_future())
        await (await channel.prepare(output))()
        entry, = await store.last(conversation=APP, count=5)
        assert (entry.text, entry.spoken_text, entry.spoken_words) == ("See `main.py`.", "See main.", None)
        await store.close()

    asyncio.run(scenario())
