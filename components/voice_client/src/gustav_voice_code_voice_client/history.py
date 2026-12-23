"""The history store: the conversation entries of all conversations in one SQLite file (REQ-183 to REQ-185).

A conversation entry is a spoken command, a typed command, a reply or a notice. A reply and a notice have their
spoken text, and the times of their spoken words when their speech ended. One writer thread writes.
Each read uses its own connection. The file uses the write-ahead log, and only the process user can read it.
A damaged file gets another name, and a new file starts. A file of an earlier schema version gets the new
columns when the store opens.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import sqlite3
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.outputs import TEXT_MODE, Delivery, EntryKey, Output, OutputKind
from gustav_voice_code_voice_client.timing import SpokenWord, words_json, words_of_json

log = logs.get("watchdog")

CLEANUP_INTERVAL_S = 24 * 3600        # HISTORY_CLEANUP_INTERVAL
FILE_MODE = 0o600
SCHEMA_VERSION = "2"
NO_FILE = -1                          # the inode of a file that does not exist
SPOKEN, TYPED, REPLY, NOTICE = "spoken", "typed", "reply", "notice"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation TEXT NOT NULL,
    time TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    original TEXT,
    language TEXT,
    notice_kind TEXT,
    agent TEXT NOT NULL,
    agent_session TEXT,
    agent_chat TEXT,
    command_id TEXT,
    spoken_text TEXT,
    spoken_words TEXT
);
CREATE INDEX IF NOT EXISTS entry_conversation ON entry (conversation, id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# The columns that each schema version after 1 adds. The store adds them to a file of an earlier version.
_ADDED_COLUMNS: dict[str, tuple[str, ...]] = {"2": ("spoken_text TEXT", "spoken_words TEXT")}
_COLUMNS = ("id, conversation, time, kind, text, original, language, notice_kind, agent, agent_session, agent_chat, "
            "command_id, spoken_text, spoken_words")


@dataclass(frozen=True)
class HistoryEntry:
    """One conversation entry. ``id`` is 0 for an entry that is not stored yet."""
    conversation: str
    kind: str                       # spoken, typed, reply or notice
    text: str
    agent: str
    original: str | None = None
    language: str | None = None
    notice_kind: str | None = None
    agent_session: str | None = None
    agent_chat: str | None = None
    command_id: str | None = None
    spoken_text: str | None = None                      # reply and notice: the text after the speech filters
    spoken_words: tuple[SpokenWord, ...] | None = None  # the words that were spoken, with their times
    time: str = ""                  # UTC, ISO 8601 with milliseconds; the store sets it
    id: int = 0
    generation: int = 0             # the generation of the file of the entry

    @property
    def key(self) -> EntryKey:
        return EntryKey(generation=self.generation, id=self.id)


def entry_kind(output: Output) -> str:
    """The kind of the conversation entry of an output."""
    if output.kind is OutputKind.INPUT:
        return TYPED if output.mode == TEXT_MODE else SPOKEN
    return REPLY if output.kind is OutputKind.REPLY else NOTICE


def iso_time(seconds: float) -> str:
    """A time as UTC, ISO 8601 with milliseconds."""
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")


def is_damage(exc: sqlite3.Error) -> bool:
    """True if SQLite tells that the file is damaged or no database, and not e.g. that the disk is full."""
    return type(exc) is sqlite3.DatabaseError


class HistoryStore:
    """The SQLite file of the history. ``add`` and ``delete_older`` run on the one writer thread."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = path
        self._clock = clock
        self._generation = 0               # a new one for each new file after a damage
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="history")
        self._write_connection: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT, FILE_MODE))
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _writing(self) -> sqlite3.Connection:
        """The connection of the writer thread. The first use makes the file and the tables, or adds the columns
        of the schema version to a file of an earlier version."""
        if self._write_connection is None:
            connection = self._connect()
            try:
                connection.executescript(_SCHEMA)
                connection.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                                   (SCHEMA_VERSION,))
                self._migrate(connection=connection)
                connection.commit()
            except sqlite3.Error:
                connection.close()
                raise
            self._write_connection = connection
        return self._write_connection

    def _migrate(self, connection: sqlite3.Connection) -> None:
        """Add the columns of each schema version after the version of the file, and set the version."""
        row = connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        version = str(row[0]) if row else SCHEMA_VERSION
        if version == SCHEMA_VERSION:
            return
        present = {str(column[1]) for column in connection.execute("PRAGMA table_info(entry)").fetchall()}
        for target, columns in _ADDED_COLUMNS.items():
            if int(target) <= int(version):
                continue
            for column in columns:
                if column.split()[0] not in present:
                    connection.execute(f"ALTER TABLE entry ADD COLUMN {column}")
        connection.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (SCHEMA_VERSION,))
        log.info("The history file %s has the schema version %s now (was %s)", self.path, SCHEMA_VERSION, version)

    def _inode(self) -> int:
        try:
            return self.path.stat().st_ino
        except OSError:
            return NO_FILE

    # --- on the writer thread -----------------------------------------------------------------

    def _set_aside(self, inode: int, why: str) -> None:
        """Give the damaged file another name. ``inode``: the file that the failed call used; a file that
        another call made since then stays."""
        if inode == NO_FILE or inode != self._inode():
            return
        self._close()
        stamp = datetime.fromtimestamp(self._clock(), UTC).strftime("%Y%m%d-%H%M%S")
        aside = self.path.with_name(f"{self.path.name}.damaged-{stamp}")
        log.error("The history file %s is damaged: %s; it is now %s and a new file starts", self.path, why, aside)
        os.replace(self.path, aside)
        self._generation += 1
        for suffix in ("-wal", "-shm"):                     # they belong to the damaged file
            part = self.path.with_name(self.path.name + suffix)
            if part.exists():
                os.replace(part, aside.with_name(aside.name + suffix))

    def _write[T](self, work: Callable[[], T]) -> T:
        """Run a write. After a damage of the file, run it one time more with a new file."""
        inode = self._inode()
        try:
            return work()
        except sqlite3.Error as exc:
            if not is_damage(exc=exc):
                if self._write_connection is not None:
                    self._write_connection.rollback()
                raise
            self._set_aside(inode=inode, why=str(exc))
        return work()

    def _add(self, entry: HistoryEntry) -> EntryKey:
        connection = self._writing()
        cursor = connection.execute(
            "INSERT INTO entry (conversation, time, kind, text, original, language, notice_kind, agent, "
            "agent_session, agent_chat, command_id, spoken_text, spoken_words) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entry.conversation, entry.time or iso_time(seconds=self._clock()), entry.kind, entry.text,
             entry.original, entry.language, entry.notice_kind, entry.agent, entry.agent_session, entry.agent_chat,
             entry.command_id, entry.spoken_text,
             words_json(entry.spoken_words) if entry.spoken_words is not None else None))
        connection.commit()
        return EntryKey(generation=self._generation, id=int(cursor.lastrowid or 0))

    def _set_spoken_words(self, conversation: str, entry_id: int, words: Sequence[SpokenWord]) -> bool:
        connection = self._writing()
        cursor = connection.execute("UPDATE entry SET spoken_words = ? WHERE conversation = ? AND id = ?",
                                    (words_json(words), conversation, entry_id))
        connection.commit()
        return cursor.rowcount > 0

    def _delete_older(self, limit: str) -> int:
        connection = self._writing()
        cursor = connection.execute("DELETE FROM entry WHERE time < ?", (limit,))
        connection.commit()
        return cursor.rowcount

    def _close(self) -> None:
        connection, self._write_connection = self._write_connection, None
        if connection is not None:
            with contextlib.suppress(sqlite3.Error):
                connection.close()

    # --- a read, in its own connection ----------------------------------------------------------

    def _read(self, where: str, values: tuple[str | int, ...], count: int) -> list[HistoryEntry]:
        """The last ``count`` entries that agree with the SQL condition ``where``, the oldest first."""
        while True:
            generation = self._generation
            entries = self._read_file(where=where, values=values, count=count, generation=generation)
            if generation == self._generation:      # else a new file started during the read
                return entries

    def _read_file(self, where: str, values: tuple[str | int, ...], count: int,
                   generation: int) -> list[HistoryEntry]:
        if not self.path.is_file():
            return []
        try:
            # This open makes no file: a file that a read makes has not the mode of the history file.
            connection = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=rw", timeout=10.0, uri=True)
        except sqlite3.OperationalError:
            if self.path.is_file():
                raise
            return []                       # the file got another name since the check
        try:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM entry WHERE {where} ORDER BY id DESC LIMIT ?", (*values, count)).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []                   # no entry was written yet
            raise
        finally:
            connection.close()
        return [HistoryEntry(generation=generation, id=row[0], conversation=row[1], time=row[2], kind=row[3],
                             text=row[4], original=row[5], language=row[6], notice_kind=row[7], agent=row[8],
                             agent_session=row[9], agent_chat=row[10], command_id=row[11], spoken_text=row[12],
                             spoken_words=words_of_json(row[13])) for row in reversed(rows)]

    # --- the API --------------------------------------------------------------------------------

    async def open(self) -> None:
        """Open the file: make it, or add the columns of the schema version to a file of an earlier version.
        Call it at the start; a write opens the file too."""
        await asyncio.get_running_loop().run_in_executor(self._writer, self._write, self._writing)

    async def set_spoken_words(self, conversation: str, entry_id: int, words: Sequence[SpokenWord]) -> bool:
        """Store the spoken words of an entry when its speech ended. False: the conversation has no such entry."""
        return await asyncio.get_running_loop().run_in_executor(
            self._writer, self._write, lambda: self._set_spoken_words(conversation=conversation, entry_id=entry_id,
                                                                      words=words))

    async def add(self, entry: HistoryEntry) -> EntryKey:
        """Store an entry. Return its key. The IDs of one file increase in the order of the calls."""
        return await asyncio.get_running_loop().run_in_executor(self._writer, self._write,
                                                                lambda: self._add(entry=entry))

    async def last(self, conversation: str, count: int) -> list[HistoryEntry]:
        """The last ``count`` entries of a conversation, the oldest first. No entries when the file fails."""
        return await self._entries(conversation=conversation, where="conversation = ?", values=(conversation,),
                                   count=count)

    async def entry(self, conversation: str, entry_id: int) -> HistoryEntry | None:
        """One entry of a conversation. None: the conversation has no such entry, or the file fails."""
        found = await self._entries(conversation=conversation, where="conversation = ? AND id = ?",
                                    values=(conversation, entry_id), count=1)
        return found[0] if found else None

    async def _entries(self, conversation: str, where: str, values: tuple[str | int, ...],
                       count: int) -> list[HistoryEntry]:
        inode = self._inode()
        try:
            return await asyncio.to_thread(self._read, where, values, count)
        except (sqlite3.Error, OSError) as exc:
            log.error("The history of %s is not readable: %s", conversation, exc)
            if isinstance(exc, sqlite3.Error) and is_damage(exc=exc):
                with contextlib.suppress(OSError):
                    await asyncio.get_running_loop().run_in_executor(self._writer, self._set_aside, inode, str(exc))
            return []

    async def delete_older(self, retention_days: float) -> int:
        """Delete the entries older than ``retention_days``. Return their number."""
        limit = iso_time(seconds=self._clock() - retention_days * 86400)
        return await asyncio.get_running_loop().run_in_executor(self._writer, self._write,
                                                                lambda: self._delete_older(limit=limit))

    async def close(self) -> None:
        await asyncio.get_running_loop().run_in_executor(self._writer, self._close)
        self._writer.shutdown(wait=False)


