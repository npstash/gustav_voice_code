"""Functional tests of livekit_bot with a fake room server, a fake app and a voice client with fakes."""
import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import pytest
from fake_livekit import USER_PASSWORD, BotRig, make_bot_rig
from gustav_agent_broker_client import LogEvent, LogLevel
from maya_creds import CredentialStore
from voice_rig import SPEECH_FRAME, spoken_utterance, until, wait_listening

from gustav_voice_code_livekit_bot import connection as connection_module
from gustav_voice_code_livekit_bot import messages
from gustav_voice_code_livekit_bot.connection import JOIN_EVENT_WAIT_S
from gustav_voice_code_livekit_bot.messages import RpcRefused
from gustav_voice_code_livekit_bot.sdk import RoomError
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.agent_client import AgentClient
from gustav_voice_code_voice_client.client import Conversation
from gustav_voice_code_voice_client.history import HistoryEntry
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.languages import VoicePair
from gustav_voice_code_voice_client.outputs import Output, OutputKind
from gustav_voice_code_voice_client.segmenter import FRAME_BYTES
from gustav_voice_code_voice_client.speech import Speech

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
    conversation = rig.connection(user).conversation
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
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        load = welcome.pop("load")
        assert isinstance(load, int) and load > 0
        assert welcome == {"protocol": 1, "conversation": f"livekit/{rig.user_id(OWNER)}", "username": OWNER}
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        items = session.items()
        assert [item["type"] for item in items[:3]] == ["catalog", "state", "history_end"]
        assert [item["seq"] for item in items] == list(range(1, len(items) + 1))
        catalog = items[0]["commands"]
        assert isinstance(catalog, list) and len(catalog) == 6
        assert catalog[0] == {"id": "status", "number": 1, "title": "Status"}
        state = items[1]
        assert (state["state"], state["muted"], state["agent"]) == ("Listening", False, "claude")
        assert items[2]["count"] == 0 and session.speech_track
        assert {topic for topic, _, _ in session.sent} == {messages.CONTENT_TOPIC}
        assert conversation.connected and conversation.history is not None and conversation.recorder.current
        assert "log" not in session.types()                               # the app gets no log line
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected and conversation.recorder.current is None
        await asyncio.sleep(0.05)
        assert not session.speech_track

        # A user who is no administrator gets the same commands.
        guest_session = await rig.login(user=GUEST)
        rig.server.app_join(user=GUEST)
        guest_welcome = await rig.server.call(GUEST, messages.HELLO, {"protocol": 1})
        assert guest_welcome["username"] == GUEST
        await until(lambda: "<listen>" in guest_session.played)
        assert guest_session.speech_track
        assert guest_session.items()[0]["commands"] == catalog

    run(tmp_path, store, scenario)


def test_a_hello_before_the_room_tells_the_join_starts_the_connection(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})     # no join event came yet
        assert welcome["conversation"] == f"livekit/{rig.user_id(OWNER)}"
        conversation = conversation_of(rig, OWNER)
        await asyncio.sleep(0.2)
        assert conversation.connected and session.sent == []        # the items wait until the room knows the app
        sid = rig.server.app_join(user=OWNER)                                       # the event of the same join
        await until(lambda: "<listen>" in session.played)
        assert conversation.connected and rig.connection(OWNER).present
        assert session.types().count("catalog") == 1                                # no second start
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected and not rig.connection(OWNER).present

    run(tmp_path, store, scenario)


def test_a_hello_of_a_new_presence_before_its_join_event_gets_the_start_items(tmp_path: Path,
                                                                             store: CredentialStore) -> None:
    """The app joined again, e.g. after a full reconnect: its Hello comes before the room tells the new join."""
    async def scenario(rig: BotRig) -> None:
        session, old_sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        connection = rig.connection(OWNER)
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


@pytest.mark.parametrize("order", ["hello leave join", "hello join leave", "leave hello join", "leave join hello",
                                   "join hello leave", "join leave hello"])
def test_an_app_that_replaces_another_one_gets_its_start_items_in_each_order_of_the_events(
        tmp_path: Path, store: CredentialStore, order: str) -> None:
    """The events of the room and the Hello come on different ways: each order is possible."""
    async def scenario(rig: BotRig) -> None:
        session, old_sid, first = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        start, load, sid = len(session.sent), None, None
        for event in order.split():
            if event == "hello":
                load = (await rig.server.call(OWNER, messages.HELLO, {"protocol": 1}))["load"]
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
        assert [item["seq"] for item in items] == list(range(1, len(items) + 1))
        assert [item["type"] for item in items].count("catalog") == 1                        # one set
        assert conversation.connected
        rig.connection(OWNER)._hello_at -= JOIN_EVENT_WAIT_S
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected and not rig.connection(OWNER).present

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
        assert session.sent[start:] == [] and not rig.connection(OWNER).present     # ROOM_KEEP runs
        rig.server.app_join(user=OWNER)                           # a later join is a new connection
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: any(i["type"] == "history_end" for _, _, i in session.sent[start:]))

    run(tmp_path, store, scenario)


