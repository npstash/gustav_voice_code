"""Functional tests of livekit_bot with a fake room server, a fake app and a voice client with fakes."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from fake_livekit import BotRig, make_bot_rig
from gustaw_agent_broker_client import LogEvent, LogLevel
from maya_auth import CredentialStore
from voice_rig import SPEECH_FRAME, spoken_utterance, until, wait_listening

from gustaw_voice_code_livekit_bot import connection as connection_module
from gustaw_voice_code_livekit_bot import messages
from gustaw_voice_code_livekit_bot.connection import JOIN_EVENT_WAIT_S
from gustaw_voice_code_livekit_bot.messages import RpcRefused
from gustaw_voice_code_livekit_bot.sdk import RoomError
from gustaw_voice_code_livekit_bot.users import User
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.agent_client import AgentClient
from gustaw_voice_code_voice_client.client import Conversation
from gustaw_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustaw_voice_code_voice_client.outputs import TEXT_MODE, EntryKey, Output, OutputKind
from gustaw_voice_code_voice_client.segmenter import FRAME_BYTES

OWNER, GUEST = "user-1", "user-2"
SPEECH = SPEECH_FRAME * FRAME_BYTES
SILENCE = b"\x00" * FRAME_BYTES


def script(command_id: str, text: str, mode: str) -> list[tuple[str, JsonObject]]:
    reply = "Pushed to GitHub. Second sentence." if "github" in text else f"reply to {text}"
    return [("status", {"kind": "activity", "text": f"status of {text}", "language": "en"}),
            ("reply", {"command_id": command_id, "message": reply, "language": "en"})]


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[BotRig], Awaitable[None]],
        changes: dict[str, JsonValue] | None = None) -> None:
    async def main() -> None:
        rig = await make_bot_rig(tmp_path=tmp_path, store=store, script=script, changes=changes)
        try:
            await scenario(rig)
        finally:
            await rig.close()

    asyncio.run(main())


def conversation_of(rig: BotRig, user: str) -> Conversation:
    conversation = rig.bot.connection_of(user=user).conversation
    assert conversation is not None
    return conversation


async def code_of(call: Awaitable[JsonObject]) -> int:
    with pytest.raises(RpcRefused) as refused:
        await call
    return refused.value.code


def test_the_connect_of_the_app_gives_the_welcome_and_the_start_items(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        sid = rig.server.app_join(user=OWNER)
        await asyncio.sleep(0.2)
        assert session.sent == [] and session.played == [] and not session.speech_track   # nothing before Hello
        assert await code_of(rig.server.call(OWNER, messages.TYPED, {"request": "r", "text": "x"})) == messages.NO_HELLO
        assert await code_of(rig.server.call(OWNER, messages.HELLO, {"protocol": 2})) == messages.UNSUPPORTED_PROTOCOL
        assert await code_of(rig.server.call(OWNER, messages.HELLO, {"protocol": "1"})) == messages.BAD_REQUEST
        assert await code_of(rig.server.call(OWNER, messages.HELLO, {"protocol": 1}, caller=GUEST)) == \
            messages.BAD_REQUEST
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})      # no speech side: service
        load = welcome.pop("load")
        assert isinstance(load, int) and load > 0
        assert welcome == {"protocol": 1, "conversation": f"livekit/{OWNER}", "user": OWNER, "administrator": True,
                           "speech_side": "service"}
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        items = session.items()
        assert [item["type"] for item in items[:3]] == ["catalog", "state", "history_end"]
        assert [item["seq"] for item in items] == list(range(1, len(items) + 1))
        catalog = items[0]["commands"]
        assert isinstance(catalog, list) and len(catalog) == 11
        assert catalog[0] == {"id": "status", "number": 1, "title": "Status", "global": False}
        state = items[1]
        assert (state["state"], state["muted"], state["agent"]) == ("Listening", False, "claude")
        assert items[2]["count"] == 0 and session.speech_track and session.items(messages.SPEECH_TOPIC) == []
        assert conversation.connected and conversation.history is not None and conversation.recorder.current
        assert "log" not in session.types()                               # the app gets no log line
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected and conversation.recorder.current is None
        await asyncio.sleep(0.05)
        assert not session.speech_track

        guest_session, _, guest_welcome = await rig.connect(user=GUEST, speech_side="app", administrator=False)
        assert (guest_welcome["administrator"], guest_welcome["speech_side"]) == (False, "app")
        await until(lambda: len(guest_session.items(messages.SPEECH_TOPIC)) >= 2)
        speech = guest_session.items(messages.SPEECH_TOPIC)
        assert speech[0]["type"] == "sounds"
        sounds = speech[0]["sounds"]
        assert isinstance(sounds, list) and [s["number"] for s in sounds if isinstance(s, dict)] == [1, 2, 3]
        assert (speech[1]["type"], speech[1]["kind"], speech[1]["sound"], speech[1]["last"]) == (
            "speech", "sound", 1, True)                                 # sound 1 is a speech item, not audio
        assert not guest_session.speech_track and guest_session.played == []
        guest_catalog = guest_session.items()[0]["commands"]
        assert isinstance(guest_catalog, list)
        assert [c["number"] for c in guest_catalog if isinstance(c, dict)] == [1, 6, 10, 11]

    run(tmp_path, store, scenario)


def test_a_hello_before_the_room_tells_the_join_starts_the_connection(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})     # no join event came yet
        assert welcome["conversation"] == f"livekit/{OWNER}"
        conversation = conversation_of(rig, OWNER)
        await asyncio.sleep(0.2)
        assert conversation.connected and session.sent == []        # the items wait until the room knows the app
        sid = rig.server.app_join(user=OWNER)                                       # the event of the same join
        await until(lambda: "<listen>" in session.played)
        assert conversation.connected and rig.bot.connection_of(user=OWNER).present
        assert session.types().count("catalog") == 1                                # no second start
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected and not rig.bot.connection_of(user=OWNER).present

    run(tmp_path, store, scenario)


def test_a_hello_of_a_new_presence_before_its_join_event_gets_the_start_items(tmp_path: Path,
                                                                             store: CredentialStore) -> None:
    """The app joined again, e.g. after a full reconnect: its Hello comes before the room tells the new join."""
    async def scenario(rig: BotRig) -> None:
        session, old_sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        connection = rig.bot.connection_of(user=OWNER)
        await until(lambda: "<listen>" in session.played)
        connection._sid_at -= 60                                  # the known presence is old
        start = len(session.sent)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await asyncio.sleep(0.3)
        assert session.sent[start:] == []                         # the items wait for the join event
        new_sid = rig.server.app_join(user=OWNER)
        rig.server.app_leave(user=OWNER, sid=old_sid)             # the earlier presence leaves: no end
        await until(lambda: any(item["type"] == "history_end" for _, _, item in session.sent[start:]))
        items = [item for _, _, item in session.sent[start:]]
        assert [item["seq"] for item in items] == list(range(1, len(items) + 1)) and conversation.connected
        await wait_listening(conversation)

        # A join event that comes after the start items went: the presence is the one of the Hello; no item goes
        # a second time, because seq has no reuse in one load.
        start = len(session.sent)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})      # the known presence is fresh
        await until(lambda: any(item["type"] == "history_end" for _, _, item in session.sent[start:]))
        await wait_listening(conversation)
        await asyncio.sleep(0.1)
        start = len(session.sent)
        newest = rig.server.app_join(user=OWNER)
        await asyncio.sleep(0.3)
        assert session.sent[start:] == [] and conversation.connected
        rig.server.app_leave(user=OWNER, sid=new_sid)
        assert conversation.connected
        rig.server.app_leave(user=OWNER, sid=newest)
        assert not conversation.connected

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("side", ["app", "service"])
@pytest.mark.parametrize("order", ["hello leave join", "hello join leave", "leave hello join", "leave join hello",
                                   "join hello leave", "join leave hello"])
def test_an_app_that_replaces_another_one_gets_its_start_items_in_each_order_of_the_events(
        tmp_path: Path, store: CredentialStore, order: str, side: str) -> None:
    """The events of the room and the Hello come on different ways: each order is possible."""
    async def scenario(rig: BotRig) -> None:
        session, old_sid, first = await rig.connect(user=OWNER, speech_side="app")
        conversation = conversation_of(rig, OWNER)
        await until(lambda: len(session.items(messages.SPEECH_TOPIC)) == 2)      # sound 1 waits for its report
        waiting = session.items(messages.SPEECH_TOPIC)[1]["output"]
        start, load, sid = len(session.sent), None, None
        for event in order.split():
            if event == "hello":
                load = (await rig.server.call(OWNER, messages.HELLO, {"protocol": 1, "speech_side": side}))["load"]
            elif event == "leave":
                rig.server.app_leave(user=OWNER, sid=old_sid)
            else:
                sid = rig.server.app_join(user=OWNER)
            await asyncio.sleep(0.05)
        assert sid is not None and load is not None and load != first["load"] and conversation.connected
        assert await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "go on"}) == {"request": "r1"}
        await until(lambda: any(i.get("text") == "reply to go on" for _, _, i in session.sent[start:]))
        await asyncio.sleep(0.1)
        items = [item for _, _, item in session.sent[start:] if item["load"] == load]
        content = [item for item in items if "seq" in item]
        assert [item["seq"] for item in content] == list(range(1, len(content) + 1))
        assert [item["type"] for item in content].count("catalog") == 1                      # one set
        assert all(item.get("output") != waiting for item in items)              # the output of the first app ended
        assert conversation.connected
        rig.bot.connection_of(user=OWNER)._hello_at -= JOIN_EVENT_WAIT_S
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected and not rig.bot.connection_of(user=OWNER).present

    run(tmp_path, store, scenario)


def test_a_second_hello_of_an_app_that_leaves_ends_after_a_wait(tmp_path: Path, store: CredentialStore,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """No join event follows: the Hello was not one of a replacing app."""
    monkeypatch.setattr(connection_module, "JOIN_EVENT_WAIT_S", 0.5)

    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        start = len(session.sent)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        rig.server.app_leave(user=OWNER, sid=sid)
        assert conversation.connected
        await until(lambda: not conversation.connected, timeout=2)
        await asyncio.sleep(0.1)
        assert session.sent[start:] == [] and not rig.bot.connection_of(user=OWNER).present     # ROOM_KEEP runs
        rig.server.app_join(user=OWNER)                           # a later join is a new connection
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: any(i["type"] == "history_end" for _, _, i in session.sent[start:]))

    run(tmp_path, store, scenario)


def test_an_entry_whose_history_write_ends_after_the_next_hello_goes_to_the_app(tmp_path: Path,
                                                                               store: CredentialStore) -> None:
    """The entry comes while no app is there, and it is not in the history that the next Hello reads."""
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        connection = rig.bot.connection_of(user=OWNER)
        await until(lambda: "<listen>" in session.played)
        rig.server.app_leave(user=OWNER, sid=sid)
        written: asyncio.Future[EntryKey | None] = asyncio.get_running_loop().create_future()
        channel, = connection.output_channels()
        delivery = await channel.prepare(Output(OutputKind.REPLY, "a late entry", "en", entry=written))
        sending = asyncio.ensure_future(delivery())
        await asyncio.sleep(0.05)
        rig.server.app_join(user=OWNER)
        start = len(session.items())
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: any(item["type"] == "history_end" for item in session.items()[start:]))
        assert not any(item.get("text") == "a late entry" for item in session.items())
        written.set_result(EntryKey(generation=0, id=1_000_000))                 # the write ends now
        await asyncio.wait_for(sending, 5)
        late, = [item for item in session.items() if item.get("text") == "a late entry"]
        assert late["history"] is False and late["id"] == 1_000_000

    run(tmp_path, store, scenario)


def test_a_call_after_the_leave_event_of_its_app_makes_no_presence_that_stays(
        tmp_path: Path, store: CredentialStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The SDK can handle a call after the leave event of its app. No leave event comes for that presence."""
    monkeypatch.setattr(connection_module, "JOIN_EVENT_WAIT_S", 0.5)

    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        connection, conversation = rig.bot.connection_of(user=OWNER), conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        start = len(session.sent)

        rig.server.app_leave(user=OWNER, sid=sid)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})            # a Hello after the leave event
        assert connection.present and conversation.connected
        await until(lambda: not connection.present, timeout=2)
        assert not conversation.connected and session.sent[start:] == []         # no item went to a gone app

        assert await code_of(rig.server.call(OWNER, messages.PLAYBACK, {"output": "o", "index": 0, "event": "ended"})) \
            == messages.NO_HELLO                                                 # another call after the leave
        assert connection.present
        await until(lambda: not connection.present, timeout=2)

        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await asyncio.sleep(0.3)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})            # the wait starts again
        await asyncio.sleep(0.3)
        assert connection.present and conversation.connected
        await until(lambda: not connection.present, timeout=2)
        assert not conversation.connected and session.sent[start:] == []
        await until(lambda: session.left, timeout=3)                             # ROOM_KEEP applies

        new_session = await rig.login(user=OWNER)                                # a call before the join event
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await asyncio.sleep(0.2)
        rig.server.app_join(user=OWNER)
        await until(lambda: "<listen>" in new_session.played)
        await asyncio.sleep(0.6)
        assert connection.present and conversation.connected                     # the join event came in the wait

    run(tmp_path, store, scenario, changes={"livekit.room_keep_s": 1})


