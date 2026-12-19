"""The state file of all conversations.

One JSON file holds one entry for each conversation: its current agent and one agent session ID for each
agent that it used. A write changes only the entry of one conversation. It locks a lock file, reads the
file, changes the entry and replaces the file. Thus two processes do not lose the entry of each other.

A file of version 1 holds the current agent and the agent session IDs at the top level. The first open of a
conversation of the Discord front end takes them as its entry and removes them from the file.
"""
from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue

log = logs.get("server_client")

VERSION = 2
LEGACY_FRONT_END = "discord"     # the front end whose conversation takes the content of a file of version 1


def conversation_key(front_end: str, user: str) -> str:
    """The key of the conversation of a front end and a user."""
    return f"{front_end}/{user}"


def _sessions(value: JsonValue) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {agent: session for agent, session in value.items() if isinstance(session, str) and session}


def _agent(value: JsonValue) -> str | None:
    return value if isinstance(value, str) and value else None


class ConversationState:
    """The entry of one conversation: its current agent and its agent session ID of each agent."""

    def __init__(self, file: StateFile, key: str):
        self._file = file
        self.key = key
        self.agent: str | None = None
        self.sessions: dict[str, str] = {}

    def load(self) -> None:
        """Read the entry from the file. A missing entry is empty."""
        self.agent, self.sessions = self._file.read_entry(key=self.key)

    def save(self) -> None:
        """Write the entry. The entries of the other conversations stay."""
        self._file.write_entry(key=self.key, agent=self.agent, sessions=self.sessions)


class StateFile:
    """The state file. ``conversation(key)`` gives the entry of one conversation."""

    def __init__(self, path: Path):
        self.path = path

    def conversation(self, key: str) -> ConversationState:
        return ConversationState(file=self, key=key)

    # --- the file -----------------------------------------------------------------------

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path.with_name(self.path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _read(self) -> JsonObject:
        if not self.path.is_file():
            return {}
        try:
            data: JsonValue = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("The state file %s is not readable: %s; it starts empty", self.path, exc)
            return {}
        if not isinstance(data, dict):
            log.warning("The state file %s holds no object; it starts empty", self.path)
            return {}
        return data

    def _write(self, data: JsonObject) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _entries(data: JsonObject) -> dict[str, JsonValue]:
        entries = data.get("conversations")
        return dict(entries) if isinstance(entries, dict) else {}

    @staticmethod
    def _has_legacy(data: JsonObject) -> bool:
        return "agent" in data or "sessions" in data

    def _takes_legacy(self, key: str, data: JsonObject) -> bool:
        return key.split("/", 1)[0] == LEGACY_FRONT_END and self._has_legacy(data) and key not in self._entries(data)

    # --- entries ------------------------------------------------------------------------

    def read_entry(self, key: str) -> tuple[str | None, dict[str, str]]:
        """The current agent and the agent session IDs of a conversation.

        A Discord conversation takes the content of a file of version 1. The same call writes the file as
        version 2.
        """
        data = self._read()
        if self._takes_legacy(key=key, data=data):
            agent, sessions = _agent(data.get("agent")), _sessions(data.get("sessions"))
            try:
                self.write_entry(key=key, agent=agent, sessions=sessions)
                log.info("The state file %s is now of version %d: its content is the entry of %s", self.path,
                         VERSION, key)
            except OSError as exc:
                log.warning("The state file %s was not written: %s", self.path, exc)
            return agent, sessions
        entry = self._entries(data).get(key)
        if not isinstance(entry, dict):
            return None, {}
        return _agent(entry.get("agent")), _sessions(entry.get("sessions"))

    def write_entry(self, key: str, agent: str | None, sessions: dict[str, str]) -> None:
        """Change the entry of one conversation. Keep each other entry of the file."""
        with self._locked():
            data = self._read()
            entries = self._entries(data)
            takes_legacy = self._takes_legacy(key=key, data=data)
            entries[key] = {"agent": agent, "sessions": dict(sessions)}
            body: JsonObject = {"version": VERSION, "conversations": entries}
            if self._has_legacy(data) and not takes_legacy:
                # The Discord conversation did not take the content of version 1 yet: it stays.
                body = {"version": VERSION, "agent": data.get("agent"), "sessions": data.get("sessions"),
                        "conversations": entries}
            self._write(body)


__all__ = ["ConversationState", "StateFile", "conversation_key"]
