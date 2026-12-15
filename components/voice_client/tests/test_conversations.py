"""CI tests of the conversations: several conversations of one voice client, with fakes for the models.

The tests use the fake Agent Broker with a scripted agent, and fake front ends.
"""
import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

import pytest
from gustaw_agent_broker_client import LogEvent, LogLevel
from maya_auth import CredentialStore
from voice_rig import FakeFront, Rig, UTTERANCE, make_rig, spoken_utterance, until, wait_listening

from gustaw_voice_code_voice_client import settings
from gustaw_voice_code_voice_client.client import LISTENING, SPEAKING, WORKING
from gustaw_voice_code_voice_client.config import ConfigError
from gustaw_voice_code_voice_client.conversation import SpeechSide
from gustaw_voice_code_voice_client.jsontypes import JsonObject, JsonValue, clean_text
from gustaw_voice_code_voice_client.outputs import TEXT_MODE, OutputKind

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


def state_entries(tmp_path: Path) -> JsonObject:
    data = json.loads((tmp_path / "state" / "agents.json").read_text(encoding="utf-8"))
    entries = data["conversations"]
    assert isinstance(entries, dict)
    return entries


def test_the_same_front_end_and_user_get_the_same_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        discord, front = await rig.open("discord", OWNER)
        again = rig.client.open_conversation(front_end="discord", user=OWNER, front=front, administrator=False)
        app, _ = await rig.open("livekit", OWNER)
        assert again is discord and app is not discord
        assert not discord.administrator                     # an open conversation takes the new flag
        assert [c.key for c in rig.client.conversations()] == [f"discord/{OWNER}", f"livekit/{OWNER}"]
        assert discord.agents.session_id != app.agents.session_id    # two conversations never share a session
        assert {str(s["user"]) for s in rig.broker.sessions.values()} == {OWNER}
        with pytest.raises(ConfigError, match="is not a user ID"):
            rig.client.open_conversation(front_end="livekit", user="Not A User", front=front)
        assert len(rig.client.conversations()) == 2

    run(tmp_path, store, scenario)


def test_two_conversations_run_a_command_at_the_same_time_with_no_output_in_the_wrong_one(
        tmp_path: Path, store: CredentialStore) -> None:
    """QAS-015: each command and its outputs stay in the conversation that received the command."""
    async def scenario(rig: Rig) -> None:
        discord, discord_front = await rig.open("discord", OWNER)
        app, app_front = await rig.open("livekit", GUEST)
        for round_number in range(3):
            assert discord.utterance("7", spoken_utterance(f"discord command {round_number}"))
            assert app.utterance(GUEST, spoken_utterance(f"app command {round_number}"))
            assert (discord.state, app.state) == (WORKING, WORKING)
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
        entries = state_entries(tmp_path)
        assert entries[discord.key] == {"agent": None, "sessions": {"claude": discord.agents.session_id}}
        app_entry = entries[app.key]
        assert isinstance(app_entry, dict) and app_entry["agent"] == "opencode"
        app_sessions = app_entry["sessions"]
        assert isinstance(app_sessions, dict)
        assert set(app_sessions) == {"claude", "opencode"}               # one agent session for each agent it used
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
        assert first_front.spoken == [f"en|A {n}." for n in ("one", "two", "three", "four")]
        assert second_front.spoken == [f"en|B {n}." for n in ("one", "two", "three", "four")]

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
        logged: list[LogEvent] = []
        rig.client.on_agent_log(logged.append)
        rig.broker.push_broker("notice", {"agent": "claude", "kind": "lifecycle",
                                          "command_id": None, "text": "The agent claude stopped.", "language": "en"})
        rig.broker.push_broker("log", {"agent": "claude", "component": "api", "level": "ERROR",
                                       "time": "2026-12-06T10:00:00Z", "message": "it failed"})
        await until(lambda: len(discord_front.text.posted) == 1 and len(app_front.text.posted) == 1 and logged != [])
        await asyncio.sleep(0.1)
        for front in (discord_front, app_front):
            assert [(o.kind, o.text, o.notice_kind) for o in front.text.posted] == [
                (OutputKind.NOTICE, "The agent claude stopped.", "lifecycle")]
        assert other_front.text.posted == []                      # its current agent is another agent
        assert [event.message for event in logged] == ["it failed"]      # one time, not one for each conversation
        assert logged[0].level is LogLevel.ERROR
        assert all(c.feedback.latest_status is None for c in (discord, app, other))    # two of them use this agent

    run(tmp_path, store, scenario)