def test_a_call_is_refused_while_livekit_bot_is_not_in_the_room(tmp_path: Path, store: CredentialStore) -> None:
    """A Hello on a room connection that livekit_bot leaves must get no Welcome: no item can follow it."""
    async def scenario(rig: BotRig) -> None:
        session, _, welcome = await rig.connect(user=OWNER)
        connection = rig.bot.connection_of(user=OWNER)
        await until(lambda: "<listen>" in session.played)
        held = asyncio.Event()
        rig.server.hold_joins = held                                             # the next join does not end yet
        connection.disconnected()                                                # as after a lost room
        calls: list[tuple[str, JsonObject]] = [(messages.HELLO, {"protocol": 1}),
                                               (messages.TYPED, {"request": "r1", "text": "x"})]
        for method, body in calls:
            assert await code_of(rig.server.call(OWNER, method, body)) == messages.BAD_REQUEST
        assert not connection.present
        held.set()
        await until(lambda: rig.bot.rooms.joined(user=OWNER))                    # livekit_bot is in the room again
        rig.server.app_join(user=OWNER)
        again = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        assert again["load"] == int(str(welcome["load"])) + 1                    # the refused Hello took no number

    run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1})


def test_a_room_that_does_not_take_the_track_speech_is_a_lost_connection(tmp_path: Path,
                                                                        store: CredentialStore) -> None:
    lines: list[str] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(record.getMessage())

    async def scenario(rig: BotRig) -> None:
        logging.getLogger(logs.ROOT).addHandler(Collector(level=logging.WARNING))
        session = await rig.login(user=OWNER)
        session.refuse_track = True
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: session.left)
        await until(lambda: rig.bot.rooms.joined(user=OWNER))                    # the room link joined again
        new_session = rig.server.sessions[f"voice_code.{OWNER}"]
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in new_session.played)

    try:
        run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1})
    finally:
        for handler in list(logging.getLogger(logs.ROOT).handlers):
            if isinstance(handler, Collector):
                logging.getLogger(logs.ROOT).removeHandler(handler)
    assert f"The room of {OWNER} did not take the track speech in time: the connection is lost" in lines
    assert not any("a task failed" in line for line in lines)


