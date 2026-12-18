"""CI tests of the state file: one entry for each conversation, and the migration of a file of version 1."""
import json
import logging
from pathlib import Path

import pytest

from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.state import StateFile, conversation_key

DISCORD = conversation_key(front_end="discord", user="owner")
LIVEKIT = conversation_key(front_end="livekit", user="owner")


def content(path: Path) -> JsonObject:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_a_write_changes_only_the_entry_of_one_conversation(tmp_path: Path) -> None:
    path = tmp_path / "state" / "agents.json"
    first, second = StateFile(path), StateFile(path)        # two processes with the same file
    discord, livekit = first.conversation(DISCORD), second.conversation(LIVEKIT)
    discord.load()
    livekit.load()
    discord.agent, discord.sessions = "claude", {"claude": "ses_1"}
    discord.save()
    livekit.sessions = {"opencode": "ses_2"}                 # this process did not read the entry of the other
    livekit.save()
    assert content(path) == {"version": 2, "conversations": {
        DISCORD: {"agent": "claude", "sessions": {"claude": "ses_1"}},
        LIVEKIT: {"agent": None, "sessions": {"opencode": "ses_2"}}}}
    again = StateFile(path).conversation(DISCORD)
    again.load()
    assert (again.agent, again.sessions) == ("claude", {"claude": "ses_1"})
    assert sorted(p.name for p in path.parent.iterdir()) == ["agents.json", "agents.json.lock"]


def test_the_discord_conversation_takes_the_content_of_a_file_of_version_1(tmp_path: Path) -> None:
    path = tmp_path / "agents.json"
    path.write_text(json.dumps({"agent": "opencode", "sessions": {"claude": "ses_1", "opencode": "ses_2"}}),
                    encoding="utf-8")
    livekit = StateFile(path).conversation(LIVEKIT)
    livekit.load()
    assert (livekit.agent, livekit.sessions) == (None, {})   # only the Discord conversation takes the old content
    livekit.sessions = {"claude": "ses_9"}
    livekit.save()                                           # until the migration, each write keeps the old content
    assert content(path)["agent"] == "opencode" and content(path)["sessions"] == {"claude": "ses_1",
                                                                                 "opencode": "ses_2"}
    discord = StateFile(path).conversation(DISCORD)
    discord.load()
    assert (discord.agent, discord.sessions) == ("opencode", {"claude": "ses_1", "opencode": "ses_2"})
    assert content(path) == {"version": 2, "conversations": {
        LIVEKIT: {"agent": None, "sessions": {"claude": "ses_9"}},
        DISCORD: {"agent": "opencode", "sessions": {"claude": "ses_1", "opencode": "ses_2"}}}}
    other = StateFile(path).conversation(conversation_key(front_end="discord", user="guest"))
    other.load()
    assert (other.agent, other.sessions) == (None, {})       # the old content has one owner


def test_a_file_that_is_not_readable_starts_empty_with_a_warning(tmp_path: Path,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "agents.json"
    path.write_text("{not json", encoding="utf-8")
    entry = StateFile(path).conversation(DISCORD)
    with caplog.at_level(logging.WARNING, logger="voice_code"):
        entry.load()
    assert (entry.agent, entry.sessions) == (None, {})
    assert any("is not readable" in record.getMessage() for record in caplog.records)
    entry.agent = "claude"
    entry.save()
    assert content(path) == {"version": 2, "conversations": {DISCORD: {"agent": "claude", "sessions": {}}}}
