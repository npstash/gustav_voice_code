"""Unit tests of livekit_bot: the token maker, the room messages and the room of the SDK."""
import asyncio
import importlib
import itertools
import math
import struct
from pathlib import Path
from collections.abc import Callable

import jwt
import pytest
from fake_livekit import API_KEY, API_SECRET
from fake_rtc import AudioSource, Participant, Room, fake_sdk

from gustav_voice_code_livekit_bot import messages
from gustav_voice_code_livekit_bot import settings as bot_settings
from gustav_voice_code_web import settings as web_settings
from gustav_voice_code_livekit_bot.messages import MessageError
from gustav_voice_code_livekit_bot.tokens import BOT_IDENTITY, TokenMaker
from gustav_voice_code_livekit_bot.sdk import RoomError
from gustav_voice_code_voice_client.history import HistoryEntry
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.timing import SpokenWord
from gustav_voice_code_voice_client.user_settings import PermittedValue, SettingKind, UserSetting


def test_the_committed_configuration_addresses_livekit_by_container_name(tmp_path: Path) -> None:
    conf = bot_settings.config(local_path=None).conf
    assert conf.get_str("livekit.url") == "ws://livekit:7880" and conf.get("livekit.history.load") == 50
    assert web_settings.config(local_path=None).conf.get("web.listen") == ["0.0.0.0"]
    local = tmp_path / "livekit.yaml"
    local.write_text("livekit:\n  history:\n    load: 4\nhistory:\n  load: 3\nweb:\n  port: 1\n", encoding="utf-8")
    config = bot_settings.config(local_path=local)
    assert config.name == "livekit" and config.values.get_int("livekit.history.load") == 4
    assert config.conf.unknown_keys == ["history.load", "web.port"]           # keys of other components
    assert all(config.at_restart(key) for key, _ in config.conf.items())


def test_a_token_allows_only_the_room_of_its_user() -> None:
    maker = TokenMaker(api_key=API_KEY, api_secret=API_SECRET, ttl_s=60)
    claims = jwt.decode(maker.app_token(user_id="owner"), API_SECRET, algorithms=["HS256"])
    assert (claims["iss"], claims["sub"]) == (API_KEY, "owner")
    assert claims["video"] == {"roomJoin": True, "room": "voice_code.owner", "canPublish": True,
                               "canSubscribe": True, "canPublishData": True, "canPublishSources": ["microphone"],
                               "canUpdateOwnMetadata": True}
    assert 55 <= claims["exp"] - claims["nbf"] <= 65              # TOKEN_TTL
    bot = jwt.decode(maker.bot_token(user_id="owner"), API_SECRET, algorithms=["HS256"])
    assert (bot["sub"], bot["video"]["room"]) == (BOT_IDENTITY, "voice_code.owner")
    assert maker.app_token(user_id="guest") != maker.app_token(user_id="owner")
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(maker.app_token(user_id="owner"), "another secret of the same length 0123", algorithms=["HS256"])


def test_each_call_of_the_app_is_checked_against_its_schema() -> None:
    hello: JsonObject = {"protocol": 2, "session": "s1", "app_version": "0.7.0", "unknown_field": True}    # ignored
    assert messages.Hello.of(body=hello) == messages.Hello(protocol=2, session="s1", app_version="0.7.0")
    assert messages.Hello.of(body={"protocol": 1, "session": "s1"}).app_version is None
    typed = messages.TypedCommand.of(body={"request": "r1", "text": "run the tests"})
    assert (typed.request, typed.text) == ("r1", "run the tests")
    run = messages.CommandRun.of(body={"request": "r2", "command": "agent", "choice": 2, "value": None})
    assert (run.command, run.choice, run.value) == ("agent", 2, None)
    assert messages.CommandRun.of(body={"request": "r3", "command": "status"}).choice is None
    assert messages.LoginRequest.of(body={"username": "owner", "password": "x"}).username == "owner"
    assert messages.SettingsRequest.of(body={"request": "r4"}).request == "r4"
    assert messages.SettingChange.of(body={"request": "r5", "name": "agent", "value": "claude"}) == \
        messages.SettingChange(request="r5", name="agent", value="claude")
    assert messages.SettingChange.of(body={"request": "r5", "name": "agent", "value": None}).value is None
    password = messages.PasswordChange.of(body={"request": "r6", "current": "hunter2", "new": "hunter3"})
    assert (password.current, password.new) == ("hunter2", "hunter3")
    for secret in (password, messages.LoginRequest(username="owner", password="hunter2"),
                   messages.Hello(protocol=1, session="hunter2", app_version=None)):
        assert "hunter" not in repr(secret)
    assert messages.TypedCommand.of(body={"request": "r", "text": "half \ud83d"}).text == "half \ufffd"
    assert messages.CommandRun.of(body={"request": "r", "command": "agent", "value": "\ude00"}).value == "\ufffd"
    assert messages.encode(item={"text": "half \ud83d"}) == '{"text":"half \ufffd"}'
    bad: list[tuple[Callable[[JsonObject], object], JsonObject]] = [
        (messages.Hello.of, {}), (messages.Hello.of, {"protocol": 1}),
        (messages.Hello.of, {"protocol": "1", "session": "s1"}), (messages.Hello.of, {"protocol": True, "session": "s1"}),
        (messages.SettingsRequest.of, {}), (messages.SettingChange.of, {"request": "r1", "value": "x"}),
        (messages.SettingChange.of, {"request": "r1", "name": "agent", "value": 1}),
        (messages.PasswordChange.of, {"request": "r1", "new": "x"}),
        (messages.TypedCommand.of, {"request": "r1"}), (messages.TypedCommand.of, {"request": "", "text": "x"}),
        (messages.TypedCommand.of, {"request": "r" * 65, "text": "x"}), (messages.TypedCommand.of, {"request": 1, "text": "x"}),
        (messages.CommandRun.of, {"request": "r1"}), (messages.CommandRun.of, {"request": "r1", "command": "agent", "choice": "2"}),
        (messages.CommandRun.of, {"request": "r1", "command": "agent", "value": 5}),
        (messages.LoginRequest.of, {"username": "owner"}),
        (messages.LoginRequest.of, {"username": "owner", "password": 5})]
    for check, body in bad:
        with pytest.raises(MessageError):
            check(body)
    for text in ("not json", "[1, 2]", '"text"'):
        with pytest.raises(MessageError):
            messages.parse(text=text)