def test_each_hello_has_a_new_load_number_and_no_item_of_an_earlier_load_follows_its_welcome(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, welcome = await rig.connect(user=OWNER, speech_side="app")
        _, _, other = await rig.connect(user=GUEST, administrator=False)
        conversation = conversation_of(rig, OWNER)
        first = welcome["load"]
        assert isinstance(first, int) and isinstance(other["load"], int) and other["load"] > first   # one counter
        await until(lambda: len(session.items(messages.SPEECH_TOPIC)) == 2)      # sound 1 waits for its report
        assert {item["load"] for _, _, item in session.sent} == {first}          # content items and speech items
        session_id = conversation.agents.session_id
        assert session_id is not None
        rig.rig.broker.sessions[session_id]["state"] = "working"                 # the next typed command waits
        rig.rig.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "working"})
        await until(lambda: conversation.agent_working)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "while busy"})
        await until(lambda: any(i.get("request") == "r1" for i in session.items()))
        waiting = session.items(messages.SPEECH_TOPIC)[1]["output"]
        before = len(session.sent)
        again = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1, "speech_side": "app"})
        second = again["load"]
        assert isinstance(second, int) and second > other["load"]                # never used again
        rig.rig.broker.sessions[session_id]["state"] = "idle"                    # the command of the first load goes
        rig.rig.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "idle"})
        await until(lambda: any(i.get("text") == "reply to while busy" for _, _, i in session.sent[before:]))
        await asyncio.sleep(0.2)
        after = [item for _, _, item in session.sent[before:]]
        assert {item["load"] for item in after} == {second}                      # no item of the first load
        content = [item for item in after if "seq" in item]
        assert [item["seq"] for item in content] == list(range(1, len(content) + 1))
        assert not any(item.get("request") == "r1" for item in content)          # its delivery belongs to load 1
        # The output that waited for a playback report ended with the first load: it is not sent again.
        speech = [item for item in after if item["type"] == "speech"]
        assert speech and all(item["load"] == second and item["output"] != waiting for item in speech)
        typed = [(i["kind"], i["history"]) for i in content if i["type"] == "entry" and i["text"] == "while busy"]
        assert typed == [("typed", True)]                                        # it is in the history of the load

    run(tmp_path, store, scenario)


def test_a_second_hello_on_the_same_connection_starts_the_first_load_again(tmp_path: Path,
                                                                          store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run the tests"})
        await wait_listening(conversation)
        await until(lambda: any(i.get("text") == "reply to run the tests" for i in session.items()))
        for _ in range(2):                                       # e.g. after each reconnect of the SDK of the app
            start = len(session.sent)
            welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
            assert welcome["conversation"] == conversation.key
            await until(lambda: any(item["type"] == "history_end" for _, _, item in session.sent[start:]))
            await wait_listening(conversation)
            await asyncio.sleep(0.1)
            items = [item for _, _, item in session.sent[start:]]
            assert [item["seq"] for item in items] == list(range(1, len(items) + 1))     # from 1, with no gap
            assert [item["type"] for item in items[:5]] == ["catalog", "state", "entry", "entry", "history_end"]
            assert [(i["kind"], i["history"]) for i in items[2:4]] == [("typed", True), ("reply", True)]
            assert conversation.connected and session.speech_track and rig.bot.connection_of(user=OWNER).present
        assert rig.server.joins == [f"voice_code.{OWNER}"]
        rig.bot.connection_of(user=OWNER)._hello_at -= JOIN_EVENT_WAIT_S         # the last Hello is old
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected

    run(tmp_path, store, scenario)


def test_speech_of_the_app_gives_an_utterance_and_the_reply_is_played_in_the_room(tmp_path: Path,
                                                                                 store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        connection = rig.bot.connection_of(user=OWNER)
        await until(lambda: "<listen>" in session.played)
        events = session.events
        for _ in range(20):                                    # 640 ms of speech
            events.audio(OWNER, SPEECH)
        await asyncio.sleep(0.05)
        assert conversation.state == "Listening" and rig.rig.broker.commands == []
        # No more frames come, as with DTX: the time without frames counts as time without speech.
        await until(lambda: len(rig.rig.broker.commands) == 1, timeout=5)
        await wait_listening(conversation)
        assert session.played.index("<work>") < session.played.index("<sent>")     # sounds 2 and 3
        assert "en|reply to git push the branch" in session.played and session.played[-1] == "<listen>"
        kinds = [(item["kind"], item["text"]) for item in session.items() if item["type"] == "entry"]
        assert kinds == [("spoken", "git push the branch"), ("reply", "reply to git push the branch")]
        states = [item["state"] for item in session.items() if item["type"] == "state"]
        assert "Working" in states and "Speaking" in states and states[-1] == "Listening"
        assert any(item.get("status") == "status of git push the branch" for item in session.items())

        events.muted(OWNER, True)
        await until(lambda: session.items()[-1].get("muted") is True)           # the state shows the mute
        for _ in range(20):
            events.audio(OWNER, SPEECH)                                         # no audio goes to the conversation
        await asyncio.sleep(0.6)
        assert len(rig.rig.broker.commands) == 1 and conversation.connected and connection.present
        events.muted(OWNER, False)
        await until(lambda: session.items()[-1].get("muted") is False)

        agent_session = conversation.agents.session_id                          # the agent works on its own
        assert agent_session is not None
        scope: JsonObject = {"agent": "claude", "session": agent_session}
        rig.rig.broker.push(agent_session, "state", {**scope, "state": "working"})
        rig.rig.broker.push(agent_session, "status", {**scope, "kind": "activity", "text": "editing b.py",
                                                      "language": "en"})
        await until(lambda: conversation.latest_status is not None and conversation.state == "Working")
        for _ in range(4):
            events.audio(OWNER, SPEECH)                 # speech while the agent works: the latest status
        await until(lambda: "en|editing b.py" in session.played)
        rig.rig.broker.push(agent_session, "state", {**scope, "state": "idle"})
        await wait_listening(conversation)

    run(tmp_path, store, scenario, changes={"segmenter.silence_timeout_ms": 300, "segmenter.min_utterance_ms": 100,
                                            "feedback.narration_first_s": 60})


def test_a_typed_command_of_the_app_gets_each_result_of_its_delivery(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)         # the first load ended: the entry is a new one
        assert await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run the tests"}) == {
            "request": "r1"}
        await until(lambda: "delivery" in session.types())
        await wait_listening(conversation)
        items = session.items()
        entry = next(item for item in items if item["type"] == "entry")
        assert (entry["kind"], entry["text"], entry["history"], entry["agent"]) == ("typed", "run the tests", False,
                                                                                    "claude")
        assert isinstance(entry["id"], int)
        delivery = next(item for item in items if item["type"] == "delivery")
        assert (delivery["request"], delivery["result"]) == ("r1", "accepted")
        assert items.index(entry) < items.index(delivery)
        assert rig.rig.broker.commands[-1]["mode"] == "text"
        reply = [item for item in items if item["type"] == "entry" and item["kind"] == "reply"]
        assert [item["text"] for item in reply] == ["reply to run the tests"]

        session_id = conversation.agents.session_id
        assert session_id is not None
        rig.rig.broker.sessions[session_id]["state"] = "working"                 # the agent session is busy
        rig.rig.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "working"})
        await until(lambda: conversation.agent_working)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r2", "text": "while busy"})
        await until(lambda: any(i.get("request") == "r2" for i in session.items()))
        waiting = [i for i in session.items() if i.get("request") == "r2"]
        assert [(i["result"], i["reason"]) for i in waiting] == [("waiting", "busy")]
        rig.rig.broker.sessions[session_id]["state"] = "idle"
        rig.rig.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "idle"})
        await until(lambda: len([i for i in session.items() if i.get("request") == "r2"]) == 2)
        assert [i["result"] for i in session.items() if i.get("request") == "r2"] == ["waiting", "accepted"]
        await wait_listening(conversation)

        rig.rig.broker.fail_next = (400, "bad_request")                          # the Agent Broker refuses
        await rig.server.call(OWNER, messages.TYPED, {"request": "r3", "text": "refused"})
        await until(lambda: any(i.get("request") == "r3" for i in session.items()))
        failed = next(i for i in session.items() if i.get("request") == "r3")
        assert (failed["result"], failed["reason"]) == ("failed", "refused")
        assert await code_of(rig.server.call(OWNER, messages.TYPED, {"request": "", "text": "x"})) == \
            messages.BAD_REQUEST

    run(tmp_path, store, scenario)


