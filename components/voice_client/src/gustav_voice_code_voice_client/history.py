"""The history store: the conversation entries of all conversations in PostgreSQL.

A conversation entry is a spoken command, a typed command, a reply or a notice. A reply and a notice have their
spoken text, and the times of their spoken words when their speech ended. An entry that comes while the database
does not answer is lost.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg.rows import TupleRow

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.database import Database, DatabaseUnavailableError
from gustav_voice_code_voice_client.jsontypes import clean_text
from gustav_voice_code_voice_client.outputs import TEXT_MODE, Delivery, Output, OutputKind
from gustav_voice_code_voice_client.state import conversation_key
from gustav_voice_code_voice_client.timing import SpokenWord, words_json, words_of_json

log = logs.get("watchdog")

CLEANUP_INTERVAL_S = 24 * 3600        # HISTORY_CLEANUP_INTERVAL
SPOKEN, TYPED, REPLY, NOTICE = "spoken", "typed", "reply", "notice"


@dataclass(frozen=True)
class HistoryEntry:
    """One conversation entry. ``id`` is 0 for an entry that is not stored yet."""
    front_end: str
    user_id: str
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


def entry_kind(output: Output) -> str:
    """The kind of the conversation entry of an output."""
    if output.kind is OutputKind.INPUT:
        return TYPED if output.mode == TEXT_MODE else SPOKEN
    return REPLY if output.kind is OutputKind.REPLY else NOTICE


def iso_time(seconds: float) -> str:
    """A time as UTC, ISO 8601 with milliseconds."""
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")


def _text(text: str | None) -> str | None:
    """A text that PostgreSQL can hold: without the character NUL and without half characters."""
    return clean_text(text=text.replace("\x00", "")) if text is not None else None


def _optional(value: object) -> str | None:
    return str(value) if value is not None else None


def _entry(row: TupleRow) -> HistoryEntry:
    moment = row[3]
    return HistoryEntry(id=int(row[0]), user_id=str(row[1]), front_end=str(row[2]),
                        time=moment.astimezone(UTC).isoformat(timespec="milliseconds")
                        if isinstance(moment, datetime) else "",
                        kind=str(row[4]), text=str(row[5]), original=_optional(row[6]), language=_optional(row[7]),
                        notice_kind=_optional(row[8]), agent=str(row[9]), agent_session=_optional(row[10]),
                        agent_chat=_optional(row[11]), command_id=_optional(row[12]), spoken_text=_optional(row[13]),
                        spoken_words=words_of_json(_optional(row[14])))


class HistoryStore:
    """The history in the database. The IDs of the entries increase in the order of the calls of ``add``."""

    def __init__(self, database: Database, clock: Callable[[], float] = time.time):
        self._database = database
        self._clock = clock

    async def add(self, entry: HistoryEntry) -> int | None:
        """Store an entry. Return its ID; None for a user that does not exist or that is deleted.

        Raise DatabaseUnavailableError.
        """
        moment = datetime.fromisoformat(entry.time) if entry.time else datetime.fromtimestamp(self._clock(), UTC)
        async with self._database.transaction() as connection:
            rows = await connection.execute(
                "INSERT INTO history_entry (user_id, front_end, time, kind, text, original, language, notice_kind, "
                "agent, agent_session, agent_chat, command_id, spoken_text, spoken_words) "
                "SELECT user_id, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s "
                "FROM account WHERE user_id = %s AND NOT deleting RETURNING id",
                (entry.front_end, moment, entry.kind, _text(entry.text), _text(entry.original), entry.language,
                 entry.notice_kind, entry.agent, entry.agent_session, entry.agent_chat, entry.command_id,
                 _text(entry.spoken_text),
                 words_json(entry.spoken_words) if entry.spoken_words is not None else None, entry.user_id))
            row = await rows.fetchone()
        return int(row[0]) if row is not None else None

    async def set_spoken_words(self, front_end: str, user_id: str, entry_id: int, words: Sequence[SpokenWord]) -> bool:
        """Store the spoken words of an entry when its speech ended. False: the conversation has no such entry."""
        async with self._database.transaction() as connection:
            rows = await connection.execute(
                "UPDATE history_entry SET spoken_words = %s WHERE user_id = %s AND front_end = %s AND id = %s",
                (words_json(words), user_id, front_end, entry_id))
            return rows.rowcount > 0

    async def last(self, front_end: str, user_id: str, count: int) -> list[HistoryEntry]:
        """The last ``count`` entries of a conversation, the oldest first. No entries when the database fails."""
        try:
            async with self._database.transaction() as connection:
                rows = await connection.execute(
                    "SELECT id, user_id, front_end, time, kind, text, original, language, notice_kind, agent, "
                    "agent_session, agent_chat, command_id, spoken_text, spoken_words FROM history_entry "
                    "WHERE user_id = %s AND front_end = %s ORDER BY id DESC LIMIT %s", (user_id, front_end, count))
                found = await rows.fetchall()
        except DatabaseUnavailableError as exc:
            log.error("The history of %s is not readable: %s", conversation_key(front_end=front_end, user_id=user_id),
                      exc)
            return []
        return [_entry(row=row) for row in reversed(found)]

    async def entry(self, front_end: str, user_id: str, entry_id: int) -> HistoryEntry | None:
        """One entry of a conversation. None: the conversation has no such entry, or the database fails."""
        try:
            async with self._database.transaction() as connection:
                rows = await connection.execute(
                    "SELECT id, user_id, front_end, time, kind, text, original, language, notice_kind, agent, "
                    "agent_session, agent_chat, command_id, spoken_text, spoken_words FROM history_entry "
                    "WHERE user_id = %s AND front_end = %s AND id = %s", (user_id, front_end, entry_id))
                row = await rows.fetchone()
        except DatabaseUnavailableError as exc:
            log.error("The history of %s is not readable: %s", conversation_key(front_end=front_end, user_id=user_id),
                      exc)
            return None
        return _entry(row=row) if row is not None else None

    async def delete_older(self, retention_days: float) -> int:
        """Delete the entries older than ``retention_days``. Return their number. Raise DatabaseUnavailableError."""
        limit = datetime.fromtimestamp(self._clock(), UTC) - timedelta(days=retention_days)
        async with self._database.transaction() as connection:
            rows = await connection.execute("DELETE FROM history_entry WHERE time < %s", (limit,))
            return rows.rowcount


class HistoryChannel:
    """The output channel ``history``: it stores each conversation entry, also without a connection."""

    id = "history"
    default_gap_s = 0.0

    def __init__(self, store: HistoryStore, front_end: str, user_id: str, agent_session: Callable[[], str | None],
                 agent_chat: Callable[[], str | None]):
        self._store = store
        self._front_end = front_end
        self._user_id = user_id
        self._agent_session = agent_session
        self._agent_chat = agent_chat

    def accepts(self, output: Output) -> bool:
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE, OutputKind.INPUT)

    async def prepare(self, output: Output) -> Delivery:
        entry = HistoryEntry(front_end=self._front_end, user_id=self._user_id, kind=entry_kind(output=output),
                             text=output.text, agent=output.agent, original=output.original, language=output.language,
                             notice_kind=output.notice_kind, agent_session=self._agent_session(),
                             agent_chat=self._agent_chat(), command_id=output.command_id,
                             spoken_text=output.spoken_text)
        entry_id: int | None = None
        try:
            entry_id = await self._store.add(entry=entry)
        except DatabaseUnavailableError as exc:
            log.warning("The history of %s did not store a %s: %s",
                        conversation_key(front_end=self._front_end, user_id=self._user_id), entry.kind, exc)
        finally:
            # Another channel waits for the ID: it gets an answer after each failure.
            if output.entry is not None and not output.entry.done():
                output.entry.set_result(entry_id)

        async def nothing() -> None:
            pass
        return nothing


__all__ = ["HistoryChannel", "HistoryEntry", "HistoryStore", "entry_kind", "iso_time"]