def test_an_entry_whose_history_write_ends_after_the_next_hello_goes_to_the_app(tmp_path: Path,
                                                                               store: CredentialStore) -> None:
    """The entry comes while no app is there, and it is not in the history that the next Hello reads."""
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        connection = rig.connection(OWNER)
        await until(lambda: "<listen>" in session.played)
        rig.server.app_leave(user=OWNER, sid=sid)
        written: asyncio.Future[int | None] = asyncio.get_running_loop().create_future()
        channel, = connection.output_channels()
        delivery = await channel.prepare(Output(OutputKind.REPLY, "a late entry", "en", entry=written))
        sending = asyncio.ensure_future(delivery())
        await asyncio.sleep(0.05)
        rig.server.app_join(user=OWNER)
        start = len(session.items())
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: any(item["type"] == "history_end" for item in session.items()[start:]))
        assert not any(item.get("text") == "a late entry" for item in session.items())
        written.set_result(1_000_000)                 # the write ends now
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
        connection, conversation = rig.connection(OWNER), conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        start = len(session.sent)

        rig.server.app_leave(user=OWNER, sid=sid)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})            # a Hello after the leave event
        assert connection.present and conversation.connected
        await until(lambda: not connection.present, timeout=2)
        assert not conversation.connected and session.sent[start:] == []         # no item went to a gone app

        assert await code_of(rig.server.call(OWNER, messages.TYPED, {"request": "r9", "text": "x"})) \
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
        connection = rig.connection(OWNER)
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
        await until(lambda: rig.joined(OWNER))                    # livekit_bot is in the room again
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
        await until(lambda: rig.joined(OWNER))                    # the room link joined again
        new_session = rig.room(OWNER)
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
        session, _, welcome = await rig.connect(user=OWNER)
        _, _, other = await rig.connect(user=GUEST)
        conversation = conversation_of(rig, OWNER)
        first = welcome["load"]
        assert isinstance(first, int) and isinstance(other["load"], int) and other["load"] > first   # one counter
        await until(lambda: "<listen>" in session.played)
        assert {item["load"] for _, _, item in session.sent} == {first}
        session_id = conversation.agents.session_id
        assert session_id is not None
        rig.rig.broker.sessions[session_id]["state"] = "working"                 # the next typed command waits
        rig.rig.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "working"})
        await until(lambda: conversation.agent_working)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "while busy"})
        await until(lambda: any(i.get("request") == "r1" for i in session.items()))
        before = len(session.sent)
        again = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        second = again["load"]
        assert isinstance(second, int) and second > other["load"]                # never used again
        rig.rig.broker.sessions[session_id]["state"] = "idle"                    # the command of the first load goes
        rig.rig.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "idle"})
        await until(lambda: any(i.get("text") == "reply to while busy" for _, _, i in session.sent[before:]))
        await asyncio.sleep(0.2)
        after = [item for _, _, item in session.sent[before:]]
        assert {item["load"] for item in after} == {second}                      # no item of the first load
        assert [item["seq"] for item in after] == list(range(1, len(after) + 1))
        assert not any(item.get("request") == "r1" for item in after)            # its delivery belongs to load 1
        typed = [(i["kind"], i["history"]) for i in after if i["type"] == "entry" and i["text"] == "while busy"]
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
            assert conversation.connected and session.speech_track and rig.connection(OWNER).present
        assert rig.server.joins == [f"voice_code.{rig.user_id(OWNER)}"]
        rig.connection(OWNER)._hello_at -= JOIN_EVENT_WAIT_S         # the last Hello is old
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.connected

    run(tmp_path, store, scenario)


