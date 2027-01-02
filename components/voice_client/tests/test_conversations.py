"""CI tests of the conversations: several conversations of one voice client, with fakes for the models.

The tests use the fake Agent Broker with a scripted agent, and fake front ends.
"""
import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import Path

import pytest
from gustav_agent_broker_client import LogEvent, LogLevel, NoticeKind
from maya_creds import CredentialStore
from voice_rig import USER_PASSWORD, FakeFront, Rig, UTTERANCE, make_rig, spoken_utterance, until, wait_listening

from gustav_voice_code_voice_client import logs, settings
from gustav_voice_code_voice_client.client import LISTENING, SPEAKING, TRANSCRIBING, WORKING, SpeechOff, UnknownEntry
from gustav_voice_code_voice_client.conversation import Conversation
from gustav_voice_code_voice_client.history import HistoryEntry
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue, clean_text
from gustav_voice_code_voice_client.outputs import TEXT_MODE, Delivery, Output, OutputKind, Outputs
from gustav_voice_code_voice_client.languages import VoicePair
from gustav_voice_code_voice_client.speech import Speech
from gustav_voice_code_voice_client.state import ConversationState
from gustav_voice_code_voice_client.users import SessionEndedError

OWNER, GUEST = "user-1", "user-2"


def script(command_id: str, text: str, mode: str) -> list[tuple[str, JsonObject]]:
    language = "pl" if "polsku" in text else "en"
    return [("status", {"kind": "activity", "text": f"status of {text}", "language": "en"}),
            ("reply", {"command_id": command_id, "message": f"reply to {text}", "language": language})]


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[Rig], Awaitable[None]],
        changes: Mapping[str, JsonValue] | None = None) -> None:
    async def main() -> None:
        rig = await make_rig(tmp_path=tmp_path, store=store, script=script, changes=changes)
        try:
            await scenario(rig)
        finally:
            await rig.close()

    asyncio.run(main())


def test_the_same_front_end_and_user_get_the_same_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, front = await rig.open("discord", OWNER)
        again, _ = await rig.open("discord", OWNER)
        app, _ = await rig.open("livekit", OWNER)
        user_id = rig.user_id(OWNER)
        assert again is discord and app is not discord and discord.front is front
        assert [c.key for c in rig.client.conversations()] == [f"discord/{user_id}", f"livekit/{user_id}"]
        assert discord.agents.session_id != app.agents.session_id    # two conversations never share a session
        assert {str(s["user_id"]) for s in rig.broker.sessions.values()} == {user_id}
        assert (discord.username, discord.user_id) == (OWNER, user_id)
        assert len(rig.client.conversations()) == 2

    run(tmp_path, store, scenario)


# --- the session of the user ---------------------------------------------------------------------------------------