def test_the_app_runs_the_commands_of_its_conversation(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        guest_session, _, _ = await rig.connect(user=GUEST, administrator=False)
        assert await rig.server.call(OWNER, messages.RUN, {"request": "c1", "command": "agent"}) == {"request": "c1"}
        await until(lambda: "command_output" in session.types())
        output = next(i for i in session.items() if i["type"] == "command_output")
        assert (output["request"], output["command"], output["lines"]) == ("c1", "agent", [])
        choices = output["choices"]
        assert isinstance(choices, list) and choices[0] == {"number": 0, "label": "Back", "current": None,
                                                            "note": None, "input": "none"}
        await rig.server.call(OWNER, messages.RUN, {"request": "c2", "command": "agent", "choice": 2})
        await until(lambda: any(i.get("request") == "c2" for i in session.items()))
        selected = next(i for i in session.items() if i.get("request") == "c2")
        assert selected["lines"] == ["The current agent is opencode."] and selected["choices"] == []
        await until(lambda: any(i["type"] == "state" and i["agent"] == "opencode" for i in session.items()))
        assert "command_output" not in guest_session.types()                      # only its own conversation
        assert conversation_of(rig, GUEST).agent == "claude"

        run_call = rig.server.call
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c3", "command": "restart_bot"})) == \
            messages.NOT_ALLOWED
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c4", "command": "nothing"})) == \
            messages.UNKNOWN_COMMAND
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c5", "command": "agent", "choice": 9})) == \
            messages.UNKNOWN_COMMAND
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c6"})) == messages.BAD_REQUEST
        assert not rig.rig.client.restart_requested

        ended = asyncio.get_running_loop().create_task(rig.bot.run())
        await asyncio.sleep(0.05)
        await run_call(OWNER, messages.RUN, {"request": "c7", "command": "restart_bot"})
        assert await asyncio.wait_for(ended, 5) == 3                              # after the answer: exit code 3
        assert next(i for i in session.items() if i.get("request") == "c7")["lines"] == ["The bot restarts."]

    run(tmp_path, store, scenario, changes={"login.port": 38999})


def test_speech_items_and_playback_reports_with_the_speech_side_app(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER, speech_side="app")
        conversation = conversation_of(rig, OWNER)

        def speech() -> list[JsonObject]:
            return [i for i in session.items(messages.SPEECH_TOPIC) if i["type"] == "speech"]

        async def report(item: JsonObject, event: str) -> None:
            assert await rig.server.call(OWNER, messages.PLAYBACK, {
                "output": item["output"], "index": item["index"], "event": event}) == {"request": None}

        async def play(item: JsonObject) -> None:
            await report(item, "started")
            await report(item, "ended")

        await until(lambda: len(speech()) == 1)
        await play(speech()[0])                                              # sound 1 at the connect
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "push to github"})
        await until(lambda: len(speech()) == 3)
        first, second = speech()[1], speech()[2]
        assert (first["kind"], first["text"], first["language"], first["index"], first["last"]) == (
            "reply", "Pushed to GitHub.", "en", 0, False)
        assert (second["text"], second["index"], second["last"], second["output"]) == (
            "Second sentence.", 1, True, first["output"])
        assert second["parts"] == [{"text": "Second sentence.", "language": "en"}]
        await asyncio.sleep(0.2)
        assert len(speech()) == 3 and conversation.state == "Speaking"       # the next output waits for the report
        await play(first)
        await asyncio.sleep(0.1)
        assert len(speech()) == 3                                            # the end of the last item counts
        await play(second)
        await until(lambda: len(speech()) == 4)
        assert (speech()[3]["kind"], speech()[3]["sound"]) == ("sound", 1)   # then sound 1, as a speech item
        await play(speech()[3])
        await wait_listening(conversation)
        assert session.played == [] and not session.speech_track and rig.rig.voices.made == []   # no audio is made

        await conversation.feedback.say("Testy w GitHub Actions.", "pl")    # a part in another language
        mixed = speech()[-1]
        assert mixed["parts"] == [{"text": "Testy w ", "language": "pl"}, {"text": "GitHub Actions", "language": "en"},
                                  {"text": ".", "language": "pl"}]

    run(tmp_path, store, scenario, changes={"livekit.playback_report_timeout_s": 1})


def test_a_missing_playback_report_ends_the_output_after_the_timeout_with_a_warning(
        tmp_path: Path, store: CredentialStore) -> None:
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def scenario(rig: BotRig) -> None:
        handler = Collector(level=logging.WARNING)
        logging.getLogger(logs.ROOT).addHandler(handler)
        try:
            session, _, _ = await rig.connect(user=OWNER, speech_side="app")
            conversation = conversation_of(rig, OWNER)
            await until(lambda: len(session.items(messages.SPEECH_TOPIC)) == 2)
            waiting_from = asyncio.get_running_loop().time()                # no report for sound 1
            await until(lambda: any("No playback report" in r.getMessage() for r in records), timeout=5)
            assert asyncio.get_running_loop().time() - waiting_from >= 0.8   # PLAYBACK_REPORT_TIMEOUT of the test
            await conversation.feedback.say("The next output.", "en")       # the channel is free again
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
        assert len(session.items(messages.SPEECH_TOPIC)) == 3
        return
        assert len(session.items(messages.SPEECH_TOPIC)) == 2

    run(tmp_path, store, scenario, changes={"livekit.playback_report_timeout_s": 1})


def test_a_new_connection_of_the_user_replaces_the_earlier_one(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, first_sid, _ = await rig.connect(user=OWNER, speech_side="app")
        conversation = conversation_of(rig, OWNER)
        await until(lambda: len(session.items(messages.SPEECH_TOPIC)) == 2)      # sound 1 waits for its report
        agent_session = conversation.agents.session_id
        assert agent_session is not None
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "a long command"})
        await until(lambda: conversation.agent_working or len(rig.rig.broker.commands) == 1)
        before = len(session.sent)
        rig.bot.connection_of(user=OWNER)._hello_at -= 60                        # device 1 connected some time ago
        second_sid = rig.server.app_join(user=OWNER)                             # device 2, the same identity
        assert not conversation.connected                                        # the earlier connection ended
        rig.server.app_leave(user=OWNER, sid=first_sid)                          # the server removes device 1
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1, "speech_side": "service"})
        assert welcome["conversation"] == conversation.key and conversation.connected
        await wait_listening(conversation)
        after = session.sent[before:]
        items = [item for topic, _, item in after if topic == messages.CONTENT_TOPIC]
        assert [item["seq"] for item in items] == list(range(1, len(items) + 1))  # the count starts again
        assert [item["type"] for item in items[:2]] == ["catalog", "state"]
        entries = [(i["kind"], i["text"], i["history"]) for i in items if i["type"] == "entry"]
        # The typed command is in the history of the connect; the reply of the running command comes one time.
        assert entries.count(("typed", "a long command", True)) == 1
        assert [e for e in entries if e[0] == "reply"] in ([("reply", "reply to a long command", False)],
                                                           [("reply", "reply to a long command", True)])
        assert not [item for topic, _, item in after if topic == messages.SPEECH_TOPIC]   # not sent again
        assert "en|reply to a long command" in session.played or entries[-1][2] is True
        assert conversation.agents.session_id == agent_session and rig.bot.connection_of(user=OWNER).present
        assert conversation_of(rig, OWNER) is conversation
        rig.server.app_leave(user=OWNER, sid=second_sid)
        assert not conversation.connected

    run(tmp_path, store, scenario)