def test_speech_of_the_app_gives_an_utterance_and_the_reply_is_played_in_the_room(tmp_path: Path,
                                                                                 store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        connection = rig.connection(OWNER)
        await until(lambda: "<listen>" in session.played)
        events = session.events
        for _ in range(20):                                    # 640 ms of speech
            events.audio(rig.user_id(OWNER), SPEECH)
        await asyncio.sleep(0.05)
        assert conversation.state == "Listening" and rig.rig.broker.commands == []
        # No more frames come, as with DTX: the time without frames counts as time without speech.
        await until(lambda: len(rig.rig.broker.commands) == 1, timeout=5)
        await wait_listening(conversation)
        assert session.played.index("<work>") < session.played.index("en|reply to git push the branch")  # sound 2 first
        assert "en|reply to git push the branch" in session.played and session.played[-1] == "<listen>"
        kinds = [(item["kind"], item["text"]) for item in session.items() if item["type"] == "entry"]
        assert kinds == [("spoken", "git push the branch"), ("reply", "reply to git push the branch")]
        states = [item["state"] for item in session.items() if item["type"] == "state"]
        assert "Working" in states and "Speaking" in states and states[-1] == "Listening"
        assert any(item.get("status") == "status of git push the branch" for item in session.items())

        events.muted(rig.user_id(OWNER), True)
        await until(lambda: session.items()[-1].get("muted") is True)           # the state shows the mute
        for _ in range(20):
            events.audio(rig.user_id(OWNER), SPEECH)                                         # no audio goes to the conversation
        await asyncio.sleep(0.6)
        assert len(rig.rig.broker.commands) == 1 and conversation.connected and connection.present
        events.muted(rig.user_id(OWNER), False)
        await until(lambda: session.items()[-1].get("muted") is False)

        agent_session = conversation.agents.session_id                          # the agent works on its own
        assert agent_session is not None
        scope: JsonObject = {"agent": "claude", "session": agent_session}
        rig.rig.broker.push(agent_session, "state", {**scope, "state": "working"})
        rig.rig.broker.push(agent_session, "status", {**scope, "kind": "activity", "text": "editing b.py",
                                                      "language": "en"})
        await until(lambda: conversation.latest_status is not None and conversation.state == "Working")
        for _ in range(4):
            events.audio(rig.user_id(OWNER), SPEECH)                 # speech while the agent works: the latest status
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
        guest_session, _, _ = await rig.connect(user=GUEST)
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
        assert await code_of(run_call(OWNER, messages.RUN, {"request": "c3", "command": "settings"})) == \
            messages.UNKNOWN_COMMAND                                              # the app has its own view of them
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c4", "command": "nothing"})) == \
            messages.UNKNOWN_COMMAND
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c5", "command": "agent", "choice": 9})) == \
            messages.UNKNOWN_COMMAND
        assert await code_of(run_call(GUEST, messages.RUN, {"request": "c6"})) == messages.BAD_REQUEST

    run(tmp_path, store, scenario)


def test_a_new_connection_of_the_user_replaces_the_earlier_one(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, first_sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        agent_session = conversation.agents.session_id
        assert agent_session is not None
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "a long command"})
        await until(lambda: conversation.agent_working or len(rig.rig.broker.commands) == 1)
        before = len(session.sent)
        rig.connection(OWNER)._hello_at -= 60                        # device 1 connected some time ago
        second_sid = rig.server.app_join(user=OWNER)                             # device 2, the same identity
        assert not conversation.connected                                        # the earlier connection ended
        rig.server.app_leave(user=OWNER, sid=first_sid)                          # the server removes device 1
        welcome = await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        assert welcome["conversation"] == conversation.key and conversation.connected
        await wait_listening(conversation)
        after = session.sent[before:]
        items = [item for _, _, item in after]
        assert [item["seq"] for item in items] == list(range(1, len(items) + 1))  # the count starts again
        assert [item["type"] for item in items[:2]] == ["catalog", "state"]
        entries = [(i["kind"], i["text"], i["history"]) for i in items if i["type"] == "entry"]
        # The typed command is in the history of the connect; the reply of the running command comes one time.
        assert entries.count(("typed", "a long command", True)) == 1
        assert [e for e in entries if e[0] == "reply"] in ([("reply", "reply to a long command", False)],
                                                           [("reply", "reply to a long command", True)])
        assert "en|reply to a long command" in session.played or entries[-1][2] is True
        assert conversation.agents.session_id == agent_session and rig.connection(OWNER).present
        assert conversation_of(rig, OWNER) is conversation
        rig.server.app_leave(user=OWNER, sid=second_sid)
        assert not conversation.connected

    run(tmp_path, store, scenario)


def test_a_reply_while_the_app_is_away_is_in_the_history_of_the_next_connect_one_time(
        tmp_path: Path, store: CredentialStore) -> None:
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
        rig.server.app_attributes(OWNER, {messages.GUARD_ENABLED_ATTRIBUTE: "true"})
        for number in range(3):
            assert conversation.utterance(OWNER, spoken_utterance(f"Agent, command {number}"))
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
        assert (spoken["kind"], spoken["original"]) == ("spoken", "Agent, command 2")    # the text before the guard

    run(tmp_path, store, scenario, changes={"livekit.history.load": 4})