def test_status_lines_of_a_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, _ = await rig.open("discord", OWNER)
        lines = conversation.status_lines()
        assert [line.split(":")[0] for line in lines] == [
            "uptime", "git commit", "voice connection", "state", "language", "free memory", "model files",
            "log levels"]
        assert lines[2:5] == ["voice connection: connected", "state: Listening", "language: en"]
        assert all(component in lines[-1] for component in settings.COMPONENTS)

    run(tmp_path, store, scenario)


def test_an_error_log_line_is_a_status_only_for_a_conversation_that_wants_it_and_has_the_agent_alone(
        tmp_path: Path, store: CredentialStore) -> None:
    """A log line names no agent session: it can come from the work of another user."""
    async def scenario(rig: Rig) -> None:
        line = LogEvent("claude", "api", LogLevel.ERROR, "2026-12-15T08:00:00Z", "secret of a command failed")
        app, app_front = await rig.open("livekit", GUEST)
        await rig.client.link.dispatch(line)
        assert app.feedback.latest_status is None and app.latest_status is None       # alone, but not wanted
        front = FakeFront()
        discord = rig.client.open_conversation(front_end="discord", user=OWNER, front=front, administrator=True,
                                               agent_log_status=True)
        await discord.start()
        await rig.client.link.dispatch(line)
        assert discord.feedback.latest_status is None and app.feedback.latest_status is None   # two use the agent
        await app.agents.select_agent("opencode")
        await rig.client.link.dispatch(line)
        assert discord.feedback.latest_status == {"kind": "error", "text": "secret of a command failed"}
        assert app.feedback.latest_status is None and not any("secret" in text for text in app_front.spoken)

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
        conversation = rig.client.open_conversation(front_end="livekit", user=OWNER, front=FakeFront())
        start = conversation.agents.start

        async def fail() -> None:
            raise RuntimeError("the state file is not readable")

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


def test_an_output_that_waits_goes_to_the_speech_side_of_the_new_connection(tmp_path: Path,
                                                                          store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        conversation, front = await rig.open("livekit", OWNER, connect=False)
        conversation.start_connection(speech_side=SpeechSide.APP)
        front.release_items.clear()                              # the first output waits for its playback report
        first = asyncio.ensure_future(conversation.feedback.say("First.", "en"))
        await until(lambda: len(front.items) == 1)
        waiting = [asyncio.ensure_future(conversation.feedback.say("Second.", "en")),
                   asyncio.ensure_future(conversation.listen_sound())]
        await asyncio.sleep(0.1)
        conversation.end_connection()
        conversation.start_connection(speech_side=SpeechSide.SERVICE)        # another app replaces the first one
        front.release_items.set()
        await asyncio.wait_for(asyncio.gather(first, *waiting), 5)
        assert [item.text for item in front.items] == ["First."]
        assert front.spoken == ["en|Second.", "<listen>"]

        front.spoken.clear()
        front.items.clear()
        front.play_s = 0.5
        playing = asyncio.ensure_future(conversation.feedback.say("Third.", "en"))
        await until(lambda: front.spoken == ["en|Third."])
        waiting = [asyncio.ensure_future(conversation.feedback.say("Fourth.", "en")),
                   asyncio.ensure_future(conversation.listen_sound())]
        await asyncio.sleep(0.1)
        conversation.start_connection(speech_side=SpeechSide.APP)
        await asyncio.wait_for(asyncio.gather(playing, *waiting), 5)
        assert front.spoken == ["en|Third."] and {(i.text, i.sound) for i in front.items} == {("Fourth.", None), ("", 1)}

    run(tmp_path, store, scenario)
