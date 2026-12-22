"""CI tests of the commands of a conversation: one list for each front end, and the agent chats."""
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from gustav_agent_broker_client import SessionState
from maya_creds import CredentialStore
from voice_rig import Rig, make_rig

from gustav_voice_code_voice_client import commands
from gustav_voice_code_voice_client.commands import NotAllowed, UnknownChoice, UnknownCommand

OWNER, GUEST = "user-1", "user-2"


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[Rig], Awaitable[None]]) -> None:
    async def main() -> None:
        rig = await make_rig(tmp_path=tmp_path, store=store, changes={"agents.chat_list_max": 3})
        try:
            await scenario(rig)
        finally:
            await rig.close()

    asyncio.run(main())


def test_each_front_end_gets_the_same_list_and_only_an_administrator_gets_the_global_commands(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, _ = await rig.open("discord", OWNER, administrator=True)
        app, _ = await rig.open("livekit", OWNER, administrator=True)
        guest, _ = await rig.open("livekit", GUEST, administrator=False)
        assert discord.commands.catalog() == app.commands.catalog()
        assert [(c.number, c.id, c.title, c.is_global) for c in app.commands.catalog()] == [
            (1, "status", "Status", False), (2, "start_agent", "Start agent", True),
            (3, "stop_agent", "Stop agent", True), (4, "restart_agent", "Restart agent", True),
            (5, "restart_bot", "Restart bot", True), (6, "agent", "Agent", False),
            (7, "log_levels", "Log levels", True), (8, "configuration", "Edit configuration", True),
            (9, "server_configuration", "Server configuration", True), (10, "new_chat", "New chat", False),
            (11, "chats", "Chats", False), (12, "delete_chat", "Delete chat", False)]
        assert [c.number for c in guest.commands.catalog()] == [1, 6, 10, 11, 12]
        for command in ("start_agent", "stop_agent", "restart_agent", "restart_bot", "log_levels", "configuration",
                        "server_configuration"):
            with pytest.raises(NotAllowed):
                await guest.commands.run(command=command)
        assert not rig.client.restart_requested and rig.broker.agents["claude"] == "running"
        with pytest.raises(UnknownCommand):
            await guest.commands.run(command="delete_all")
        with pytest.raises(UnknownChoice):
            await guest.commands.run(command="agent", choice=1)       # no list of this command was given yet
        status = await guest.commands.run(command="status")
        assert status.choices == [] and status.lines[0] == "Bot:"
        assert f"Agent claude:" in status.lines and any(line.startswith("  chat: ") for line in status.lines)
        restart = await app.commands.run(command="restart_bot")
        assert restart.lines == ["The bot restarts."] and rig.client.restart_requested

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
        selected = await app.commands.run(command="agent", choice=2)
        assert selected.lines == ["The current agent is opencode."] and selected.choices == []
        assert (app.agent, other.agent) == ("opencode", "claude")     # the other conversation keeps its agent
        configuration = await app.commands.run(command="configuration")
        guard = next(c for c in configuration.choices if c.label == "guard.enabled")
        assert (guard.current, guard.note, guard.input) == ("false", "now", "text")
        timeout = next(c for c in configuration.choices if c.label == "segmenter.silence_timeout_ms")
        assert (timeout.current, timeout.note) == ("1500", "restart")
        changed = await app.commands.run(command="configuration", choice=guard.number, value="true")
        assert changed.lines == ["guard.enabled = true. The change applies now."]
        assert next(c for c in changed.choices if c.label == "guard.enabled").current == "true"
        back = await app.commands.run(command="configuration", choice=commands.BACK_NUMBER)
        assert back.lines == [] and back.choices == []

    run(tmp_path, store, scenario)


def test_the_command_chats_lists_the_agent_chats_of_the_user_and_selects_one(tmp_path: Path,
                                                                            store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        session_id, current = app.agents.session_id, app.agents.chat_id
        assert session_id is not None and current is not None
        broker = rig.broker
        old = broker.add_chat(agent="claude", user=OWNER, workspace="old")
        new = broker.add_chat(agent="claude", user=OWNER, workspace="new")
        newest = broker.add_chat(agent="claude", user=OWNER, workspace="newest")
        broker.add_chat(agent="claude", user=GUEST, workspace="guest")            # a chat of another user
        broker.add_chat(agent="opencode", user=OWNER, workspace="other_agent")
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
            f"{current} (current): workspace voice_code_workspace, last change 2026-12-02 10:00 UTC"]
        assert any(r.path == "/agents/claude/chats" and r.query == {"user": OWNER} for r in broker.requests)
        same = await app.commands.run(command="chats", choice=3)
        assert same.lines == [f"{current} is the current agent chat already."] and same.choices == []
        assert not any(r.path.endswith("/chat") for r in broker.requests)

        listed = await app.commands.run(command="chats")
        broker.sessions[session_id]["state"] = "working"                         # a command runs
        busy = await app.commands.run(command="chats", choice=2)
        assert busy.lines[0].startswith("The agent claude works on a command: the agent chat does not change.")
        assert busy.choices == listed.choices and app.agents.chat_id == current
        broker.sessions[session_id]["state"] = "idle"
        other = broker.add_session(agent="claude", client="other", user=OWNER, chat=newest)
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
        old = broker.add_chat(agent="claude", user=OWNER, workspace="old")
        held = broker.add_chat(agent="claude", user=OWNER, workspace="held")
        for chat_id, time in ((old, "2026-12-01T10:00:00Z"), (held, "2026-12-02T10:00:00Z"),
                              (current, "2026-12-03T10:00:00Z")):
            broker.chats[chat_id]["last_modified"] = time
        listed = await app.commands.run(command="delete_chat")
        assert [c.label for c in listed.choices] == [
            "Back",
            f"{current} (current): workspace voice_code_workspace, last change 2026-12-03 10:00 UTC",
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

        other = broker.add_session(agent="claude", client="other", user=OWNER, chat=held)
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
        assert asked.lines == [f"Delete the agent chat {current}, workspace voice_code_workspace?",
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
                                  f"New current agent chat of the agent claude: {new}, workspace voice_code_workspace"]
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
        other = broker.add_chat(agent="claude", user=OWNER, workspace="other")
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
        assert changed.lines == ["The current agent changed to opencode: send 12 again."] and changed.choices == []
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

        async def failing(agent: str, chat_id: str) -> None:
            broker.fail_next = (503, "agent_unavailable")
            await delete(agent=agent, chat_id=chat_id)

        app.agents.link.broker.delete_chat = failing  # type: ignore[method-assign]
        failed = await app.commands.run(command="delete_chat", choice=1)
        new = app.agents.chat_id
        assert new is not None and new != current and current in broker.chats
        assert failed.lines[0].startswith("Agent Broker: the chat ")
        assert failed.lines[1:] == [
            f"New current agent chat of the agent claude: {new}, workspace voice_code_workspace"]
        assert failed.choices == asked.choices
        app.agents.link.broker.delete_chat = delete  # type: ignore[method-assign]
        retried = await app.commands.run(command="delete_chat", choice=1)
        assert retried.lines == [f"The agent chat {current} is deleted."] and current not in broker.chats
        assert app.agents.chat_id == new

    run(tmp_path, store, scenario)