def test_livekit_bot_joins_again_after_a_restart_of_the_server_and_the_conversations_stay(
        tmp_path: Path, store: CredentialStore) -> None:
    """With the fake room server."""
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        await rig.connect(user=GUEST)
        conversation = conversation_of(rig, OWNER)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "a long command"})
        await until(lambda: len(rig.rig.broker.commands) == 1)
        agent_session = conversation.agents.session_id
        assert agent_session is not None
        rig.server.stop()                                         # the connection of each room ends
        assert not conversation.connected and not rig.joined(OWNER)
        with pytest.raises(RoomError):                            # a login in the outage: not available
            await rig.bot.rooms.join(user_id=rig.user_id(OWNER))
        await until(lambda: rig.server.failed_joins >= 6, timeout=5)      # a try every LIVEKIT_REJOIN, no limit
        assert sorted(rig.bot.rooms.user_ids()) == sorted([rig.user_id(OWNER), rig.user_id(GUEST)])
        await wait_listening(conversation)                        # the running command ended in the outage
        rig.server.down = False
        await until(lambda: rig.joined(OWNER) and rig.joined(GUEST), timeout=5)
        assert set(rig.server.joins[-2:]) == {f"voice_code.{rig.user_id(OWNER)}", f"voice_code.{rig.user_id(GUEST)}"}
        new_session = rig.room(OWNER)
        assert new_session is not session
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in new_session.played)
        assert conversation_of(rig, OWNER) is conversation and conversation.agents.session_id == agent_session
        entries = [(i["kind"], i["text"]) for i in new_session.items() if i["type"] == "entry"]
        assert entries == [("typed", "a long command"), ("reply", "reply to a long command")]   # from the history
        new_session.events.audio(rig.user_id(OWNER), SPEECH)                   # the audio of the new track goes to the segmenter
        assert conversation.segmenter(OWNER).active or conversation.state == "Listening"

    run(tmp_path, store, scenario, changes={"livekit.rejoin_s": 0.1})


def test_livekit_bot_leaves_a_room_after_room_keep_without_a_connection(tmp_path: Path,
                                                                       store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=GUEST)       # a login with no join of the app
        kept, sid, _ = await rig.connect(user=OWNER)
        await asyncio.sleep(2.2)      # ROOM_KEEP and one interval of the check
        assert session.left and rig.bot.rooms.user_ids() == [rig.user_id(OWNER)]         # ROOM_KEEP after the login
        assert not kept.left                                             # a room with a connection stays
        rig.server.app_leave(user=OWNER, sid=sid)
        await asyncio.sleep(0.3)
        assert not kept.left
        rig.server.app_join(user=OWNER)                                  # the connection comes back in ROOM_KEEP
        await asyncio.sleep(2.2)
        assert not kept.left and rig.joined(OWNER)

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


# --- the session of the user ------------------------------------------------------------------------------------------

def test_a_hello_needs_the_session_of_a_login_of_its_user(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        await rig.login(user=OWNER)
        await rig.login(user=GUEST)
        rig.server.app_join(user=OWNER)
        call = rig.server.call
        discord = await rig.rig.account(username="user-3", discord=True)
        other_front_end = await rig.rig.login(front_end="discord", username=discord.username)
        for session in ("", "unknown", rig.server.app_sessions[GUEST], other_front_end.id):
            assert await code_of(call(OWNER, messages.HELLO, {"protocol": 1, "session": session})) == \
                messages.SESSION_ENDED
        assert await code_of(call(OWNER, messages.TYPED, {"request": "r", "text": "x"})) == messages.NO_HELLO
        assert rig.rig.client.conversations() == []
        await call(OWNER, messages.HELLO, {"protocol": 1})
        assert conversation_of(rig, OWNER).connected

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("cause", ["password", "deletion"])
def test_the_end_of_the_session_ends_the_connection_and_livekit_bot_leaves_the_room(
        tmp_path: Path, store: CredentialStore, cause: str) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=GUEST)
        owner_session, _, _ = await rig.connect(user=OWNER)
        conversation, user_id = conversation_of(rig, GUEST), rig.user_id(GUEST)
        users = rig.rig.client.users
        if cause == "password":
            await users.set_password(user_id=user_id, password="another-long-password")
        else:
            await users.delete(user_id=user_id)
        assert not conversation.connected
        await until(lambda: session.left)                         # the app sees it
        assert rig.bot.rooms.user_ids() == [rig.user_id(OWNER)] and not owner_session.left
        assert conversation_of(rig, OWNER).connected
        if cause == "password":
            new = await users.login(front_end="livekit", username=GUEST, password="another-long-password")
            await rig.bot.rooms.join(user_id=user_id)
            rig.server.app_join(user=GUEST)
            await rig.server.call(GUEST, messages.HELLO, {"protocol": 1, "session": new.id})
            assert conversation.connected and conversation_of(rig, GUEST) is conversation

    run(tmp_path, store, scenario)


