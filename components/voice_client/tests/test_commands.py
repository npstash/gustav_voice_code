"""CI tests of the commands of a conversation: one list for each front end, and the agent chats."""
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from gustav_agent_broker_client import Deletion, SessionState
from maya_creds import CredentialStore
from voice_rig import Rig, make_rig

from gustav_voice_code_voice_client import commands
from gustav_voice_code_voice_client.commands import UnknownChoice, UnknownCommand
from gustav_voice_code_voice_client.users import SessionEndedError

OWNER, GUEST = "user-1", "user-2"


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[Rig], Awaitable[None]]) -> None:
    async def main() -> None:
        rig = await make_rig(tmp_path=tmp_path, store=store, changes={"agents.chat_list_max": 3})
        try:
            await scenario(rig)
        finally:
            await rig.close()

    asyncio.run(main())


def test_each_front_end_gets_the_same_list_and_only_discord_gets_the_command_settings(tmp_path: Path,
                                                                                     store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, _ = await rig.open("discord", OWNER, settings_command=True)
        app, _ = await rig.open("livekit", OWNER)
        guest, _ = await rig.open("livekit", GUEST, administrator=False)
        titles = [(1, "status", "Status"), (2, "agent", "Agent"), (3, "new_chat", "New chat"),
                  (4, "new_chat_in", "New chat in…"), (5, "chats", "Chats"), (6, "delete_chat", "Delete chat")]
        assert [(c.number, c.id, c.title) for c in app.commands.catalog()] == titles
        assert guest.commands.catalog() == app.commands.catalog()          # the account type changes nothing
        assert [(c.number, c.id, c.title) for c in discord.commands.catalog()] == [*titles, (7, "settings", "Settings")]
        for command in ("delete_all", "settings", "start_agent"):
            with pytest.raises(UnknownCommand):
                await app.commands.run(command=command)
        with pytest.raises(UnknownChoice):
            await guest.commands.run(command="agent", choice=1)       # no list of this command was given yet
        status = await guest.commands.run(command="status")
        assert status.choices == [] and status.lines[0] == "Bot:"
        assert "Agent claude:" in status.lines and any(line.startswith("  chat: ") for line in status.lines)

    run(tmp_path, store, scenario)


def test_a_command_without_a_session_is_refused(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        await app.commands.run(command="agent")
        rig.client.users.end_sessions(user_id=app.user_id, reason="the test")
        for command, choice in (("status", None), ("agent", 1)):
            with pytest.raises(SessionEndedError):
                await app.commands.run(command=command, choice=choice)

    run(tmp_path, store, scenario)


def test_a_command_with_a_next_step_gives_its_choices_and_acts_only_on_its_conversation(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        other, _ = await rig.open("discord", OWNER)
        listed = await app.commands.run(command="agent")
        assert listed.lines == [] and [(c.number, c.input) for c in listed.choices] == [
            (0, "none"), (1, "none"), (2, "none")]
        assert listed.choices[0].label == "Back" and listed.choices[1].label.startswith("claude (current): container")
        unknown = await app.commands.run(command="agent", choice=2, value="nothing")
        assert unknown.lines == ["There is no agent nothing."] and unknown.choices == listed.choices
        with pytest.raises(UnknownChoice):
            await app.commands.run(command="agent", choice=7)
        back = await app.commands.run(command="agent", choice=commands.BACK_NUMBER)
        assert back.lines == [] and back.choices == []
        await app.commands.run(command="agent")
        selected = await app.commands.run(command="agent", choice=2)
        assert selected.lines == ["The current agent is opencode."] and selected.choices == []
        assert (app.agent, other.agent) == ("opencode", "claude")     # the other conversation keeps its agent

    run(tmp_path, store, scenario)


def test_the_command_new_chat_in_uses_a_workspace_of_the_user_or_a_new_one(tmp_path: Path,
                                                                          store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        user_id = app.user_id
        rig.broker.workspaces |= {(user_id, "tools"), ("another-user", "secret")}
        listed = await app.commands.run(command="new_chat_in")
        assert [(c.number, c.label, c.input) for c in listed.choices] == [
            (0, "Back", "none"), (1, "default (current)", "none"), (2, "tools", "none"), (3, "New workspace", "text")]
        existing = await app.commands.run(command="new_chat_in", choice=2)
        assert existing.lines == [f"New chat of the agent claude: {app.agents.chat_id}, workspace tools"]
        assert existing.choices == []
        same = await app.commands.run(command="new_chat")                # the current workspace
        assert same.lines == [f"New chat of the agent claude: {app.agents.chat_id}, workspace tools"]

        await app.commands.run(command="new_chat_in")
        for name in ("", "  ", "../other", "a/b", ".hidden", "x" * 65, "two words"):
            refused = await app.commands.run(command="new_chat_in", choice=3, value=name)
            assert refused.lines[0].startswith("Give a name for the workspace") and len(refused.choices) == 4
        made = await app.commands.run(command="new_chat_in", choice=3, value=" new_one ")
        assert made.lines == [f"New chat of the agent claude: {app.agents.chat_id}, workspace new_one"]
        assert (user_id, "new_one") in rig.broker.workspaces
        first = (await app.commands.run(command="new_chat_in")).choices[1]
        assert first.label == "new_one (current)"                        # the current one is first

        session_id = app.agents.session_id
        assert session_id is not None
        rig.broker.sessions[session_id]["state"] = "working"             # a command runs
        busy = await app.commands.run(command="new_chat_in", choice=2)
        assert busy.lines == ["The agent claude works on a command: no new chat. Send 4 again when it is done."]
        busy = await app.commands.run(command="new_chat")
        assert busy.lines == ["The agent claude works on a command: no new chat. Send 3 again when it is done."]

    run(tmp_path, store, scenario)


def test_the_command_settings_lists_and_changes_the_settings_of_the_user(tmp_path: Path,
                                                                        store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, front = await rig.open("discord", OWNER, settings_command=True)
        guest, _ = await rig.open("discord", GUEST, settings_command=True)
        listed = await discord.commands.run(command="settings")
        assert [(c.label, c.note) for c in listed.choices] == [
            ("Back", None), ("Voices of en sentences", "default"), ("Voices of pl sentences", "default"),
            ("Start language", "default"), ("Guard phrase", "default"), ("Agent of a new conversation", "default"),
            ("Model of a new chat of claude", "default"), ("Model of a new chat of opencode", "default")]
        voices = await discord.commands.run(command="settings", choice=1)
        pairs = list(rig.client.languages.voice_pairs["en"].pairs.values())
        assert voices.lines == [f"Voices of en sentences: {pairs[0].title}"]
        assert [(c.label, c.note, c.current) for c in voices.choices] == [
            ("Back", None, None), ("Default", None, pairs[0].title), (pairs[0].title, "current", None),
            *((pair.title, None, None) for pair in pairs[1:])]
        changed = await discord.commands.run(command="settings", choice=3)
        assert changed.lines == [f"Voices of en sentences: {pairs[1].title}"]
        assert (changed.choices[1].current, changed.choices[1].note) == (pairs[1].title, None)
        rig.voices.pairs.clear()
        await discord.feedback.say("Hello.", "en")                       # from the next output
        await guest.feedback.say("Hello.", "en")
        assert rig.voices.pairs == ["en-2", "en-1"]

        phrase = await discord.commands.run(command="settings", choice=4)
        assert [(c.label, c.input) for c in phrase.choices] == [("Back", "none"), ("Default", "none"),
                                                                ("New value", "text")]
        wrong = await discord.commands.run(command="settings", choice=2, value="(")
        assert wrong.lines[0].startswith("Give a valid regular expression") and wrong.choices == phrase.choices
        again = await discord.commands.run(command="settings", choice=2, value="computer")
        assert again.lines == ["Guard phrase: computer"]
        await discord.commands.run(command="settings", choice=4)
        default = await discord.commands.run(command="settings", choice=1)      # back to the default
        assert default.choices[4].note == "default"

        await discord.commands.run(command="settings", choice=1)
        back = await discord.commands.run(command="settings", choice=commands.BACK_NUMBER)
        assert back.lines == [] and back.choices == default.choices             # one step back: the list
        end = await discord.commands.run(command="settings", choice=commands.BACK_NUMBER)
        assert end.lines == [] and end.choices == []

    run(tmp_path, store, scenario)


def test_the_command_chats_lists_the_agent_chats_of_the_user_and_selects_one(tmp_path: Path,
                                                                            store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        session_id, current = app.agents.session_id, app.agents.chat_id
        assert session_id is not None and current is not None
        broker = rig.broker
        old = broker.add_chat(agent="claude", user_id=rig.user_id(OWNER), workspace="old")
        new = broker.add_chat(agent="claude", user_id=rig.user_id(OWNER), workspace="new")
        newest = broker.add_chat(agent="claude", user_id=rig.user_id(OWNER), workspace="newest")
        guest = (await rig.account(username=GUEST)).user_id
        broker.add_chat(agent="claude", user_id=guest, workspace="guest")            # a chat of another user
        broker.add_chat(agent="opencode", user_id=rig.user_id(OWNER), workspace="other_agent")
        for chat_id, time in ((old, "2026-12-01T10:00:00Z"), (current, "2026-12-02T10:00:00Z"),
                              (new, "2026-12-03T10:00:00Z"), (newest, "2026-12-04T10:30:00Z")):
            broker.chats[chat_id]["last_modified"] = time
        broker.chats[new]["title"] = "Fix the tests"
        listed = await app.commands.run(command="chats")
        # The last changed first, at most CHAT_LIST_MAX (3 in this test), the current one with a mark.
        assert [c.label for c in listed.choices] == [
            "Back",
            f"{newest}: workspace newest, last change 2026-12-04 10:30 UTC",
            "Fix the tests: workspace new, last change 2026-12-03 10:00 UTC",
            f"{current} (current): workspace default, last change 2026-12-02 10:00 UTC"]
        assert any(r.path == "/agents/claude/chats" and r.query == {"user_id": rig.user_id(OWNER)} for r in broker.requests)
        same = await app.commands.run(command="chats", choice=3)
        assert same.lines == [f"{current} is the current agent chat already."] and same.choices == []
        assert not any(r.path.endswith("/chat") for r in broker.requests)

        listed = await app.commands.run(command="chats")
        broker.sessions[session_id]["state"] = "working"                         # a command runs
        busy = await app.commands.run(command="chats", choice=2)
        assert busy.lines[0].startswith("The agent claude works on a command: the agent chat does not change.")
        assert busy.choices == listed.choices and app.agents.chat_id == current
        broker.sessions[session_id]["state"] = "idle"
        other = broker.add_session(agent="claude", client="other", user_id=rig.user_id(OWNER), chat=newest)
        in_use = await app.commands.run(command="chats", choice=1)
        assert in_use.lines == ["Another conversation or client uses this agent chat."]
        assert app.agents.chat_id == current
        del broker.sessions[other]
        del broker.chats[newest]
        gone = await app.commands.run(command="chats", choice=1)
        assert gone.lines == ["This agent chat is gone."] and app.agents.chat_id == current

        selected = await app.commands.run(command="chats", choice=2)
        assert selected.lines == ["Current agent chat of the agent claude: Fix the tests, workspace new"]
        assert selected.choices == []
        assert (app.agents.session_id, app.agents.chat_id) == (session_id, new)   # the agent session stays
        assert broker.sessions[session_id]["chat"] == new and current in broker.chats
        app.typed(OWNER, "run the tests", "text")
        await asyncio.sleep(0.2)
        assert broker.commands[-1]["text"] == "run the tests"                     # the next command goes there

        created = await app.commands.run(command="new_chat")
        assert created.lines[0].startswith("New chat of the agent claude: ") and app.agents.session_id == session_id
        assert app.agents.chat_id not in (new, current)

    run(tmp_path, store, scenario)


def test_the_command_delete_chat_deletes_an_agent_chat_of_the_user_after_the_confirmation(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        session_id, current = app.agents.session_id, app.agents.chat_id
        assert session_id is not None and current is not None
        broker = rig.broker
        old = broker.add_chat(agent="claude", user_id=rig.user_id(OWNER), workspace="old")
        held = broker.add_chat(agent="claude", user_id=rig.user_id(OWNER), workspace="held")
        for chat_id, time in ((old, "2026-12-01T10:00:00Z"), (held, "2026-12-02T10:00:00Z"),
                              (current, "2026-12-03T10:00:00Z")):
            broker.chats[chat_id]["last_modified"] = time
        listed = await app.commands.run(command="delete_chat")
        assert [c.label for c in listed.choices] == [
            "Back",
            f"{current} (current): workspace default, last change 2026-12-03 10:00 UTC",
            f"{held}: workspace held, last change 2026-12-02 10:00 UTC",
            f"{old}: workspace old, last change 2026-12-01 10:00 UTC"]

        asked = await app.commands.run(command="delete_chat", choice=3)
        assert asked.lines == [f"Delete the agent chat {old}, workspace old?"]
        assert [(c.number, c.label) for c in asked.choices] == [(0, "Back"), (1, "Delete")]
        back = await app.commands.run(command="delete_chat", choice=commands.BACK_NUMBER)
        assert back.lines == [] and back.choices == [] and old in broker.chats

        await app.commands.run(command="delete_chat")
        await app.commands.run(command="delete_chat", choice=3)
        deleted = await app.commands.run(command="delete_chat", choice=1)
        assert deleted.lines == [f"The agent chat {old} is deleted."] and deleted.choices == []
        assert old not in broker.chats and app.agents.chat_id == current

        other = broker.add_session(agent="claude", client="other", user_id=rig.user_id(OWNER), chat=held)
        await app.commands.run(command="delete_chat")
        await app.commands.run(command="delete_chat", choice=2)
        in_use = await app.commands.run(command="delete_chat", choice=1)
        assert in_use.lines == ["Another conversation or client uses this agent chat: it stays."]
        assert in_use.choices == [] and held in broker.chats
        del broker.sessions[other]
        await app.commands.run(command="delete_chat")
        await app.commands.run(command="delete_chat", choice=2)
        del broker.chats[held]
        gone = await app.commands.run(command="delete_chat", choice=1)
        assert gone.lines == ["This agent chat is gone."] and gone.choices == []

        await app.commands.run(command="delete_chat")
        asked = await app.commands.run(command="delete_chat", choice=1)
        assert asked.lines == [f"Delete the agent chat {current}, workspace default?",
                               "It is the current agent chat: a new agent chat replaces it."]
        broker.sessions[session_id]["state"] = "working"                         # a command runs
        busy = await app.commands.run(command="delete_chat", choice=1)
        assert busy.lines == ["The agent claude works on a command: the agent chat stays. "
                              "Send 1 again when it is done."]
        assert busy.choices == asked.choices and app.agents.chat_id == current and current in broker.chats
        broker.sessions[session_id]["state"] = "idle"
        replaced = await app.commands.run(command="delete_chat", choice=1)
        new = app.agents.chat_id
        assert new is not None and new != current and current not in broker.chats
        assert replaced.lines == [f"The agent chat {current} is deleted.",
                                  f"New current agent chat of the agent claude: {new}, workspace default"]
        assert app.agents.session_id == session_id and broker.sessions[session_id]["chat"] == new

        assert [c.label for c in (await app.commands.run(command="delete_chat")).choices][1:] == [
            next(c.label for c in (await app.commands.run(command="chats")).choices if new in c.label)]

    run(tmp_path, store, scenario)


def test_the_command_delete_chat_keeps_its_choice_only_for_its_list_and_tells_each_new_current_agent_chat(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        session_id, current = app.agents.session_id, app.agents.chat_id
        assert session_id is not None and current is not None
        broker = rig.broker
        other = broker.add_chat(agent="claude", user_id=rig.user_id(OWNER), workspace="other")
        broker.chats[other]["last_modified"] = "2026-12-01T10:00:00Z"
        broker.chats[current]["last_modified"] = "2026-12-02T10:00:00Z"

        # A command runs: a chat that is not current stays too.
        broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "working"})
        await app.agents.wait_state(lambda s: s is SessionState.WORKING, 5)
        await app.commands.run(command="delete_chat")
        asked = await app.commands.run(command="delete_chat", choice=2)
        busy = await app.commands.run(command="delete_chat", choice=1)
        assert busy.lines[0].startswith("The agent claude works on a command: the agent chat stays.")
        assert busy.choices == asked.choices and other in broker.chats
        broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "idle"})
        await app.agents.wait_state(lambda s: s is SessionState.IDLE, 5)

        # Back drops the selection: a new list asks again.
        await app.commands.run(command="delete_chat", choice=commands.BACK_NUMBER)
        with pytest.raises(UnknownChoice):
            await app.commands.run(command="delete_chat", choice=1)
        await app.commands.run(command="delete_chat")
        again = await app.commands.run(command="delete_chat", choice=2)
        assert again.lines == [f"Delete the agent chat {other}, workspace other?"] and other in broker.chats

        # A change of agent between the question and the confirmation deletes nothing.
        await app.commands.run(command="agent")
        await app.commands.run(command="agent", choice=2)
        changed = await app.commands.run(command="delete_chat", choice=1)
        assert changed.lines == ["The current agent changed to opencode: send 6 again."] and changed.choices == []
        assert other in broker.chats
        await app.commands.run(command="agent")
        await app.commands.run(command="agent", choice=1)
        session_id, current = app.agents.session_id, app.agents.chat_id
        assert session_id is not None and current is not None

        # The deletion of the current chat fails after its new chat: the line tells the new chat.
        listed = await app.commands.run(command="delete_chat")
        number = next(c.number for c in listed.choices if c.label.startswith(f"{current} (current)"))
        asked = await app.commands.run(command="delete_chat", choice=number)
        delete = app.agents.link.broker.delete_chat

        async def failing(agent: str, chat_id: str) -> Deletion | None:
            broker.fail_next = (503, "agent_unavailable")
            return await delete(agent=agent, chat_id=chat_id)

        app.agents.link.broker.delete_chat = failing  # type: ignore[method-assign]
        failed = await app.commands.run(command="delete_chat", choice=1)
        new = app.agents.chat_id
        assert new is not None and new != current and current in broker.chats
        assert failed.lines[0].startswith("Agent Broker: the chat ")
        assert failed.lines[1:] == [
            f"New current agent chat of the agent claude: {new}, workspace default"]
        assert failed.choices == asked.choices
        app.agents.link.broker.delete_chat = delete  # type: ignore[method-assign]
        retried = await app.commands.run(command="delete_chat", choice=1)
        assert retried.lines == [f"The agent chat {current} is deleted."] and current not in broker.chats
        assert app.agents.chat_id == new

    run(tmp_path, store, scenario)