def test_a_conversation_needs_a_session_of_its_front_end(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        await rig.account(username=OWNER, discord=True)
        session = await rig.login(front_end="discord", username=OWNER)
        for session_id, front_end in (("unknown", "livekit"), ("", "livekit"), (session.id, "livekit")):
            with pytest.raises(SessionEndedError):
                rig.client.open_conversation(session_id=session_id, front_end=front_end, front=FakeFront())
        assert rig.client.conversations() == []

    run(tmp_path, store, scenario)


def test_the_end_of_the_session_ends_the_connection_and_a_new_login_goes_on(tmp_path: Path,
                                                                           store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, front = await rig.open("livekit", OWNER, history=True)
        assert await app.typed(OWNER, "run the tests", TEXT_MODE)
        await wait_listening(app)
        agent_session, chat = app.agents.session_id, app.agents.chat_id
        commands = len(rig.broker.commands)
        rig.client.users.end_sessions(user_id=app.user_id, reason="the test")
        assert front.session_ends == ["the test"] and not app.connected and not app.has_session
        for operation in (app.start_connection, lambda: app.typed(OWNER, "no session", TEXT_MODE)):
            with pytest.raises(SessionEndedError):
                operation()
        with pytest.raises(SessionEndedError):
            await app.last_entries(count=5)
        with pytest.raises(SessionEndedError):
            await app.list_settings()
        with pytest.raises(SessionEndedError):
            await app.change_setting(name="guard_phrase", value="x")
        with pytest.raises(SessionEndedError):
            await app.change_password(current=USER_PASSWORD, new="another password")
        assert not app.utterance(OWNER, UTTERANCE)
        await asyncio.sleep(0.1)
        assert len(rig.broker.commands) == commands

        again, _ = await rig.open("livekit", OWNER)
        assert again is app and app.connected and app.has_session
        assert (app.agents.session_id, app.agents.chat_id) == (agent_session, chat)
        assert await app.typed(OWNER, "go on", TEXT_MODE)

    run(tmp_path, store, scenario)


def test_the_end_of_an_earlier_session_does_not_end_the_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, front = await rig.open("livekit", OWNER)
        first, = rig.client.users.sessions(user_id=app.user_id)
        await rig.open("livekit", OWNER)
        rig.client.users.logout(session=first)
        assert front.session_ends == [] and app.connected and app.has_session

    run(tmp_path, store, scenario)


def test_a_deleted_user_loses_its_conversations_its_recordings_and_its_data_at_the_agents(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, front = await rig.open("livekit", OWNER, history=True)
        guest, _ = await rig.open("livekit", GUEST, history=True)
        for conversation in (app, guest):
            assert await conversation.typed("7", "run the tests", TEXT_MODE)
            await wait_listening(conversation)
        user_id, other_id = app.user_id, guest.user_id
        assert {p.name for p in (tmp_path / "recordings").iterdir()} == {user_id, other_id}
        await rig.client.users.delete(user_id=user_id)
        assert front.session_ends == ["the user is deleted"]
        await until(lambda: rig.client.users.account(user_id=user_id) is None)
        assert rig.client.conversations() == [guest] and guest.has_session
        assert {p.name for p in (tmp_path / "recordings").iterdir()} == {other_id}
        assert {str(chat["user_id"]) for chat in rig.broker.chats.values()} == {other_id}
        assert {str(session["user_id"]) for session in rig.broker.sessions.values()} == {other_id}
        assert not any(owner == user_id for owner, _ in rig.broker.workspaces)

    run(tmp_path, store, scenario)


def test_two_conversations_run_a_command_at_the_same_time_with_no_output_in_the_wrong_one(
        tmp_path: Path, store: CredentialStore) -> None:
    """Each command and its outputs stay in the conversation that received the command."""
    async def scenario(rig: Rig) -> None:
        discord, discord_front = await rig.open("discord", OWNER)
        app, app_front = await rig.open("livekit", GUEST)
        for round_number in range(3):
            assert discord.utterance("7", spoken_utterance(f"discord command {round_number}"))
            assert app.utterance(GUEST, spoken_utterance(f"app command {round_number}"))
            assert (discord.state, app.state) == (TRANSCRIBING, TRANSCRIBING)    # both record during the transcription
            await asyncio.gather(wait_listening(discord), wait_listening(app))
        typed = app.typed(GUEST, "app typed", TEXT_MODE)
        assert await typed
        await wait_listening(app)
        for front, own, other in ((discord_front, "discord", "app"), (app_front, "app", "discord")):
            texts = front.shown + front.replies + front.spoken
            assert not any(other in text for text in texts), texts
            assert front.shown == [f"{own} command {n}" for n in range(3)]
            assert [f"reply to {own} command {n}" for n in range(3)] == front.replies[:3]
            assert all(f"en|reply to {own} command {n}" in front.spoken for n in range(3))
            assert SPEAKING in front.states and front.states[-1] == LISTENING
        assert app_front.replies[3:] == ["reply to app typed"] and len(discord_front.replies) == 3
        sessions = {str(c["text"]).split(" ")[0]: s for s, c in
                    ((r.path.split("/")[4], r.body) for r in rig.broker.requests
                     if r.method == "POST" and r.path.endswith("/commands") and isinstance(r.body, dict))}
        assert sessions == {"discord": discord.agents.session_id, "app": app.agents.session_id}

    run(tmp_path, store, scenario)


def test_a_message_is_spoken_in_the_current_language_of_the_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, discord_front = await rig.open(front_end="discord", user=OWNER)
        app, app_front = await rig.open(front_end="livekit", user=GUEST)
        assert app.utterance(speaker=GUEST, utterance=spoken_utterance(text="po polsku"))
        await wait_listening(conversation=app)
        assert (app.language, discord.language) == ("pl", "en")
        await app._agent_connection(connected=False)
        await discord._agent_connection(connected=False)
        await until(check=lambda: any("niedost" in text for text in app_front.spoken)
                    and any("not reachable" in text for text in discord_front.spoken))
        assert "pl|Serwer jest niedostępny." in app_front.spoken
        assert "en|Server not reachable." in discord_front.spoken

    run(tmp_path=tmp_path, store=store, scenario=scenario)


def test_each_conversation_has_its_own_language_agent_and_state_entry(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, _ = await rig.open("discord", OWNER)
        app, app_front = await rig.open("livekit", GUEST)
        assert app.utterance(GUEST, spoken_utterance("po polsku"))
        await wait_listening(app)
        assert (app.language, discord.language) == ("pl", "en")      # the language of the last reply, for each one
        assert "pl|reply to po polsku" in app_front.spoken
        await app.agents.select_agent("opencode")
        await app.agents.wait_state(lambda s: s is not None, 5)
        assert (app.agent, discord.agent) == ("opencode", "claude")
        stored = {}
        for conversation in (discord, app):
            state = ConversationState(database=rig.client.database, front_end=conversation.front_end,
                                      user_id=conversation.user_id)
            await state.load()
            stored[conversation.key] = state
        assert (stored[discord.key].agent, stored[discord.key].sessions) == (
            None, {"claude": discord.agents.session_id})
        assert stored[app.key].agent == "opencode"
        assert set(stored[app.key].sessions) == {"claude", "opencode"}   # one agent session for each agent it used
        assert app.agent_state is not None and app.agent_chat is not None and app_front.agent_changes > 0

    run(tmp_path, store, scenario)


def test_one_speech_worker_makes_the_parts_of_two_conversations_in_turns(tmp_path: Path,
                                                                        store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        first, first_front = await rig.open("discord", OWNER)
        second, second_front = await rig.open("livekit", GUEST)
        rig.voices.delay_s = 0.02                              # each part takes time on the one worker
        rig.voices.made.clear()
        await asyncio.gather(first.feedback.say("A one. A two. A three. A four."),
                             second.feedback.say("B one. B two. B three. B four."))
        made = [text[3] for text in rig.voices.made]
        assert sorted(made) == ["A"] * 4 + ["B"] * 4
        # A conversation gives its next part only after its part before is made: no conversation makes all
        # its parts before the other one starts.
        assert made != ["A"] * 4 + ["B"] * 4 and made != ["B"] * 4 + ["A"] * 4
        assert max(len(run) for run in "".join(made).replace("AB", "A B").replace("BA", "B A").split()) <= 2
        await wait_listening(first)
        await wait_listening(second)
        # Sound 1 follows the speech, as after each spoken output.
        assert first_front.spoken == [f"en|A {n}." for n in ("one", "two", "three", "four")] + ["<listen>"]
        assert second_front.spoken == [f"en|B {n}." for n in ("one", "two", "three", "four")] + ["<listen>"]

    run(tmp_path, store, scenario)


def test_without_a_connection_the_channel_voice_delivers_nothing_and_no_recording_is_made(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, connect=False)
        rig.voices.made.clear()
        done = conversation.typed(OWNER, "run the tests", TEXT_MODE)
        assert await done
        await wait_listening(conversation)
        assert front.replies == ["reply to run the tests"]       # the other channels deliver
        assert front.spoken == [] and rig.voices.made == []       # no speech is made
        assert front.shown == []                                  # a typed command is no spoken input
        assert not (tmp_path / "recordings").exists()
        conversation.start_connection()
        first = conversation.recorder.current
        assert conversation.utterance(OWNER, UTTERANCE)
        await wait_listening(conversation)
        assert "en|reply to git push the branch" in front.spoken
        conversation.end_connection()
        assert conversation.recorder.current is None and not conversation.connected
        conversation.start_connection()                           # a new connection is a new recording
        assert conversation.recorder.current not in (None, first)
        folder = tmp_path / "recordings" / str(first)
        lines = [json.loads(line) for line in (folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
        assert {line["conversation"] for line in lines} == {conversation.key}
        assert [line["kind"] for line in lines if line["kind"] in ("input", "reply")] == ["input", "reply"]
        assert rig.client.cleanup_recordings() == []              # nothing is old

    run(tmp_path, store, scenario)


def test_a_lifecycle_notice_of_the_broker_stream_goes_to_each_conversation_with_that_agent(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, discord_front = await rig.open("discord", OWNER)
        app, app_front = await rig.open("livekit", GUEST)
        other, other_front = await rig.open("livekit", OWNER)
        await other.agents.select_agent("opencode")
        await until(lambda: rig.broker.broker_connects > 0)
        await asyncio.sleep(0.1)
        logged: list[logging.LogRecord] = []
        handler = logging.Handler()
        setattr(handler, "emit", logged.append)
        logs.get(component="claude").addHandler(handler)
        rig.broker.push_broker("notice", {"agent": "claude", "kind": "lifecycle",
                                          "command_id": None, "text": "The agent claude stopped.", "language": "en"})
        rig.broker.push_broker("log", {"agent": "claude", "component": "api", "level": "ERROR",
                                       "time": "2026-12-06T10:00:00Z", "message": "it failed"})
        await until(lambda: len(discord_front.text.posted) == 1 and len(app_front.text.posted) == 1 and logged != [])
        await asyncio.sleep(0.1)
        logs.get(component="claude").removeHandler(handler)
        for front in (discord_front, app_front):
            assert [(o.kind, o.text, o.notice_kind) for o in front.text.posted] == [
                (OutputKind.NOTICE, "The agent claude stopped.", "lifecycle")]
        assert other_front.text.posted == []                      # its current agent is another agent
        assert [record.getMessage() for record in logged] == ["api: it failed"]      # one time
        assert logged[0].levelno == logging.ERROR
        line: JsonObject = {"kind": "error", "text": "it failed"}       # a status of each administrator with the agent
        assert discord.feedback.latest_status == line and app.feedback.latest_status == line
        assert other.feedback.latest_status is None

    run(tmp_path, store, scenario)


def test_status_lines_of_a_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, _ = await rig.open("discord", OWNER)
        lines = conversation.status_lines()
        assert [line.split(":")[0] for line in lines] == [
            "uptime", "git commit", "voice connection", "state", "language", "free memory", "model files"]
        assert lines[2:5] == ["voice connection: connected", "state: Listening", "language: en"]

    run(tmp_path, store, scenario)


def test_an_error_log_line_is_a_status_of_each_conversation_of_an_administrator_with_that_agent(
        tmp_path: Path, store: CredentialStore) -> None:
    """A log line names no agent session: it can come from the work of another user."""
    async def scenario(rig: Rig) -> None:
        line = LogEvent("claude", "api", LogLevel.ERROR, "2026-12-15T08:00:00Z", "secret of a command failed")
        status: JsonObject = {"kind": "error", "text": "secret of a command failed"}
        discord, discord_front = await rig.open("discord", OWNER)
        app, app_front = await rig.open("livekit", OWNER)                # the same agent as the Discord conversation
        guest, guest_front = await rig.open("livekit", GUEST, administrator=False)
        other, _ = await rig.open("livekit", "user-3")
        await other.agents.select_agent("opencode")
        changes = app_front.agent_changes
        await rig.client.link.dispatch(line)
        assert discord.feedback.latest_status == status and app.feedback.latest_status == status
        assert app_front.agent_changes == changes + 1                    # the front end gives the new status
        assert guest.feedback.latest_status is None and guest.latest_status is None
        assert other.feedback.latest_status is None
        await rig.client.link.dispatch(LogEvent("claude", "api", LogLevel.WARNING, "t", "only a warning"))
        assert discord.feedback.latest_status == status

        # The account type is read when the line comes.
        app.feedback.drop_cues()
        await rig.client.users.set_administrator(user_id=app.user_id, administrator=False)
        await rig.client.link.dispatch(line)
        assert app.feedback.latest_status is None
        assert not any("secret" in text for text in guest_front.spoken + discord_front.spoken)

    run(tmp_path, store, scenario)


def test_half_of_a_surrogate_pair_does_not_stop_a_conversation(tmp_path: Path, store: CredentialStore) -> None:
    """A cut emoji in a typed command and in a reply: each text arrives, and the conversation listens again."""
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        assert await conversation.typed(OWNER, "an emoji \ud83d", TEXT_MODE)
        await wait_listening(conversation)
        assert front.replies == ["reply to an emoji \ufffd"]
        session = conversation.agents.session_id
        assert session is not None
        notice = json.dumps({"agent": "claude", "session": session, "kind": "background_result", "command_id": None,
                             "text": "cut \ude00 text", "language": "en"})         # JSON can escape a half
        rig.broker.push_raw(session, f"event: notice\ndata: {notice}\n\n".encode())
        await until(lambda: len(front.text.posted) == 2)
        await wait_listening(conversation)
        status = json.dumps({"agent": "claude", "session": session, "kind": "activity", "text": "half \ud83d",
                             "language": "en"})
        rig.broker.push_raw(session, f"event: status\ndata: {status}\n\n".encode())
        await until(lambda: (conversation.feedback.latest_status or {}).get("text") == "half \ufffd")
        entries = await conversation.last_entries(count=10)
        assert [e.text for e in entries] == ["an emoji \ufffd", "reply to an emoji \ufffd", "cut \ufffd text"]
        assert clean_text(text="\ud83d\ude00 ok") == "\U0001f600 ok"           # the two halves are one character

    run(tmp_path, store, scenario)


def test_a_conversation_whose_start_failed_can_start_again(tmp_path: Path, store: CredentialStore,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(rig: Rig) -> None:
        await rig.account(username=OWNER)
        session = await rig.login(front_end="livekit", username=OWNER)
        conversation = rig.client.open_conversation(session_id=session.id, front_end="livekit", front=FakeFront())
        start = conversation.agents.start

        async def fail() -> None:
            raise RuntimeError("the start failed")

        reasons: list[str] = []
        early = conversation.typed(OWNER, "before the start", TEXT_MODE, None, reasons.append)
        assert not early.done()                                  # it waits for the start

        async def fail_later() -> None:
            waits.append(conversation.typed(OWNER, "during the start", TEXT_MODE, None, reasons.append))
            await fail()

        waits: list[asyncio.Future[bool]] = []
        monkeypatch.setattr(conversation.agents, "start", fail_later)
        with pytest.raises(RuntimeError):
            await conversation.start()
        assert [job.done() and job.result() for job in (early, waits[0])] == [False, False]
        assert early.done() and waits[0].done() and reasons == ["unreachable", "unreachable"]
        assert not await conversation.typed(OWNER, "after the failure", TEXT_MODE)
        await wait_listening(conversation)                       # the state does not stay Working
        monkeypatch.setattr(conversation.agents, "start", start)
        await conversation.start()
        await conversation.agents.wait_state(lambda s: s is not None, 5)
        assert await conversation.typed(OWNER, "run the tests", TEXT_MODE)

    run(tmp_path, store, scenario)


COMMAND = "0d9c1a52-6f0e-4b53-9a3e-2f6f7c1d8e10"
STATUS, REPLY = "The audio test works, and your", "The audio test works, and your sentence came through clearly."


class AgentOf:
    """The events of the agent of a conversation, in the order that a test gives. The fake Agent Broker sends
    them."""

    def __init__(self, rig: Rig, conversation: Conversation):
        self._rig, self._conversation = rig, conversation

    async def _send(self, event: str, fields: JsonObject) -> None:
        agents = self._conversation.agents
        assert agents.session_id is not None
        self._rig.broker.push(agents.session_id, event, {"agent": agents.agent, "session": agents.session_id, **fields})
        await asyncio.sleep(0.05)                    # the conversation has the event now

    async def works(self, status: str = STATUS) -> None:
        await self._send(event="state", fields={"state": "working"})
        await self._send(event="status", fields={"kind": "activity", "text": status, "language": "en"})

    async def replies(self, text: str = REPLY) -> None:
        await self._send(event="reply", fields={"command_id": COMMAND, "message": text, "language": "en"})

    async def notice(self, kind: NoticeKind, text: str) -> None:
        await self._send(event="notice", fields={"kind": kind.value, "command_id": COMMAND, "text": text,
                                                 "language": "en"})

    async def is_idle(self) -> None:
        await self._send(event="state", fields={"state": "idle"})


@pytest.mark.parametrize("waits_for", ["gap", "speech", "channel"])
@pytest.mark.parametrize("cue", ["on demand", "automatic"])
def test_a_reply_drops_a_status_cue_that_did_not_start_to_play(tmp_path: Path, store: CredentialStore,
                                                               waits_for: str, cue: str) -> None:
    """The agent gives the first words of its reply as a status directly before the reply. The cue of this
    status waits; then the user hears the same words two times."""
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        agent = AgentOf(rig, conversation)
        if cue == "automatic":
            conversation.feedback._first_s = lambda: 0.05        # the first cue comes with the first status
        await conversation.listen_sound()                        # the gap of the channel starts after this sound
        if waits_for == "speech":
            rig.voices.delay_s = 0.5                             # the speech worker makes the cue for this time
        elif waits_for == "channel":
            front.play_s = 0.5
            asyncio.ensure_future(conversation.feedback.say("A message."))
            await until(lambda: front.spoken == ["<listen>", "en|A message."])
        await agent.works()                                      # command sent, then the status
        if cue == "on demand":
            asyncio.ensure_future(conversation.feedback.on_demand())
        await asyncio.sleep(0.15)                                # the automatic cue started; each cue waits now
        assert front.spoken[1:] in ([], ["en|A message."])
        await agent.replies()
        rig.voices.delay_s = 0.0
        await asyncio.sleep(0.6)                                 # the agent still works: no cue of the old status
        assert not await conversation.feedback.on_demand()       # also when the user speaks
        await agent.is_idle()
        await wait_listening(conversation)
        heard = [text for text in front.spoken if text not in ("<listen>", "en|A message.")]
        assert heard == [f"en|{REPLY}"]

    run(tmp_path, store, scenario, changes={"outputs.voice.gap_s": 0.5 if waits_for == "gap" else 0,
                                            "feedback.narration_first_s": 30, "feedback.narration_interval_s": 1,
                                            "feedback.status_cooldown_s": 0})


def test_a_status_cue_that_plays_ends_before_the_reply(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        agent = AgentOf(rig, conversation)
        front.play_s = 0.3
        await agent.works(status="Reading the file. Then the tests.")
        asyncio.ensure_future(conversation.feedback.on_demand())
        await until(lambda: front.spoken == ["en|Reading the file."])         # the cue plays
        await agent.replies()
        await agent.is_idle()
        await wait_listening(conversation)
        assert front.spoken[:3] == ["en|Reading the file.", "en|Then the tests.", f"en|{REPLY}"]

    run(tmp_path, store, scenario, changes={"feedback.narration_first_s": 30})


def test_only_a_notice_that_ends_the_work_drops_a_waiting_status_cue(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        agent = AgentOf(rig, conversation)
        for kind, text, cue_spoken in ((NoticeKind.BACKGROUND_RESULT, "The build is ready.", True),
                                       (NoticeKind.COMMAND_FAILED, "The command failed.", False)):
            front.spoken.clear()
            await conversation.listen_sound()
            await agent.works(status="Reading the file.")
            asyncio.ensure_future(conversation.feedback.on_demand())         # this cue waits for the gap
            await asyncio.sleep(0.1)
            await agent.notice(kind=kind, text=text)
            await until(lambda: f"en|{text}" in front.spoken)
            await agent.is_idle()
            await wait_listening(conversation)
            assert ("en|Reading the file." in front.spoken) is cue_spoken, kind

    run(tmp_path, store, scenario, changes={"outputs.voice.gap_s": 0.3, "feedback.narration_first_s": 30,
                                            "feedback.status_cooldown_s": 0})


def test_a_status_cue_and_a_message_are_speech_like_a_reply(tmp_path: Path, store: CredentialStore) -> None:
    """Each spoken text sets the state Speaking while it plays or waits, not only a reply or a notice."""
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        agent = AgentOf(rig, conversation)
        front.play_s = 0.1
        await agent.works(status="Reading the file.")
        front.states.clear()
        assert await conversation.feedback.on_demand()
        assert front.states == [SPEAKING, WORKING]
        await agent.is_idle()
        await wait_listening(conversation)
        front.states.clear()
        await conversation.feedback.say("A message.")
        await wait_listening(conversation)
        assert front.states == [SPEAKING, LISTENING]
        assert front.spoken[-1] == "<listen>"                  # sound 1 after the speech, as after a reply

    run(tmp_path, store, scenario, changes={"feedback.narration_first_s": 30, "feedback.status_cooldown_s": 0})


# --- hold of the speech ------------------------------------------------------------------------------------------

def test_a_hold_drops_each_output_and_speaks_nothing_after_it(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True, connect=False)
        conversation.hold(active=True)
        assert not conversation.held                             # no connection: no hold
        conversation.start_connection()
        other, other_front = await rig.open("discord", OWNER)

        changes = front.agent_changes
        conversation.hold(active=True)
        conversation.hold(active=True)                           # a repeated value changes nothing
        assert conversation.held and front.agent_changes == changes + 1
        states = len(front.states)
        assert await conversation.typed(OWNER, "run it", TEXT_MODE)
        await until(lambda: front.replies == ["reply to run it"])            # the text channel has it at once
        await wait_listening(conversation)
        session = conversation.agents.session_id
        assert session is not None
        rig.broker.push(session, "notice", {"agent": "claude", "session": session, "kind": "background_result",
                                            "command_id": None, "text": "The job ended.", "language": "en"})
        await until(lambda: len(front.text.posted) == 2)
        await asyncio.wait_for(conversation.feedback.say("A message."), 1)   # the sender does not wait for the hold
        await conversation.feedback.say("A cue.", kind=OutputKind.CUE)
        await conversation.listen_sound()
        await asyncio.sleep(0.1)
        assert front.spoken == [] and rig.voices.made == []      # nothing is played, and no speech is made
        assert SPEAKING not in front.states[states:] and conversation.state == LISTENING
        assert [e.text for e in await conversation.last_entries(count=5)] == ["run it", "reply to run it",
                                                                              "The job ended."]
        assert await other.typed(OWNER, "the other one", TEXT_MODE)          # another conversation speaks
        await until(lambda: "en|reply to the other one" in other_front.spoken)

        conversation.hold(active=False)
        assert not conversation.held
        await asyncio.sleep(0.2)
        assert front.spoken == [] and conversation.state == LISTENING
        assert rig.voices.made == ["en|reply to the other one"]
        assert await conversation.typed(OWNER, "run more", TEXT_MODE)        # a new output is spoken
        await until(lambda: "en|reply to run more" in front.spoken)
        await wait_listening(conversation)
        assert not any("run it" in text or "job" in text or "message" in text for text in front.spoken)

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("short", [False, True])
def test_a_hold_cuts_the_output_that_plays_and_drops_the_output_that_waits(
        tmp_path: Path, store: CredentialStore, short: bool) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        front.play_s = 0.3
        rig.voices.delay_s = 0.05
        playing = asyncio.ensure_future(conversation.feedback.send(
            conversation._entry_output(OutputKind.REPLY, "One. Two. Three.", "en")))
        await until(lambda: front.spoken == ["en|One."])
        waiting = asyncio.ensure_future(conversation.feedback.say("Next. Last. And more. And the end."))
        await asyncio.sleep(0.02)                                # it waits for the channel
        assert conversation.state == SPEAKING
        conversation.hold(active=True)
        if short:
            conversation.hold(active=False)                      # a hold of no time drops them too
        await asyncio.wait_for(asyncio.gather(playing, waiting), 1)
        await asyncio.sleep(0.1)                                 # the worker ends the part that it makes
        made = len(rig.voices.made)
        front.play_s = 0.005
        conversation.hold(active=False)
        await wait_listening(conversation)
        await asyncio.sleep(0.3)
        assert len(rig.voices.made) == made                      # no part of a dropped output is made
        assert [text for text in front.spoken if text != "<listen>"] == ["en|One."]

    run(tmp_path, store, scenario)


def test_the_end_of_the_connection_ends_the_hold_and_the_next_connection_speaks_nothing_of_it(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        conversation.hold(active=True)
        await conversation.feedback.say("During the call.")
        conversation.end_connection()
        assert not conversation.held
        conversation.start_connection()
        await asyncio.sleep(0.1)
        assert front.spoken == [] and conversation.state == LISTENING

    run(tmp_path, store, scenario)


# --- replay of an entry --------------------------------------------------------------------------------------------

async def entries_of(conversation: Conversation, *texts: str) -> list[int]:
    """Make a reply entry for each text while the speech is off. Return the IDs."""
    conversation.hold(active=True)
    for text in texts:
        await conversation.feedback.send(conversation._entry_output(OutputKind.REPLY, text, "pl"))
    conversation.hold(active=False)
    return [entry.id for entry in await conversation.last_entries(count=len(texts))]


def test_a_replay_speaks_an_entry_again_in_the_queue_and_makes_no_new_entry(tmp_path: Path,
                                                                           store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        first, _ = await entries_of(conversation, "One. Two.", "Other.")
        posted = len(front.text.posted)
        front.play_s = 0.1

        before = asyncio.ensure_future(conversation.feedback.say("Before."))
        await until(lambda: front.spoken == ["en|Before."])
        await conversation.start_replay(entry_id=first)
        await conversation.start_replay(entry_id=first)                      # a second start changes nothing
        assert conversation.replayed_entry == first and conversation.state == SPEAKING       # it waits
        after = asyncio.ensure_future(conversation.feedback.say("After."))
        await asyncio.gather(before, after)
        await wait_listening(conversation)
        assert front.spoken == ["en|Before.", "pl|One.", "pl|Two.", "en|After.", "<listen>"]
        assert conversation.replayed_entry is None and conversation.language == "en"
        assert len(front.text.posted) == posted and len(await conversation.last_entries(count=9)) == 2
        front.spoken.clear()
        await conversation.start_replay(entry_id=first)                      # again, after its end
        await until(lambda: front.spoken[:2] == ["pl|One.", "pl|Two."])

    run(tmp_path, store, scenario)


def test_a_replay_waits_for_the_gap_of_the_speech(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        entry, = await entries_of(conversation, "One.")
        await conversation.feedback.say("Before.")
        await conversation.start_replay(entry_id=entry)
        await asyncio.sleep(0.2)
        assert front.spoken == ["en|Before."] and conversation.replayed_entry == entry
        await until(lambda: "pl|One." in front.spoken)

    run(tmp_path, store, scenario, changes={"outputs.voice.gap_s": 0.5})


def test_a_replay_stops_while_it_plays_and_while_it_waits(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        long_text = " ".join(f"Part {number}." for number in range(20))
        first, second = await entries_of(conversation, long_text, "Other.")
        rig.voices.delay_s = 0.02
        front.play_s = 0.3
        await conversation.start_replay(entry_id=first)
        await until(lambda: front.spoken == ["pl|Part 0."])
        conversation.stop_replay(entry_id=second)                # not the one that plays: nothing changes
        assert conversation.replayed_entry == first
        changes = front.agent_changes
        conversation.stop_replay(entry_id=first)
        assert conversation.replayed_entry is None and front.agent_changes == changes + 1
        front.play_s = 0.005
        await wait_listening(conversation)
        assert front.spoken == ["pl|Part 0.", "<listen>"]

        front.spoken.clear()
        front.play_s = 0.3
        before = asyncio.ensure_future(conversation.feedback.say("Before."))
        await until(lambda: front.spoken == ["en|Before."])
        rig.voices.made.clear()
        await conversation.start_replay(entry_id=first)
        conversation.stop_replay(entry_id=first)
        await before
        await wait_listening(conversation)
        await asyncio.sleep(0.2)
        assert front.spoken == ["en|Before.", "<listen>"]
        assert len(rig.voices.made) <= 1                         # the speech worker does not work for it

        front.spoken.clear()
        await conversation.start_replay(entry_id=first)
        await until(lambda: front.spoken == ["pl|Part 0."])
        await conversation.start_replay(entry_id=second)         # another entry takes its place
        assert conversation.replayed_entry == second
        await until(lambda: front.spoken == ["pl|Part 0.", "pl|Other."])
        await wait_listening(conversation)

    run(tmp_path, store, scenario)


def test_a_replay_is_refused_for_an_unknown_entry_and_while_the_speech_is_off(tmp_path: Path,
                                                                             store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        other, _ = await rig.open("livekit", GUEST, history=True)
        without, _ = await rig.open("discord", OWNER)
        entry, = await entries_of(conversation, "One. Two.")
        foreign, = await entries_of(other, "A secret of the other user.")
        for target, entry_id in ((conversation, 9999), (conversation, foreign), (without, entry)):
            with pytest.raises(UnknownEntry):
                await target.start_replay(entry_id=entry_id)
            assert target.replayed_entry is None and target.state == LISTENING

        front.play_s = 0.3
        await conversation.start_replay(entry_id=entry)
        await until(lambda: front.spoken == ["pl|One."])
        conversation.hold(active=True)                           # a hold ends the replay
        assert conversation.replayed_entry is None and conversation.state == LISTENING
        with pytest.raises(SpeechOff):
            await conversation.start_replay(entry_id=entry)
        await asyncio.sleep(0.05)
        conversation.hold(active=False)
        await asyncio.sleep(0.2)
        assert front.spoken == ["pl|One."]
        await conversation.start_replay(entry_id=entry)
        conversation.end_connection()                            # the end of the connection too
        with pytest.raises(SpeechOff):
            await conversation.start_replay(entry_id=entry)
        conversation.start_connection()
        await asyncio.sleep(0.2)
        assert [text for text in front.spoken if text != "<listen>"] == ["pl|One."]
        assert conversation.replayed_entry is None

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("event", ["stop", "hold", "end"])
def test_a_replay_that_waits_for_the_history_store_does_not_start_after_its_stop(
        tmp_path: Path, store: CredentialStore, event: str) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        entry, = await entries_of(conversation, "One.")
        start = asyncio.ensure_future(conversation.start_replay(entry_id=entry))
        await asyncio.sleep(0)                                   # the read of the history runs
        assert not start.done()
        if event == "stop":
            conversation.stop_replay(entry_id=entry)
        elif event == "hold":
            conversation.hold(active=True)
            conversation.hold(active=False)
        else:
            conversation.end_connection()
            conversation.start_connection()
        await start
        await asyncio.sleep(0.2)
        assert front.spoken == [] and conversation.replayed_entry is None

    run(tmp_path, store, scenario)


# --- order of the outputs of a channel ---------------------------------------------------------------------------

def test_outputs_that_are_sent_close_together_are_spoken_in_their_order(tmp_path: Path,
                                                                       store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        front.play_s = 0.2
        sends = [asyncio.ensure_future(conversation.feedback.say("One. Two. Three.")),      # its speech needs time
                 asyncio.ensure_future(conversation.feedback.say("Next.")),
                 asyncio.ensure_future(conversation.listen_sound())]
        await until(lambda: front.spoken == ["en|One."])
        await until(lambda: "en|Next." in rig.voices.made, timeout=0.3)      # made while the first output plays
        await asyncio.wait_for(asyncio.gather(*sends), 5)
        await wait_listening(conversation)
        # The second sound 1 follows the end of the speech.
        assert front.spoken == ["en|One.", "en|Two.", "en|Three.", "en|Next.", "<listen>", "<listen>"]

    run(tmp_path, store, scenario)


class SlowChannel:
    """A channel whose work for an output takes the time of ``work_s``. The output ``bad`` fails in it."""

    id = "slow"
    default_gap_s = 0.0

    def __init__(self, work_s: Mapping[str, float]):
        self.work_s = work_s
        self.delivered: list[str] = []

    def accepts(self, output: Output) -> bool:
        return True

    async def prepare(self, output: Output) -> Delivery:
        await asyncio.sleep(self.work_s.get(output.text, 0.0))
        if output.text == "bad":
            raise RuntimeError("the channel cannot make it")

        async def deliver() -> None:
            self.delivered.append(output.text)
        return deliver


def test_an_output_that_fails_is_cancelled_or_is_dropped_does_not_stop_the_next_output_of_its_channel() -> None:
    async def scenario() -> list[str]:
        channel = SlowChannel({"bad": 0.05, "slow": 0.15, "cancelled": 0.3, "dropped": 0.05})
        outputs = Outputs(lambda channel_id, default: default)
        outputs.add(channel)
        def wanted(text: str) -> Callable[[], bool]:
            return lambda: text != "dropped"

        sends = [asyncio.ensure_future(outputs.send(Output(OutputKind.MESSAGE, text), wanted=wanted(text)))
                 for text in ("bad", "slow", "cancelled", "dropped", "fast")]
        await asyncio.sleep(0.02)
        sends[2].cancel()
        await asyncio.wait_for(asyncio.gather(*sends, return_exceptions=True), 2)
        return channel.delivered

    assert asyncio.run(scenario()) == ["slow", "fast"]           # the order of the sends, not of the end of the work


# --- the spoken text and the times of the words ---------------------------------------------------------------------

def test_a_reply_is_spoken_through_the_speech_filters_and_the_text_stays_for_the_other_channels(
        tmp_path: Path, store: CredentialStore) -> None:
    """The channel voice speaks the filtered text; the text channel and the history keep the text of the agent; the
    front end gets the words of each sentence with the entry ID; the history gets the words after the speech."""
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        text = "see `src/main.py` (line 3). Push to https://github.com/npstash/x"
        await conversation.typed(OWNER, text, TEXT_MODE)
        await wait_listening(conversation)
        assert front.spoken[:2] == ["en|reply to see main.", "en|Push to github.com"]
        assert front.replies == [f"reply to {text}"]
        for _ in range(100):
            entries = [e for e in await conversation.last_entries(count=5) if e.kind == "reply"]
            if entries and entries[0].spoken_words:
                break
            await asyncio.sleep(0.02)
        reply, = entries
        assert (reply.text, reply.spoken_text) == (f"reply to {text}", "reply to see main. Push to github.com")
        assert reply.spoken_words is not None
        spoken = reply.spoken_text or ""
        assert [spoken[w.start:w.end] for w in reply.spoken_words] == ["reply", "to", "see", "main.", "Push", "to",
                                                                      "github.com"]
        assert [(w.start_ms, w.end_ms) for w in reply.spoken_words][:4] == [(0, 100), (100, 200), (200, 300),
                                                                           (300, 400)]
        # Each word maps to the text of the entry. The words of a replacement map to the whole replaced text. The fake
        # voice keeps the punctuation in a word: "main." ends with the full stop after the removed parentheses.
        assert [reply.text[w.text_start:w.text_end] for w in reply.spoken_words] == [
            "reply", "to", "see", "src/main.py` (line 3).", "Push", "to", "https://github.com/npstash/x"]
        assert [(entry, [spoken[w.start:w.end] for w in words]) for entry, words in front.timings] == [
            (reply.id, ["reply", "to", "see", "main."]), (reply.id, ["Push", "to", "github.com"])]
        typed = [e for e in await conversation.last_entries(count=5) if e.kind == "typed"]
        assert typed[0].spoken_text is None and typed[0].spoken_words is None
        # A replay runs the filters of now again and gives the words again, with no change of the history.
        rig.client.conf.set("speech.filters", ["markdown"])          # applies at once
        front.timings.clear()
        front.spoken.clear()
        await conversation.start_replay(entry_id=reply.id)
        await until(lambda: len(front.timings) == 2)
        await wait_listening(conversation)
        assert front.spoken[0] == "en|reply to see src/main.py (line 3)."
        assert front.timings[0][0] == reply.id and len(front.timings[0][1]) == 6
        assert [reply.text[w.text_start:w.text_end] for w in front.timings[0][1]] == [
            "reply", "to", "see", "src/main.py", "(line", "3)."]
        again = await conversation.history.entry(
            front_end="livekit", user_id=conversation.user_id, entry_id=reply.id) \
            if conversation.history is not None else None
        assert again == reply

    run(tmp_path, store, scenario)


def test_the_word_times_of_the_sentences_keep_their_order_when_the_entry_is_stored_between_two_sentences(
        tmp_path: Path, store: CredentialStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The history gives the ID of the entry in the step of the event loop in which the second sentence is made."""
    async def scenario(rig: Rig) -> None:
        stored, release = asyncio.Event(), asyncio.Event()
        add, speech = rig.client.history.add, rig.client.speech

        async def held_add(entry: HistoryEntry) -> int | None:
            key = await add(entry=entry)
            stored.set()
            await release.wait()
            return key

        async def parts(text: str, pair: VoicePair) -> AsyncIterator[Speech]:
            async for part in speech(text=text, pair=pair):
                yield part
            if text == "Two.":
                await stored.wait()
                release.set()               # the sentence is made in this step; the history goes on in the next one

        monkeypatch.setattr(rig.client.history, "add", held_add)
        monkeypatch.setattr(rig.client, "speech", parts)
        conversation, front = await rig.open(front_end="livekit", user=OWNER, history=True)
        await conversation.feedback.send(
            output=conversation._entry_output(kind=OutputKind.REPLY, text="One. Two.", language="en"))
        await until(check=lambda: len(front.timings) == 2)
        reply, = await conversation.last_entries(count=5)
        assert [(entry, [reply.text[w.start:w.end] for w in words]) for entry, words in front.timings] == [
            (reply.id, ["One."]), (reply.id, ["Two."])]

    run(tmp_path=tmp_path, store=store, scenario=scenario)


def test_a_notice_is_spoken_through_the_speech_filters_too(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, history=True)
        agent_session = conversation.agents.session_id
        assert agent_session is not None
        rig.broker.push(agent_session, "notice", {"agent": "claude", "session": agent_session,
                                                   "kind": "background_result", "command_id": None,
                                                   "text": "**Done** (all green).", "language": "en"})
        await until(lambda: "en|Done." in front.spoken)
        assert [o.text for o in front.text.posted if o.kind is OutputKind.NOTICE] == ["**Done** (all green)."]

    run(tmp_path, store, scenario)


def test_the_prompt_gets_the_context_terms_of_the_last_reply_of_the_current_agent_chat(
        tmp_path: Path, store: CredentialStore) -> None:
    """The prompt of an utterance is VOCABULARY_PROMPT, then the context terms of the last reply; the recording has
    the context terms; the echo check covers them; a new agent chat clears them."""
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER)
        vocabulary = conversation.shared.languages.prompt()
        assert conversation.utterance(OWNER, UTTERANCE)          # no reply yet: the vocabulary only
        await wait_listening(conversation)
        assert rig.transcriber.prompts == [vocabulary]
        await conversation.typed(OWNER, "check maya_auth and OpenVINO", TEXT_MODE)
        await wait_listening(conversation)
        # The models give different words, and the text holds three terms of the prompt in a row: dropped.
        rig.transcriber.raw_text, rig.transcriber.guard_text = "SDK maya_auth OpenVINO", "SDK maya auth OpenVINO"
        shown = len(front.shown)
        assert conversation.utterance(OWNER, UTTERANCE)
        await wait_listening(conversation)
        assert rig.transcriber.prompts[-1] == f"{vocabulary} maya_auth, OpenVINO"
        assert len(front.shown) == shown
        # A new agent chat: the vocabulary only, and the same texts are no echo.
        created = await conversation.commands.run(command="new_chat")
        assert created.lines[0].startswith("New chat")
        assert conversation.utterance(OWNER, UTTERANCE)
        await wait_listening(conversation)
        assert rig.transcriber.prompts[-1] == vocabulary
        assert len(front.shown) == shown + 1
        folder = tmp_path / "recordings" / str(conversation.recorder.current)
        lines = [json.loads(line) for line in (folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
        inputs = [line for line in lines if line["kind"] in ("input", "discarded")]
        assert [(line["kind"], line.get("context_terms")) for line in inputs] == [
            ("input", []), ("input", None), ("discarded", ["maya_auth", "OpenVINO"]), ("input", [])]

    run(tmp_path, store, scenario, changes={"transcription.context_terms_max": 2,
                                            "transcription.agree_below_ms": 0})