def test_a_reply_while_the_app_is_away_is_in_the_history_of_the_next_connect_one_time(
        tmp_path: Path, store: CredentialStore) -> None:
    """QAS-018."""
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "push to github"})
        await until(lambda: len(rig.rig.broker.commands) == 1)
        rig.server.app_leave(user=OWNER, sid=sid)                  # the app goes away before the reply
        sent_before = len(session.sent)
        await wait_listening(conversation)
        agent_session = conversation.agents.session_id
        assert agent_session is not None
        rig.rig.broker.push(agent_session, "notice", {"agent": "claude", "session": agent_session,
                                                      "kind": "background_result", "command_id": None,
                                                      "text": "The build is done.", "language": "en"})
        await until(lambda: len(asyncio.all_tasks()) > 0 and conversation.state == "Listening")
        await asyncio.sleep(0.3)
        assert len(session.sent) == sent_before                    # nothing is sent and nothing is kept for later
        for _ in range(2):                                         # each connect gives each entry one time
            sid = rig.server.app_join(user=OWNER)
            start = len(session.sent)
            await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
            await until(lambda: "<listen>" in session.played[-1:] and any(
                item["type"] == "history_end" for _, _, item in session.sent[start:]))
            items = [item for _, _, item in session.sent[start:]]
            entries = [i for i in items if i["type"] == "entry"]
            assert [(i["kind"], i["text"], i["history"]) for i in entries] == [
                ("typed", "push to github", True), ("reply", "Pushed to GitHub. Second sentence.", True),
                ("notice", "The build is done.", True)]
            assert entries[2]["notice_kind"] == "background_result"
            assert [i["id"] for i in entries] == sorted({int(str(i["id"])) for i in entries})
            end = next(i for i in items if i["type"] == "history_end")
            assert end["count"] == 3 and items.index(end) == items.index(entries[-1]) + 1
            rig.server.app_leave(user=OWNER, sid=sid)

    run(tmp_path, store, scenario)


def test_the_history_at_the_connect_has_the_last_entries_before_each_new_entry(tmp_path: Path,
                                                                              store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        for number in range(3):
            assert conversation.utterance(OWNER, spoken_utterance(f"command {number}, do it"))
            await wait_listening(conversation)
        rig.server.app_leave(user=OWNER, sid=sid)
        sid = rig.server.app_join(user=OWNER)
        start = len(session.sent)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "new"})    # at once after Hello
        await until(lambda: any(i.get("text") == "reply to new" for _, _, i in session.sent[start:]))
        items = [i for _, _, i in session.sent[start:] if i["type"] in ("entry", "history_end")]
        texts = [(i.get("text"), i.get("history")) for i in items]
        end = texts.index((None, None))
        assert items[end]["count"] == end == 4                             # HISTORY_LOAD entries
        assert all(history is True for _, history in texts[:end])
        assert all(history is False for _, history in texts[end + 1:])
        # The new command can be stored before or after the read of the load: each entry comes one time, in order.
        order = ["command 1", "reply to command 1", "command 2", "reply to command 2", "new", "reply to new"]
        got = [text for text, _ in texts[:end] + texts[end + 1:]]
        assert got == order[-len(got):]
        spoken = next(i for i in items if i.get("text") == "command 2")
        assert (spoken["kind"], spoken["original"]) == ("spoken", "command 2, do it")   # the text before the guard

    run(tmp_path, store, scenario, changes={"history.load": 4, "guard.enabled": True})


def test_livekit_bot_joins_again_after_a_restart_of_the_server_and_the_conversations_stay(
        tmp_path: Path, store: CredentialStore) -> None:
    """QAS-017, with the fake room server."""
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        await rig.connect(user=GUEST, administrator=False)
        conversation = conversation_of(rig, OWNER)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "a long command"})
        await until(lambda: len(rig.rig.broker.commands) == 1)
        agent_session = conversation.agents.session_id
        assert agent_session is not None
        rig.server.stop()                                         # the connection of each room ends
        assert not conversation.connected and not rig.bot.rooms.joined(user=OWNER)
        with pytest.raises(RoomError):                            # a login in the outage: not available
            await rig.bot.rooms.join(user=User(id=OWNER, administrator=True))
        await until(lambda: rig.server.failed_joins >= 6, timeout=5)      # a try every LIVEKIT_REJOIN, no limit
        assert sorted(rig.bot.rooms.users()) == [OWNER, GUEST]
        await wait_listening(conversation)                        # the running command ended in the outage
        rig.server.down = False
        await until(lambda: rig.bot.rooms.joined(user=OWNER) and rig.bot.rooms.joined(user=GUEST), timeout=5)
        assert sorted(rig.server.joins[-2:]) == [f"voice_code.{OWNER}", f"voice_code.{GUEST}"]
        new_session = rig.server.sessions[f"voice_code.{OWNER}"]
        assert new_session is not session
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in new_session.played)
        assert conversation_of(rig, OWNER) is conversation and conversation.agents.session_id == agent_session
        entries = [(i["kind"], i["text"]) for i in new_session.items() if i["type"] == "entry"]
        assert entries == [("typed", "a long command"), ("reply", "reply to a long command")]   # from the history
        new_session.events.audio(OWNER, SPEECH)                   # the audio of the new track goes to the segmenter
        assert conversation.segmenter(OWNER).active or conversation.state == "Listening"

    run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1})


def test_livekit_bot_leaves_a_room_after_room_keep_without_a_connection(tmp_path: Path,
                                                                       store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=GUEST, administrator=False)       # a login with no join of the app
        kept, sid, _ = await rig.connect(user=OWNER)
        await asyncio.sleep(1.6)
        assert session.left and rig.bot.rooms.users() == [OWNER]         # ROOM_KEEP after the login
        assert not kept.left                                             # a room with a connection stays
        rig.server.app_leave(user=OWNER, sid=sid)
        await asyncio.sleep(0.3)
        assert not kept.left
        rig.server.app_join(user=OWNER)                                  # the connection comes back in ROOM_KEEP
        await asyncio.sleep(1.6)
        assert not kept.left and rig.bot.rooms.joined(user=OWNER)

    run(tmp_path, store, scenario, changes={"livekit.room_keep_s": 1})