def test_the_items_for_the_app_have_the_fields_of_their_schemas() -> None:
    assert messages.login_error("blocked", "Wait.", retry_after_s=5) == {"error": "blocked", "message": "Wait.",
                                                                         "retry_after_s": 5}
    assert "retry_after_s" not in messages.login_error("invalid_login", "No.")
    state = messages.state_item(state="Working", muted=True, hold=True, replay=7, agent="claude",
                                agent_state="working", chat=None, status=("editing a.py", "en"))
    assert state == {"type": "state", "state": "Working", "muted": True, "hold": True, "replay": 7,
                     "agent": "claude", "agent_state": "working", "chat": None, "status": "editing a.py", "status_language": "en"}
    assert messages.AppAttributes.of(attributes={}) == messages.AppAttributes(hold=False, guard_enabled=None)
    assert messages.AppAttributes.of(attributes={
        "voice_code.hold": "true", "voice_code.guard_enabled": "false", "other": "x"}) == \
        messages.AppAttributes(hold=True, guard_enabled=False)
    assert messages.AppAttributes.of(attributes={"voice_code.hold": "yes", "voice_code.guard_enabled": "True"}) == \
        messages.AppAttributes(hold=False, guard_enabled=None)
    assert messages.HOLD_ATTRIBUTE not in messages.METHODS
    assert messages.Replay.of(body={"entry": 7, "active": True, "later": 1}) == messages.Replay(entry=7, active=True)
    bad_replays: list[JsonObject] = [{}, {"entry": 7}, {"active": True}, {"entry": "7", "active": True},
                                     {"entry": True, "active": True}, {"entry": 0, "active": True},
                                     {"entry": 2 ** 63, "active": True}, {"entry": 7, "active": 1}]
    for bad in bad_replays:
        with pytest.raises(MessageError):
            messages.Replay.of(body=bad)
    long_text = "ż" * (messages.ENTRY_TEXT_MAX // 2 + 10)            # 2 bytes for each character
    cut = messages.cut(text=long_text)
    assert cut.endswith(" (cut)") and len(cut.encode()) <= messages.ENTRY_TEXT_MAX + 6
    assert messages.cut(text="short") == "short"
    assert messages.welcome(conversation="livekit/owner", username="owner", load=3) == {
        "protocol": 1, "conversation": "livekit/owner", "username": "owner", "load": 3}
    words = (SpokenWord(start=0, end=3, text_start=0, text_end=3, start_ms=0, end_ms=200),
             SpokenWord(start=4, end=8, text_start=5, text_end=16, start_ms=250, end_ms=700))
    stored = HistoryEntry(front_end="livekit", user_id="u1", kind="reply", text="See `src/main.py`.", agent="claude",
                          language="en", spoken_text="See main.", spoken_words=words, id=7)
    assert messages.entry_item(entry=stored, entry_id=7, history=True) == {
        "type": "entry", "id": 7, "kind": "reply", "text": "See `src/main.py`.", "original": None, "language": "en",
        "notice_kind": None, "agent": "claude", "history": True, "spoken_text": "See main.",
        "spoken_words": [{"start": 0, "end": 3, "text_start": 0, "text_end": 3, "start_ms": 0, "end_ms": 200},
                         {"start": 4, "end": 8, "text_start": 5, "text_end": 16, "start_ms": 250, "end_ms": 700}]}
    fresh = HistoryEntry(front_end="livekit", user_id="u1", kind="typed", text="run it", agent="claude")
    assert messages.entry_item(entry=fresh, entry_id=None, history=False) == {
        "type": "entry", "id": None, "kind": "typed", "text": "run it", "original": None, "language": None,
        "notice_kind": None, "agent": "claude", "history": False, "spoken_text": None, "spoken_words": None}
    assert messages.speech_timing_item(entry=7, words=words[:1]) == {
        "type": "speech_timing", "entry": 7,
        "words": [{"start": 0, "end": 3, "text_start": 0, "text_end": 3, "start_ms": 0, "end_ms": 200}]}
    setting = UserSetting(name="agent", title="Agent", kind=SettingKind.CHOICE, value="claude", default="opencode",
                          is_default=False, values=(PermittedValue(value="claude", title="Claude"),))
    assert messages.settings_item(request="r1", settings=[setting]) == {
        "type": "settings", "request": "r1", "error": None, "settings": [
            {"name": "agent", "title": "Agent", "kind": "choice", "value": "claude", "default": "opencode",
             "is_default": False, "values": [{"value": "claude", "title": "Claude"}]}]}
    assert messages.settings_item(request="r1", settings=None, error="No.") == {
        "type": "settings", "request": "r1", "error": "No.", "settings": None}
    assert messages.password_item(request="r2") == {"type": "password", "request": "r2", "error": None}


class SilentEvents:
    """The events of a room that nobody needs."""

    def __init__(self) -> None:
        self.ended = 0

    def disconnected(self) -> None:
        self.ended += 1


def test_a_failed_registration_leaves_the_room_before_the_join_fails() -> None:
    """livekit_bot must not stay in a room that it cannot serve."""
    events = SilentEvents()
    with fake_sdk():
        server = importlib.import_module("gustav_voice_code_livekit_bot.livekit_sdk").LivekitServer()
        with pytest.raises(RoomError, match="no registration"):
            asyncio.run(server.join("ws://example.org", "token", events))
    assert Room.left == 1 and events.ended == 1


def test_a_publish_of_the_track_speech_that_does_not_end_fails_after_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        module = importlib.import_module("gustav_voice_code_livekit_bot.livekit_sdk")
        monkeypatch.setattr(module, "PUBLISH_TIMEOUT_S", 0.2)
        Participant.publish_never_ends = True
        session = module.LivekitSession(room=Room(), events=SilentEvents())
        with pytest.raises(RoomError, match="did not take the track speech"):
            await asyncio.wait_for(session.start_speech(), 3)
        Participant.publish_never_ends = False
        await session.start_speech()                                         # a later publish works
        await session.play(sine(rate=48000, seconds=0.1))
        assert AudioSource.made[-1].data

    with fake_sdk():
        asyncio.run(scenario())


def sine(rate: int, seconds: float) -> Pcm:
    count = int(rate * seconds)
    return Pcm(struct.pack(f"<{count}h", *(round(8000 * math.sin(2 * math.pi * 440 * n / rate)) for n in range(count))),
               rate)


def largest_step(data: bytes) -> int:
    samples: tuple[int, ...] = struct.unpack(f"<{len(data) // 2}h", data)
    return max(abs(after - before) for before, after in itertools.pairwise(samples))


def test_the_audio_track_gets_each_sample_rate_as_the_one_rate_of_its_source() -> None:
    """The source of the SDK refuses a frame with another rate. The voices have different rates."""
    async def scenario() -> None:
        session = importlib.import_module("gustav_voice_code_livekit_bot.livekit_sdk").LivekitSession(
            room=Room(), events=SilentEvents())
        await session.play(sine(rate=22050, seconds=0.1))                    # no track yet: nothing plays
        await session.start_speech()
        source, = AudioSource.made

        async def output(parts: list[Pcm]) -> bytes:
            source.data = b""
            for part in parts:
                await session.play(part)
            await session.wait_playout()
            return source.data

        assert (source.sample_rate, source.num_channels) == (48000, 1)
        for rate in (48000, 22050, 16000, 24000):                            # one output of each rate
            assert abs(len(await output([sine(rate=rate, seconds=0.5)])) / 2 / 48000 - 0.5) < 0.001
        mixed = await output([sine(rate=rate, seconds=0.5) for rate in (22050, 16000, 48000, 24000)])
        assert abs(len(mixed) / 2 / 48000 - 2.0) < 0.002                     # no lost tail at a change of the rate
        assert source.waits == 5

        # The cuts between the parts of one rate are not in the audio.
        whole = sine(rate=22050, seconds=0.5)
        pieces = [Pcm(whole.data[start:start + 1470], 22050) for start in range(0, len(whole.data), 1470)]
        assert await output(pieces) == await output([whole])
        assert largest_step(await output(pieces)) < 1000                     # a sine of 440 Hz has steps of 460

        # A cut output leaves no rest for the next one.
        source.data = b""
        await session.play(sine(rate=22050, seconds=0.5))
        session.clear_playback()
        cut = len(source.data)
        await session.play(whole)
        await session.wait_playout()
        assert source.data[cut:] == await output([whole])
        assert await output([Pcm(b"", 22050)]) == b""

    with fake_sdk():
        asyncio.run(scenario())
