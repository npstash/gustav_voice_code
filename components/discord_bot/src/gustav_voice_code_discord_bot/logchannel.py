"""Send the log lines to the Discord log channel.

Group lines into messages of up to 2000 characters. Send a message at most
every 2 seconds. Keep the lines that wait, also from before the Discord connection.

A line that is similar to a waiting line does not wait again: the waiting line
counts it. Similar lines have the same level and component, and the same text
when the numbers are ignored. If more than LOG_BUFFER_LINES lines wait, the
oldest line of the lowest level is dropped. The next message starts with a
summary of the dropped lines.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

LIMIT = 2000
PERIOD_S = 2.0
KEEP_LINES = 500
_NUMBER = re.compile(r"\d+")


def pack(lines: list[str], limit: int = LIMIT) -> list[str]:
    """Group lines into messages of up to ``limit`` characters. Cut a line that is too long."""
    out: list[str] = []
    current = ""
    for line in lines:
        while len(line) > limit:
            if current:
                out.append(current)
                current = ""
            out.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            out.append(current)
            current = line
        else:
            current = candidate
    if current:
        out.append(current)
    return out


@dataclass
class _Entry:
    """One waiting line, and the number of similar lines that it stands for."""
    levelno: int
    levelname: str
    component: str
    key: tuple[int, str, str]
    text: str
    count: int = 1
    last: str = ""

    def lines(self) -> list[str]:
        lines = self.text.splitlines() or [""]
        if self.count > 1:
            lines[0] += f" (x{self.count}, last {self.last})"
        return lines


@dataclass
class _Dropped:
    counts: Counter[tuple[str, str]] = field(default_factory=Counter)

    def add(self, entry: _Entry) -> None:
        self.counts[(entry.component, entry.levelname)] += entry.count

    def line(self) -> str | None:
        total = sum(self.counts.values())
        if not total:
            return None
        parts = ", ".join(f"{c} {lvl} {n}" for (c, lvl), n in sorted(self.counts.items()))
        return f"WARNING log channel: {total} lines dropped: {parts}"


class ChannelLogHandler(logging.Handler):
    """A logging handler. ``attach(send)`` connects it to the channel."""

    def __init__(self, period_s: float = PERIOD_S, keep_lines: int = KEEP_LINES):
        super().__init__()
        self.period_s = period_s
        self.keep_lines = keep_lines
        self._entries: list[_Entry] = []
        self._by_key: dict[tuple[int, str, str], _Entry] = {}
        self._dropped = _Dropped()
        self._send: Callable[[str], Awaitable[None]] | None = None
        self._task: asyncio.Task[None] | None = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return
        component = getattr(record, "component", record.name)
        key = (record.levelno, component, _NUMBER.sub("#", message.splitlines()[0] if message else ""))
        when = self.formatter.formatTime(record, self.formatter.datefmt) if self.formatter else ""
        entry = self._by_key.get(key)
        if entry is not None:
            entry.count += 1
            entry.last = when[-8:]
            return
        entry = _Entry(record.levelno, record.levelname, component, key, text)
        self._entries.append(entry)
        self._by_key[key] = entry
        while len(self._entries) > self.keep_lines:
            self._drop_one()

    def _drop_one(self) -> None:
        """Drop the oldest line of the lowest level."""
        lowest = min(e.levelno for e in self._entries)
        for index, entry in enumerate(self._entries):
            if entry.levelno == lowest:
                del self._entries[index]
                self._by_key.pop(entry.key, None)
                self._dropped.add(entry)
                return

    def attach(self, send: Callable[[str], Awaitable[None]]) -> None:
        self._send = send
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    def detach(self) -> None:
        self._send = None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.period_s)
            await self.flush_once()

    async def flush_once(self) -> None:
        """Send one message. Remove its lines only after the send, so that a failure keeps them."""
        summary = self._dropped.line()
        if self._send is None or (not self._entries and summary is None):
            return
        lines = [summary] if summary else []
        taken = 0
        for entry in self._entries:
            candidate = lines + entry.lines()
            if lines and len("\n".join(candidate)) > LIMIT:
                break
            lines = candidate
            taken += 1
        messages = pack(lines)
        first = messages[0]
        try:
            await self._send(first)
        except Exception:  # noqa: BLE001 - the file log has the line; try again later
            return
        if summary:
            self._dropped = _Dropped()
        sent = self._entries[:taken]
        if len(messages) > 1 and sent:
            # One long line: keep the part that did not go out.
            rest = "\n".join(messages[1:])
            sent[-1].text, sent[-1].count = rest, 1
            sent = sent[:-1]
        for entry in sent:
            self._entries.remove(entry)
            self._by_key.pop(entry.key, None)

    async def close_async(self) -> None:
        if self._task is not None:
            self._task.cancel()