def test_a_session_stays_for_a_time_without_the_app_and_a_new_login_replaces_it(tmp_path: Path,
                                                                               store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        connection, users = rig.connection(OWNER), rig.rig.client.users
        connection._session_keep_s = 0.3
        _, sid, _ = await rig.connect(user=OWNER)
        first, = users.sessions(user_id=rig.user_id(OWNER))
        rig.server.app_leave(user=OWNER, sid=sid)
        sid = rig.server.app_join(user=OWNER)                     # e.g. a full reconnect of the SDK
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await asyncio.sleep(0.5)
        assert not first.ended and conversation_of(rig, OWNER).connected
        await rig.login(user=OWNER)                               # another device
        assert not first.ended
        sid = rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        second, = users.sessions(user_id=rig.user_id(OWNER))
        assert first.ended and second is not first and conversation_of(rig, OWNER).connected
        connection._hello_at -= JOIN_EVENT_WAIT_S
        rig.server.app_leave(user=OWNER, sid=sid)
        await asyncio.sleep(0.5)
        assert second.ended and users.sessions(user_id=rig.user_id(OWNER)) == []
        assert rig.joined(OWNER)                                  # ROOM_KEEP runs: the session was not in use

    run(tmp_path, store, scenario)


# --- the user settings and the password -----------------------------------------------------------------------------

def test_the_app_gets_and_changes_the_settings_of_the_user(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        call = rig.server.call

        async def answer(method: str, body: JsonObject) -> JsonObject:
            assert await call(OWNER, method, body) == {"request": body["request"]}
            await until(lambda: any(i.get("request") == body["request"] for i in session.items()))
            return next(i for i in session.items() if i.get("request") == body["request"])

        listed = await answer(messages.SETTINGS, {"request": "s1"})
        settings = listed["settings"]
        assert listed["type"] == "settings" and listed["error"] is None and isinstance(settings, list)
        pair = settings[0]
        assert isinstance(pair, dict) and isinstance(pair["values"], list)
        assert (pair["name"], pair["kind"], pair["value"], pair["default"], pair["is_default"]) == (
            "voice_pair.en", "choice", "en-1", "en-1", True)
        assert pair["values"][1] == {"value": "en-2", "title": rig.rig.client.languages.voice_pairs["en"].pairs["en-2"].title}
        changed = await answer(messages.SET_SETTING, {"request": "s2", "name": "voice_pair.en", "value": "en-2"})
        assert isinstance(changed["settings"], list) and isinstance(changed["settings"][0], dict)
        assert (changed["settings"][0]["value"], changed["settings"][0]["is_default"]) == ("en-2", False)
        refused = await answer(messages.SET_SETTING, {"request": "s3", "name": "voice_pair.en", "value": "pl-1"})
        assert refused["settings"] is None and "not permitted" in str(refused["error"])
        default = await answer(messages.SET_SETTING, {"request": "s4", "name": "voice_pair.en", "value": None})
        assert isinstance(default["settings"], list) and isinstance(default["settings"][0], dict)
        assert default["settings"][0]["is_default"] is True

        # Many changes at the same time keep their order.
        for number in range(10):
            await call(OWNER, messages.SET_SETTING, {"request": f"m{number}", "name": "guard_phrase",
                                                     "value": f"phrase {number}"})
        await until(lambda: any(i.get("request") == "m9" for i in session.items()))
        assert rig.rig.client.user_settings.guard_phrase(user_id=rig.user_id(OWNER)) == "phrase 9"

    run(tmp_path, store, scenario)


def test_the_app_changes_the_password_and_keeps_its_session(tmp_path: Path, store: CredentialStore,
                                                           caplog: pytest.LogCaptureFixture) -> None:
    new = "a-new-password-of-the-user"

    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        other = await rig.rig.login(front_end="livekit", username=OWNER)

        async def change(request: str, current: str, password: str) -> JsonValue:
            await rig.server.call(OWNER, messages.CHANGE_PASSWORD, {"request": request, "current": current,
                                                                    "new": password})
            await until(lambda: any(i.get("request") == request for i in session.items()))
            return next(i for i in session.items() if i.get("request") == request)["error"]

        assert await change("p1", "a wrong password", new) == "The current password is wrong."
        assert "at least 12 characters" in str(await change("p2", USER_PASSWORD, "short"))
        assert not other.ended
        assert await change("p3", USER_PASSWORD, new) is None
        assert other.ended and conversation_of(rig, OWNER).connected and not session.left
        assert await rig.rig.client.users.login(front_end="livekit", username=OWNER, password=new)

    with caplog.at_level(logging.DEBUG):
        run(tmp_path, store, scenario)
    assert new not in caplog.text and USER_PASSWORD not in caplog.text


@pytest.mark.parametrize("stuck", ["send", "audio", "playout"])
def test_a_call_of_the_room_that_does_not_end_gives_a_lost_connection(tmp_path: Path, store: CredentialStore,
                                                                     stuck: str) -> None:
    """A send runs under a lock: without a limit, the conversation sends nothing any more, also to a new app."""
    async def scenario(rig: BotRig) -> None:
        connection = rig.connection(OWNER)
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
        await until(lambda: rig.joined(OWNER))     # the room link joined again
        new_session = rig.room(OWNER)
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
            raise RuntimeError("the start failed")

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
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})                        # no join event yet
        conversation = conversation_of(rig, OWNER)
        say = asyncio.get_running_loop().create_task(conversation.feedback.say("An early output.", "en"))
        await asyncio.sleep(0.2)
        assert session.sent == [] and session.played == []
        rig.server.app_join(user=OWNER)
        await asyncio.wait_for(say, 5)
        assert session.played == ["en|An early output."]

        # The first load does not end: the output ends after LOAD_WAIT and is not played.
        connection = rig.connection(OWNER)
        connection._load_wait_s = 0.3
        connection._sid_at -= 60
        connection._hello_at -= 60
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await asyncio.wait_for(conversation.feedback.say("Not sent.", "en"), 2)
        assert "en|Not sent." not in session.played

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
        await until(lambda: rig.bot.rooms.user_ids() == [], timeout=5)                # ROOM_KEEP ends
        rig.server.hold_joins.set()
        await asyncio.sleep(0.2)
        assert rig.server.sessions == {} and not rig.joined(OWNER)  # livekit_bot left again
        assert rig.connection(OWNER).session is None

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
        await until(lambda: rig.bot.rooms.user_ids() == [], timeout=5)                # ROOM_KEEP ends
        again = asyncio.get_running_loop().create_task(rig.login(user=OWNER))
        await asyncio.sleep(0.2)
        assert len(rig.server.joins) == joins + 1                 # no second join at the same time
        hold.set()
        session = await again
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in session.played)
        assert not session.left and rig.connection(OWNER).session is session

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
            raise RuntimeError("the start failed")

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
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "yes"})       # no flag: no hold
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)

        def states(start: int) -> list[tuple[JsonValue, JsonValue]]:
            return [(i["state"], i["hold"]) for i in session.items()[start:] if i["type"] == "state"]

        assert not conversation.held and states(0)[-1] == ("Listening", False)
        session.played.clear()

        start = len(session.items())
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "true"})
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "true"})      # harmless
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
        rig.server.app_attributes(OWNER, {})                     # no attribute: no hold
        await until(lambda: states(start) == [("Listening", False)])
        await asyncio.sleep(0.2)
        assert session.played == [] and rig.rig.voices.made == []            # nothing is spoken later
        assert [i["text"] for i in session.items() if i["type"] == "entry" and i["kind"] == "reply"] == [
            "Pushed to GitHub. Second sentence."]                # one time
        assert not any("Hold" in record.getMessage() for record in records)      # a hold is a DEBUG line

    run(tmp_path, store, scenario)