def test_a_send_in_progress_does_not_take_a_number_of_the_next_load(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        await asyncio.sleep(0.1)
        session.hold_sends = asyncio.Event()
        conversation.front.on_agent()                             # a state item: its send waits
        await asyncio.sleep(0.05)
        start = len(session.sent)
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        session.hold_sends.set()
        await until(lambda: any(i["type"] == "history_end" for _, _, i in session.sent[start:]))
        items = [i for _, _, i in session.sent[start:] if i["load"] == welcome["load"]]
        assert [i["seq"] for i in items] == list(range(1, len(items) + 1)) and items[0]["type"] == "catalog"

    run(tmp_path, store, scenario)


def test_a_removed_administrator_flag_applies_at_once(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, sid, welcome = await rig.connect(user=OWNER)
        call = rig.server.call
        assert welcome["administrator"] is True
        await call(OWNER, messages.RUN, {"request": "c1", "command": "configuration"})
        rig.users.users[OWNER] = ("password-1", False)            # the owner of the service removes the flag
        assert await code_of(call(OWNER, messages.RUN, {"request": "c2", "command": "configuration", "choice": 1,
                                                        "value": "x"})) == messages.NOT_ALLOWED
        # A Hello that comes before the join event of a new presence.
        rig.users.users[OWNER] = ("password-1", True)
        rig.server.app_leave(user=OWNER, sid=sid)
        rig.users.users[OWNER] = ("password-1", False)
        welcome = await call(OWNER, messages.HELLO, {"protocol": 1})
        assert welcome["administrator"] is False
        assert await code_of(call(OWNER, messages.RUN, {"request": "c3", "command": "configuration"})) == \
            messages.NOT_ALLOWED
        rig.server.app_join(user=OWNER)
        rig.users.users[OWNER] = ("password-1", True)
        # The flag goes between the answer to the call and the run.
        await call(OWNER, messages.RUN, {"request": "c4", "command": "restart_bot"})
        rig.users.users[OWNER] = ("password-1", False)
        await asyncio.sleep(0.2)
        assert not rig.rig.client.restart_requested
        assert not any(i.get("request") == "c4" for i in session.items())
        rig.users.broken = True                                   # the store is not readable: no global command
        assert await code_of(call(OWNER, messages.RUN, {"request": "c5", "command": "restart_bot"})) == \
            messages.NOT_ALLOWED
        assert await call(OWNER, messages.TYPED, {"request": "r1", "text": "still here"}) == {"request": "r1"}

    run(tmp_path, store, scenario)


def test_the_connection_of_a_deleted_user_ends(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        rig.bot.connection_of(user=OWNER)._user_check_s = 0.1
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        rig.users.users.pop(OWNER)
        for method in (messages.TYPED, messages.HELLO):
            assert await code_of(rig.server.call(OWNER, method, {"request": "r1", "text": "x", "protocol": 1})) == \
                messages.NOT_ALLOWED
        assert not session.left                                   # one miss is not enough
        await until(lambda: session.left)                         # livekit_bot leaves the room: the app sees it
        assert not conversation.connected and rig.bot.rooms.users() == [] and rig.rig.broker.commands == []

        rig.bot.connection_of(user=GUEST)._user_check_s = 0.1
        guest_session = await rig.login(user=GUEST, administrator=False)
        rig.server.app_join(user=GUEST)                           # an app that sends no Hello
        await asyncio.sleep(0.3)
        assert not guest_session.left
        rig.users.users.pop(GUEST)
        await until(lambda: guest_session.left)
        assert rig.bot.rooms.users() == []

    run(tmp_path, store, scenario)


def test_a_user_that_is_missing_for_a_short_time_keeps_its_connection(tmp_path: Path, store: CredentialStore) -> None:
    """The file of the user store is half-written while someone edits it, or the provider fails."""
    async def scenario(rig: BotRig) -> None:
        connection = rig.bot.connection_of(user=OWNER)
        connection._user_check_s = 0.3
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        for _ in range(2):                                        # one miss, two times, but not in a row
            user = rig.users.users.pop(OWNER)
            call = rig.server.call(OWNER, messages.RUN, {"request": "c1", "command": "restart_bot"})
            assert await code_of(call) == messages.NOT_ALLOWED    # the refusal comes at once
            await until(lambda: not conversation.administrator)
            conversation.administrator = True
            await until(lambda: not conversation.administrator)   # the check in the interval: the first miss
            rig.users.users[OWNER] = user
            await until(lambda: conversation.administrator)
        rig.users.broken_with = KeyError("a part of the file")
        await asyncio.sleep(0.7)
        assert not conversation.administrator
        rig.users.broken_with = None
        await until(lambda: conversation.administrator)           # the check did not end
        assert not session.left and conversation.connected
        assert await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "x"}) == {"request": "r1"}
        rig.users.users.pop(OWNER)
        await until(lambda: session.left)

    run(tmp_path, store, scenario)


def test_new_entries_come_after_a_damaged_history_file_was_replaced(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        _, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        for number in range(3):
            assert await conversation.typed(OWNER, f"old {number}", TEXT_MODE)
            await wait_listening(conversation)
        rig.server.app_leave(user=OWNER, sid=sid)
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})        # this load ends with a high ID
        session = rig.server.sessions[f"voice_code.{OWNER}"]
        await until(lambda: session.types()[-1:] == ["history_end"] or "history_end" in session.types()[-3:])
        history = rig.rig.client.history
        await asyncio.get_running_loop().run_in_executor(history._writer, history._close)
        history.path.write_bytes(b"this is no database " * 500)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "new text"})
        await until(lambda: any(i.get("text") == "reply to new text" for i in session.items()))
        new = [(i["id"], i["text"]) for i in session.items()
               if i["type"] == "entry" and "new text" in str(i["text"])]
        assert new == [(1, "new text"), (2, "reply to new text")]            # the IDs of the new file

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("stuck", ["send", "audio", "playout"])
def test_a_call_of_the_room_that_does_not_end_gives_a_lost_connection(tmp_path: Path, store: CredentialStore,
                                                                     stuck: str) -> None:
    """A send runs under a lock: without a limit, the conversation sends nothing any more, also to a new app."""
    async def scenario(rig: BotRig) -> None:
        connection = rig.bot.connection_of(user=OWNER)
        connection._send_timeout_s = connection._play_margin_s = 0.3
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        await wait_listening(conversation)
        never = asyncio.Event()
        if stuck == "send":
            session.hold_sends = never
        elif stuck == "audio":
            session.hold_audio = never
        else:
            session.hold_playout = never
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run the tests"})
        await until(lambda: session.left)
        await until(lambda: rig.bot.rooms.joined(user=OWNER))     # the room link joined again
        new_session = rig.server.sessions[f"voice_code.{OWNER}"]
        assert new_session is not session
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: any(i.get("text") == "reply to run the tests" for i in new_session.items()))
        await until(lambda: "<listen>" in new_session.played)

    run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1})


def test_a_typed_command_starts_a_conversation_again_whose_start_failed(tmp_path: Path, store: CredentialStore,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(rig: BotRig) -> None:
        start = AgentClient.start

        async def fail(self: AgentClient) -> None:
            raise RuntimeError("the state file is not readable")

        monkeypatch.setattr(AgentClient, "start", fail)
        session, _, _ = await rig.connect(user=OWNER)
        await until(lambda: "history_end" in session.types())
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "first"})
        await until(lambda: any(i.get("request") == "r1" for i in session.items()))
        failed = next(i for i in session.items() if i.get("request") == "r1")
        assert (failed["result"], failed["reason"]) == ("failed", "unreachable")
        await wait_listening(conversation_of(rig, OWNER))
        monkeypatch.setattr(AgentClient, "start", start)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r2", "text": "second"})
        await until(lambda: any(i.get("text") == "reply to second" for i in session.items()))

    run(tmp_path, store, scenario)