class HistoryChannel:
    """The output channel ``history``: it stores each conversation entry, also without a connection."""

    id = "history"
    default_gap_s = 0.0

    def __init__(self, store: HistoryStore, conversation: str, agent_session: Callable[[], str | None],
                 agent_chat: Callable[[], str | None]):
        self._store = store
        self._conversation = conversation
        self._agent_session = agent_session
        self._agent_chat = agent_chat

    def accepts(self, output: Output) -> bool:
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE, OutputKind.INPUT)

    async def prepare(self, output: Output) -> Delivery:
        entry = HistoryEntry(conversation=self._conversation, kind=entry_kind(output=output), text=output.text,
                             agent=output.agent, original=output.original, language=output.language,
                             notice_kind=output.notice_kind, agent_session=self._agent_session(),
                             agent_chat=self._agent_chat(), command_id=output.command_id,
                             spoken_text=output.spoken_text)
        key: EntryKey | None = None
        try:
            key = await self._store.add(entry=entry)
        except (sqlite3.Error, OSError, ValueError) as exc:
            log.warning("The history of %s did not store a %s: %s", self._conversation, entry.kind, exc)
        finally:
            # Another channel waits for the ID: it gets an answer after each failure.
            if output.entry is not None and not output.entry.done():
                output.entry.set_result(key)

        async def nothing() -> None:
            pass
        return nothing


__all__ = ["HistoryChannel", "HistoryEntry", "HistoryStore", "entry_kind", "iso_time"]