def test_a_hold_cuts_the_audio_that_plays_and_no_limit_ends_the_connection(tmp_path: Path, store: CredentialStore,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connection_module, "PLAY_MARGIN_S", 1.0)

    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        connection = rig.connection(OWNER)
        connection._play_margin_s = 1.0
        await until(lambda: "<listen>" in session.played)
        session.played.clear()
        session.hold_playout = asyncio.Event()                   # the audio of the reply plays for a long time
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run it"})
        await until(lambda: session.played == ["en|reply to run it"])
        cleared = session.cleared
        await until(lambda: not conversation.agent_working)      # the state is Speaking only for the audio
        await asyncio.sleep(0.1)
        start = len(session.items())
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "true"})
        await wait_listening(conversation)
        assert session.cleared == cleared + 1                    # the audio that waits is not played
        assert [(i["state"], i["hold"]) for i in session.items()[start:] if i["type"] == "state"] == [
            ("Listening", True)]                                 # never Speaking in a hold
        session.hold_playout = None
        await asyncio.sleep(1.3)                                 # longer than the limit of the playback
        assert conversation.connected and connection.session is session and not session.left
        assert session.played == ["en|reply to run it"]
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "false"})
        await asyncio.sleep(0.2)
        assert session.played == ["en|reply to run it"]          # the cut output is not played again

    run(tmp_path, store, scenario)


def test_the_hold_attribute_applies_at_each_hello_and_ends_with_the_connection(tmp_path: Path,
                                                                             store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        sid = rig.server.app_join(user=OWNER)
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "true"})      # before the Hello
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        conversation = conversation_of(rig, OWNER)
        assert conversation.held
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "run it"})
        await until(lambda: any(i.get("text") == "reply to run it" for i in session.items()))
        await wait_listening(conversation)
        await asyncio.sleep(0.3)
        assert session.played == []                              # also no sound 1 of the first load

        # The app sends Hello again in the call: the attribute keeps the hold, and nothing is played.
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        assert conversation.held
        await until(lambda: session.types().count("history_end") == 2)
        await asyncio.sleep(0.3)
        assert session.played == []
        assert [i["hold"] for i in session.items() if i["type"] == "state"][-1] is True      # the state of this load

        # The connection ends in the call. A new presence has no attributes: only new outputs are spoken.
        rig.connection(OWNER)._hello_at -= JOIN_EVENT_WAIT_S     # the Hello is not a new one
        rig.server.app_leave(user=OWNER, sid=sid)
        assert not conversation.held and not conversation.connected
        rig.server.app_join(user=OWNER)
        rig.server.app_attributes(OWNER, {})
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: "<listen>" in session.played)
        await wait_listening(conversation)
        await asyncio.sleep(0.3)
        assert session.played == ["<listen>"]                                # sound 1 comes one time

    run(tmp_path, store, scenario)