def test_an_output_before_the_end_of_the_first_load_waits_for_it(tmp_path: Path, store: CredentialStore) -> None:
    """With the speech side app, an item that is sent too early is lost, and its report never comes."""
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1, "speech_side": "app"})     # no join event yet
        conversation = conversation_of(rig, OWNER)
        say = asyncio.get_running_loop().create_task(conversation.feedback.say("An early output.", "en"))
        await asyncio.sleep(0.2)
        assert session.sent == []
        rig.server.app_join(user=OWNER)
        await until(lambda: len(session.items(messages.SPEECH_TOPIC)) == 2)
        speech = session.items(messages.SPEECH_TOPIC)
        assert [(i["type"], i.get("text")) for i in speech] == [("sounds", None), ("speech", "An early output.")]
        await rig.server.call(OWNER, messages.PLAYBACK, {"output": speech[1]["output"], "index": 0, "event": "ended"})
        await asyncio.wait_for(say, 5)

        # The first load does not end: the output ends after LOAD_WAIT, not after the report timeout.
        connection = rig.bot.connection_of(user=OWNER)
        connection._load_wait_s = 0.3
        connection._sid_at -= 60
        connection._hello_at -= 60
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1, "speech_side": "app"})
        await asyncio.wait_for(conversation.feedback.say("Not sent.", "en"), 2)
        assert not any(i.get("text") == "Not sent." for i in session.items(messages.SPEECH_TOPIC))

    run(tmp_path, store, scenario)


def test_a_join_that_gets_its_answer_after_the_room_left_the_list_is_left(tmp_path: Path,
                                                                        store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        await rig.login(user=OWNER)
        rig.server.stop()
        rig.server.down = False
        rig.server.hold_joins = asyncio.Event()
        joins = len(rig.server.joins)
        await until(lambda: len(rig.server.joins) > joins)        # the try of the own loop waits for the answer
        await until(lambda: rig.bot.rooms.users() == [], timeout=5)                # ROOM_KEEP ends
        rig.server.hold_joins.set()
        await asyncio.sleep(0.2)
        assert rig.server.sessions == {} and not rig.bot.rooms.joined(user=OWNER)  # livekit_bot left again
        assert rig.bot.connection_of(user=OWNER).session is None

    run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1, "livekit.room_keep_s": 1})


def test_a_login_after_room_keep_waits_for_the_late_join_of_the_same_room(tmp_path: Path,
                                                                        store: CredentialStore) -> None:
    """Two joins with one identity end each other: the late join must not end the room of the new login."""
    async def scenario(rig: BotRig) -> None:
        await rig.login(user=OWNER)
        rig.server.stop()
        rig.server.down = False
        hold = rig.server.hold_joins = asyncio.Event()
        joins = len(rig.server.joins)
        await until(lambda: len(rig.server.joins) > joins)        # the own loop waits for the answer
        await until(lambda: rig.bot.rooms.users() == [], timeout=5)                # ROOM_KEEP ends
        again = asyncio.get_running_loop().create_task(rig.login(user=OWNER))
        await asyncio.sleep(0.2)
        assert len(rig.server.joins) == joins + 1                 # no second join at the same time
        hold.set()
        session = await again
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in session.played)
        assert not session.left and rig.bot.connection_of(user=OWNER).session is session

    run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1, "livekit.room_keep_s": 1})


def test_a_hello_that_the_app_repeats_before_the_join_event_gives_the_start_items_one_time(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        loads = [(await rig.server.call(OWNER, messages.HELLO, {"protocol": 1}))["load"] for _ in range(3)]
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run the tests"})
        assert session.sent == []
        rig.server.app_join(user=OWNER)
        await until(lambda: any(i.get("text") == "reply to run the tests" for i in session.items()))
        assert {i["load"] for i in session.items()} == {loads[-1]}
        assert session.types().count("catalog") == session.types().count("history_end") == 1
        assert [i["seq"] for i in session.items()] == list(range(1, len(session.items()) + 1))
        assert conversation_of(rig, OWNER).connected and len(rig.rig.broker.commands) == 1

    run(tmp_path, store, scenario)


def test_a_failed_start_of_a_conversation_is_in_the_log_and_the_next_hello_starts_it_again(
        tmp_path: Path, store: CredentialStore, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(record.getMessage())

    async def scenario(rig: BotRig) -> None:
        handler = Collector()
        logging.getLogger(logs.ROOT).addHandler(handler)
        start = Conversation.start

        async def fail(self: Conversation) -> None:
            raise RuntimeError("the state file is not readable")

        try:
            monkeypatch.setattr(Conversation, "start", fail)
            session, _, _ = await rig.connect(user=OWNER)
            await until(lambda: "history_end" in session.types())
            assert any("did not start" in line for line in lines)
            monkeypatch.setattr(Conversation, "start", start)
            await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
            await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run the tests"})
            await until(lambda: any(i.get("text") == "reply to run the tests" for i in session.items()))
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)

    run(tmp_path, store, scenario)


# --- hold of the speech ------------------------------------------------------------------------------------------

def test_a_hold_of_the_app_drops_the_speech(tmp_path: Path, store: CredentialStore) -> None:
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def scenario(rig: BotRig) -> None:
        logging.getLogger(logs.ROOT).addHandler(Collector(level=logging.INFO))
        session = await rig.login(user=OWNER)
        rig.server.app_join(user=OWNER)
        assert await code_of(rig.server.call(OWNER, messages.HOLD, {"active": True})) == messages.NO_HELLO
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        bad_holds: list[JsonObject] = [{}, {"active": "yes"}, {"active": 1}]
        for bad in bad_holds:
            assert await code_of(rig.server.call(OWNER, messages.HOLD, bad)) == messages.BAD_REQUEST
        def states(start: int) -> list[tuple[JsonValue, JsonValue]]:
            return [(i["state"], i["hold"]) for i in session.items()[start:] if i["type"] == "state"]

        assert not conversation.held and states(0)[-1] == ("Listening", False)
        session.played.clear()

        start = len(session.items())
        assert await rig.server.call(OWNER, messages.HOLD, {"active": True}) == {"request": None}
        assert await rig.server.call(OWNER, messages.HOLD, {"active": True}) == {"request": None}     # harmless
        await until(lambda: states(start) == [("Listening", True)])
        assert await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "push to github"}) == {
            "request": "r1"}
        await until(lambda: any(i.get("text") == "Pushed to GitHub. Second sentence." for i in session.items()))
        await wait_listening(conversation)                       # the entry is in the chat at once
        await asyncio.sleep(0.2)
        assert session.played == [] and rig.rig.voices.made == []
        assert {state for state, _ in states(start)} == {"Listening", "Working"}     # never Speaking
        assert all(hold is True for _, hold in states(start))

        start = len(session.items())
        assert await rig.server.call(OWNER, messages.HOLD, {"active": False}) == {"request": None}
        await until(lambda: states(start) == [("Listening", False)])
        await asyncio.sleep(0.2)
        assert session.played == [] and rig.rig.voices.made == []            # nothing is spoken later
        assert [i["text"] for i in session.items() if i["type"] == "entry" and i["kind"] == "reply"] == [
            "Pushed to GitHub. Second sentence."]                # one time
        assert not any("Hold" in record.getMessage() for record in records)      # a hold is a DEBUG line

    run(tmp_path, store, scenario)


def test_a_hold_cuts_the_audio_that_plays_and_no_limit_ends_the_connection(tmp_path: Path, store: CredentialStore,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connection_module, "PLAY_MARGIN_S", 0.3)

    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        connection = rig.bot.connection_of(user=OWNER)
        connection._play_margin_s = 0.3
        await until(lambda: "<listen>" in session.played)
        session.played.clear()
        session.hold_playout = asyncio.Event()                   # the audio of the reply plays for a long time
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run it"})
        await until(lambda: session.played == ["en|reply to run it"])
        cleared = session.cleared
        await until(lambda: not conversation.agent_working)      # the state is Speaking only for the audio
        await asyncio.sleep(0.1)
        start = len(session.items())
        await rig.server.call(OWNER, messages.HOLD, {"active": True})
        await wait_listening(conversation)
        assert session.cleared == cleared + 1                    # the audio that waits is not played
        assert [(i["state"], i["hold"]) for i in session.items()[start:] if i["type"] == "state"] == [
            ("Listening", True)]                                 # never Speaking in a hold
        session.hold_playout = None
        await asyncio.sleep(0.6)                                 # longer than the limit of the playback
        assert conversation.connected and connection.session is session and not session.left
        assert session.played == ["en|reply to run it"]
        await rig.server.call(OWNER, messages.HOLD, {"active": False})
        await asyncio.sleep(0.2)
        assert session.played == ["en|reply to run it"]          # the cut output is not played again

    run(tmp_path, store, scenario)