# --- guard of the app ----------------------------------------------------------------------------------------------

def test_the_guard_attribute_of_the_app_sets_the_guard_and_no_value_keeps_it(tmp_path: Path,
                                                                           store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)

        async def say(text: str) -> None:
            assert conversation.utterance(OWNER, spoken_utterance(text))
            await wait_listening(conversation)
            await asyncio.sleep(0.05)

        await say("command 1")                                   # a connection starts with the guard off
        rig.server.app_attributes(OWNER, {messages.GUARD_ENABLED_ATTRIBUTE: "true"})
        await say("command 2")                                   # no guard phrase: dropped
        await say("Agent, command 3")
        await conversation.change_setting(name="guard_phrase", value="^go(?P<command>.*)")
        await say("Agent, command 4")
        await say("Go, command 5")                               # the phrase is a setting of the user
        rig.server.app_attributes(OWNER, {messages.GUARD_ENABLED_ATTRIBUTE: "false"})
        await say("command 6")
        rig.server.app_attributes(OWNER, {})                     # no value: the guard stays off
        await say("command 7")
        rig.server.app_attributes(OWNER, {messages.GUARD_ENABLED_ATTRIBUTE: "true"})
        rig.server.app_attributes(OWNER, {messages.GUARD_ENABLED_ATTRIBUTE: ""})       # no value: the guard stays on
        await say("command 8")
        rig.server.app_attributes(OWNER, {})
        await say("Go, command 9")
        spoken = [i["text"] for i in session.items() if i["type"] == "entry" and i["kind"] == "spoken"]
        assert spoken == ["command 1", "command 3", "command 5", "command 6", "command 7", "command 9"]
        assert conversation.guard_enabled

    run(tmp_path, store, scenario)


def test_the_end_of_the_connection_turns_the_guard_off(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        rig.server.app_attributes(OWNER, {messages.GUARD_ENABLED_ATTRIBUTE: "true"})
        await until(lambda: "<listen>" in session.played)
        assert conversation.utterance(OWNER, spoken_utterance("command 1"))      # no guard phrase: dropped
        await wait_listening(conversation)
        rig.connection(OWNER)._hello_at -= JOIN_EVENT_WAIT_S
        rig.server.app_leave(user=OWNER, sid=sid)
        rig.server.app_join(user=OWNER)
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: session.types().count("history_end") == 2)
        assert conversation.utterance(OWNER, spoken_utterance("command 2"))      # the new connection: guard off
        await wait_listening(conversation)
        await asyncio.sleep(0.1)
        assert [i["text"] for i in session.items() if i["type"] == "entry" and i["kind"] == "spoken"
                and i.get("history") is not True] == ["command 2"]

    run(tmp_path, store, scenario)


# --- replay of an entry --------------------------------------------------------------------------------------------

def test_the_app_starts_and_stops_a_replay_of_a_reply_and_sees_it_in_the_state(tmp_path: Path,
                                                                             store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session = await rig.login(user=OWNER)
        rig.server.app_join(user=OWNER)
        start: JsonObject = {"entry": 1, "active": True}
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, start)) == messages.NO_HELLO
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "history_end" in session.types())
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "true"})
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "push to github"})
        await until(lambda: any(i.get("kind") == "reply" for i in session.items()))
        await wait_listening(conversation)
        entry = next(i["id"] for i in session.items() if i.get("kind") == "reply")
        assert isinstance(entry, int)
        start = {"entry": entry, "active": True}
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, start)) == messages.SPEECH_OFF
        rig.server.app_attributes(OWNER, {messages.HOLD_ATTRIBUTE: "false"})
        unknown: JsonObject = {"entry": 9999, "active": True}
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, unknown)) == messages.UNKNOWN_ENTRY
        assert await code_of(rig.server.call(OWNER, messages.REPLAY, {"entry": "1", "active": True})) == \
            messages.BAD_REQUEST

        def replays() -> list[JsonValue]:
            return [i["replay"] for i in session.items() if i["type"] == "state"]

        entries = session.types().count("entry")
        session.played.clear()
        session.hold_playout = asyncio.Event()                   # the audio plays until the test stops it
        assert await rig.server.call(OWNER, messages.REPLAY, start) == {"request": None}
        await until(lambda: replays()[-1] == entry)
        await until(lambda: "en|Second sentence." in session.played)
        cleared = session.cleared
        assert await rig.server.call(OWNER, messages.REPLAY, {"entry": entry, "active": False}) == {"request": None}
        session.hold_playout = None
        await until(lambda: replays()[-1] is None)
        await wait_listening(conversation)
        assert session.cleared == cleared + 1                    # the audio that waits is not played
        assert session.types().count("entry") == entries         # a replay is no new entry

    run(tmp_path, store, scenario)


def test_an_error_log_line_of_an_agent_is_a_status_only_for_a_present_administrator(tmp_path: Path,
                                                                                   store: CredentialStore) -> None:
    async def scenario(rig: BotRig) -> None:
        session, _, _ = await rig.connect(user=OWNER)
        guest_session, _, _ = await rig.connect(user=GUEST)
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
        users = rig.rig.client.users                             # the account type is read when the line comes
        await users.set_administrator(user_id=rig.user_id(OWNER), administrator=False)
        await rig.rig.client.link.dispatch(line)
        assert owner.feedback.latest_status is None
        await users.set_administrator(user_id=rig.user_id(GUEST), administrator=True)
        await rig.rig.client.link.dispatch(line)
        assert guest.feedback.latest_status == {"kind": "error", "text": "the tool of a command failed"}

    run(tmp_path, store, scenario)


def test_the_app_gets_the_spoken_text_of_a_reply_and_the_times_of_its_words(tmp_path: Path,
                                                                           store: CredentialStore) -> None:
    """The entry has the spoken text; a speech_timing item with the entry ID comes for each sentence before it
    plays; the history at the next connect has the words."""
    async def scenario(rig: BotRig) -> None:
        session, sid, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig, OWNER)
        await until(lambda: "<listen>" in session.played)
        await rig.server.call(OWNER, messages.TYPED, {"request": "r1", "text": "see `src/main.py` (now) on github"})
        await wait_listening(conversation)
        items = session.items()
        reply = next(item for item in items if item["type"] == "entry" and item["kind"] == "reply")
        assert (reply["text"], reply["spoken_text"], reply["spoken_words"]) == (
            "Pushed to GitHub. Second sentence.", "Pushed to GitHub. Second sentence.", None)
        typed = next(item for item in items if item["type"] == "entry" and item["kind"] == "typed")
        assert (typed["spoken_text"], typed["spoken_words"]) == (None, None)
        timings = [item for item in items if item["type"] == "speech_timing"]
        assert [item["entry"] for item in timings] == [reply["id"], reply["id"]]
        first, second = timings[0]["words"], timings[1]["words"]
        assert isinstance(first, list) and isinstance(second, list)
        assert [w["start"] for w in first if isinstance(w, dict)] == [0, 7, 10]
        assert [w["start"] for w in second if isinstance(w, dict)] == [18, 25]
        assert first[0] == {"start": 0, "end": 6, "text_start": 0, "text_end": 6, "start_ms": 0, "end_ms": 100}
        assert items.index(timings[0]) < items.index(timings[1])
        for _ in range(100):                                                  # the words are stored after the speech
            entries = [e for e in await conversation.last_entries(count=5) if e.kind == "reply"]
            if entries and entries[0].spoken_words:
                break
            await asyncio.sleep(0.02)
        assert entries and entries[0].spoken_text == "Pushed to GitHub. Second sentence."
        assert entries[0].spoken_words is not None and len(entries[0].spoken_words) == 5
        rig.server.app_leave(user=OWNER, sid=sid)
        rig.server.app_join(user=OWNER)
        start = len(session.items())
        await rig.server.call(OWNER, messages.HELLO, {"protocol": 1})
        await until(lambda: any(i["type"] == "history_end" for i in session.items()[start:]))
        history = [i for i in session.items()[start:] if i["type"] == "entry" and i["kind"] == "reply"]
        assert history[0]["spoken_text"] == "Pushed to GitHub. Second sentence."
        assert history[0]["spoken_words"] == first + second

    run(tmp_path, store, scenario)


def test_the_app_gets_the_times_of_the_sentences_in_their_order_when_the_entry_is_stored_between_two_sentences(
        tmp_path: Path, store: CredentialStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The history gives the ID of the entry in the step of the event loop in which the second sentence is made."""
    async def scenario(rig: BotRig) -> None:
        client = rig.rig.client
        stored, release = asyncio.Event(), asyncio.Event()
        add, speech = client.history.add, client.speech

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

        monkeypatch.setattr(client, "speech", parts)
        session, _, _ = await rig.connect(user=OWNER)
        conversation = conversation_of(rig=rig, user=OWNER)
        await until(check=lambda: "<listen>" in session.played)
        monkeypatch.setattr(client.history, "add", held_add)
        await conversation.feedback.send(
            output=conversation._entry_output(kind=OutputKind.REPLY, text="One. Two.", language="en"))
        await until(check=lambda: len([item for item in session.items() if item["type"] == "speech_timing"]) == 2)
        reply, = [item for item in session.items() if item["type"] == "entry"]
        timings = [item for item in session.items() if item["type"] == "speech_timing"]
        assert [(item["entry"], [word["start"] for word in words_of(item=item)]) for item in timings] == [
            (reply["id"], [0]), (reply["id"], [5])]

    run(tmp_path=tmp_path, store=store, scenario=scenario)


def words_of(item: JsonObject) -> list[JsonObject]:
    words = item["words"]
    assert isinstance(words, list)
    return [word for word in words if isinstance(word, dict)]