def test_a_failed_report_of_an_item_that_a_hold_stopped_does_not_end_the_output(tmp_path: Path,
                                                                               store: CredentialStore) -> None:
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER, speech_side="app")
        conversation = conversation_of(rig, OWNER)

        def speech() -> list[JsonObject]:
            return [i for i in session.items(messages.SPEECH_TOPIC) if i["type"] == "speech"]

        async def report(item: JsonObject, event: str) -> None:
            assert await rig.server.call(OWNER, messages.PLAYBACK, {
                "output": item["output"], "index": item["index"], "event": event}) == {"request": None}

        await until(lambda: len(speech()) == 1)
        await report(speech()[0], "ended")                       # sound 1 at the connect
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "push to github"})
        await until(lambda: len(speech()) == 3)
        first, second = speech()[1], speech()[2]
        await report(first, "started")
        handler = Collector(level=logging.WARNING)
        logging.getLogger(logs.ROOT).addHandler(handler)
        try:
            await rig.server.call(OWNER, messages.HOLD, {"active": True})
            await report(first, "failed")                        # the app stopped its speech
            await report(second, "failed")
            await wait_listening(conversation)
            await asyncio.sleep(1.5)                             # longer than PLAYBACK_REPORT_TIMEOUT of the test
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
        assert len(speech()) == 3 and conversation.connected and conversation.held
        assert not any("playback report" in r.getMessage() or "did not play" in r.getMessage() for r in records)
        await rig.server.call(OWNER, messages.HOLD, {"active": False})
        await asyncio.sleep(0.3)
        assert len(speech()) == 3 and conversation.state == "Listening"      # the cut output does not come again

        # The report of the end and the hold come in one step.
        await rig.server.call(OWNER, messages.TYPED, {"request": "r2", "text": "run it"})
        await until(lambda: len(speech()) == 4)
        await asyncio.gather(report(speech()[3], "ended"), rig.server.call(OWNER, messages.HOLD, {"active": True}))
        await wait_listening(conversation)
        await rig.server.call(OWNER, messages.HOLD, {"active": False})
        await asyncio.sleep(0.3)
        assert len(speech()) == 4 and conversation.state == "Listening"

    run(tmp_path, store, scenario, changes={"livekit.playback_report_timeout_s": 1})


def test_a_new_hello_ends_the_hold_and_speaks_nothing_of_it(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        session.played.clear()
        await rig.server.call(OWNER, messages.HOLD, {"active": True})
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run it"})
        await until(lambda: any(i.get("text") == "reply to run it" for i in session.items()))
        await wait_listening(conversation)

        # The app sends Hello again in the call, then the hold at once: nothing is played.
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        assert not conversation.held
        await rig.server.call(OWNER, messages.HOLD, {"active": True})
        await until(lambda: session.types().count("history_end") == 2)
        await asyncio.sleep(0.3)
        assert session.played == [] and conversation.held
        assert [i["hold"] for i in session.items() if i["type"] == "state"][-1] is True      # the state of this load

        # The connection ends in the call. The call is over at the next connect: only new outputs are spoken.
        rig.bot.connection_of(user=OWNER)._hello_at -= JOIN_EVENT_WAIT_S     # the Hello is not a new one
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.held and not conversation.connected
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in session.played)
        await wait_listening(conversation)
        await asyncio.sleep(0.3)
        assert session.played == ["<listen>"]                                # sound 1 comes one time

    run(tmp_path, store, scenario)


# --- replay of an entry --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("side", ["service", "app"])
def test_the_app_starts_and_stops_a_replay_of_a_reply_and_sees_it_in_the_state(tmp_path: Path, store: CredentialStore,
                                                                             side: str) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        rig.server.app_join(user=OWNER)
        start: JsonObject = {"entry": 1, "active": True}
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, start)) == messages.NO_HELLO
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1, "speech_side": side})
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "history_end" in session.types())
        await rig.server.call(OWNER, messages.HOLD, {"active": True})
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "push to github"})
        await until(lambda: any(i.get("kind") == "reply" for i in session.items()))
        await wait_listening(conversation)
        entry = next(i["id"] for i in session.items() if i.get("kind") == "reply")
        assert isinstance(entry, int)
        start = {"entry": entry, "active": True}
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, start)) == messages.SPEECH_OFF
        await rig.server.call(OWNER, messages.HOLD, {"active": False})
        unknown: JsonObject = {"entry": 9999, "active": True}
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, unknown)) == messages.UNKNOWN_ENTRY
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, {"entry": "1", "active": True})) == \
            messages.BAD_REQUEST

        def replays() -> list[JsonValue]:
            return [i["replay"] for i in session.items() if i["type"] == "state"]

        def speech() -> list[JsonObject]:
            return [i for i in session.items(messages.SPEECH_TOPIC) if i["type"] == "speech" and i["text"]]

        entries = session.types().count("entry")
        session.played.clear()
        session.hold_playout = asyncio.Event()                   # the audio plays until the test stops it
        assert await rig.server.call(OWNER, messages.REPLAY, start) == {"request": None}
        await until(lambda: replays()[-1] == entry)
        if side == "service":
            await until(lambda: "en|Second sentence." in session.played)
        else:
            await until(lambda: [i["text"] for i in speech()] == ["Pushed to GitHub.", "Second sentence."])
        cleared = session.cleared
        assert await rig.server.call(OWNER, messages.REPLAY, {"entry": entry, "active": False}) == {"request": None}
        session.hold_playout = None
        await until(lambda: replays()[-1] is None)
        await wait_listening(conversation)
        if side == "service":
            assert session.cleared == cleared + 1                # the audio that waits is not played
        assert session.types().count("entry") == entries         # a replay is no new entry

    run(tmp_path, store, scenario, changes={"livekit.playback_report_timeout_s": 1})


def test_an_error_log_line_of_an_agent_is_a_status_only_for_a_present_administrator(tmp_path: Path,
                                                                                   store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        guest_session, _, _ = await rig.connect(user=GUEST, administrator=False)
        owner, guest = conversation_of(rig, OWNER), conversation_of(rig, GUEST)
        await until(lambda: "<listen>" in session.played and "<listen>" in guest_session.played)
        line = LogEvent("claude", "api", LogLevel.ERROR, "2026-12-16T08:00:00Z", "the tool of a command failed")
        await rig.rig.client.link.dispatch(line)
        assert owner.feedback.latest_status == {"kind": "error", "text": "the tool of a command failed"}
        assert guest.feedback.latest_status is None
        await asyncio.sleep(0.1)
        assert "log" not in session.types() and "log" not in guest_session.types()      # no log item
        assert not any("the tool of a command failed" in str(item) for item in guest_session.items())

        owner.feedback.drop_cues()
        rig.users.users[OWNER] = ("password-1", False)           # the flag is read when the line comes
        await rig.rig.client.link.dispatch(line)
        assert owner.feedback.latest_status is None and not owner.administrator
        rig.users.users[GUEST] = ("password-2", True)
        await rig.rig.client.link.dispatch(line)
        assert guest.feedback.latest_status == {"kind": "error", "text": "the tool of a command failed"}

    run(tmp_path, store, scenario)
