"""Integration test of livekit_bot with a real LiveKit server and the LiveKit SDK. CI does not run it.

It needs the SDK (requirements-sdk.txt) and a server binary: GUSTAW_VOICE_CODE_LIVEKIT_SERVER gives its path.
The test starts the server with a key of the test. A small app client of the SDK logs in, joins the room and
uses the room protocol.

The WebRTC library does not use the loopback interface for media. Thus the test runs in a network namespace of
its own, with a dummy interface for the media: nothing outside the namespace reaches the server, and the
namespace reaches no other network. Run it with:

    unshare -rn bash -c 'ip link set lo up; ip link add d0 type dummy; ip addr add 10.77.0.1/24 dev d0;
        ip link set d0 up; GUSTAW_VOICE_CODE_LIVEKIT_SERVER=<binary> exec python -m pytest -m target_livekit tests'
"""
import array
import asyncio
import json
import logging
import os
import socket
import struct
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import pytest

pytestmark = [pytest.mark.target, pytest.mark.target_livekit]
rtc = pytest.importorskip("livekit.rtc")

from fake_livekit import API_KEY, API_SECRET, FakeUsers, load_with_bot  # noqa: E402
from maya_auth import CredentialStore  # noqa: E402
from secrets_rig import CREDENTIALS  # noqa: E402
from voice_rig import FakeVoices, make_rig, reply_script, until  # noqa: E402

from gustaw_voice_code_livekit_bot import messages  # noqa: E402
from gustaw_voice_code_livekit_bot.frontend import LivekitBot  # noqa: E402
from gustaw_voice_code_voice_client import logs  # noqa: E402
from gustaw_voice_code_voice_client.conversation import Conversation, SpeechSide  # noqa: E402
from gustaw_voice_code_voice_client.pcm import Pcm  # noqa: E402
from gustaw_voice_code_voice_client.speech import VoiceSynthesizer  # noqa: E402

SERVER = os.environ.get("GUSTAW_VOICE_CODE_LIVEKIT_SERVER", "")
VOICE_MODEL = os.environ.get("GUSTAW_VOICE_CODE_VOICE_MODEL", "")               # a Piper voice, a .onnx file
OUTAGE_S = float(os.environ.get("GUSTAW_VOICE_CODE_LIVEKIT_OUTAGE_S", "60"))    # longer than the SDK waits
NODE_IP = os.environ.get("GUSTAW_VOICE_CODE_LIVEKIT_NODE_IP", "10.77.0.1")       # the address of the media
SIGNAL_PORT, MEDIA_PORT, LOGIN_PORT, PROXY_PORT = 17890, 17892, 38997, 17894
URL = f"ws://127.0.0.1:{SIGNAL_PORT}"
OWNER = "user-1"
CONFIG = f"""port: {SIGNAL_PORT}
bind_addresses: [127.0.0.1]
keys: {{{API_KEY}: {API_SECRET}}}
rtc:
  tcp_port: 0
  udp_port: {MEDIA_PORT}
  use_external_ip: false
  node_ip: {NODE_IP}
  ips:
    includes: [{NODE_IP}/32]
logging: {{level: info}}
"""


def tone(rate: int, seconds: float) -> Pcm:
    """A square wave of 441 Hz: audio that the codec keeps."""
    half = rate // 882
    period = struct.pack("<h", 8000) * half + struct.pack("<h", -8000) * half
    return Pcm(period * int(rate * seconds / (2 * half)), rate)


class ToneVoices(FakeVoices):
    """The speech of each text is a tone of 0.5 s."""

    def _made(self, text: str) -> Pcm:
        self.made.append(text)
        return tone(rate=22050, seconds=0.5)


class Server:
    """The LiveKit server of the test, on the loopback interface."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.process: subprocess.Popen[bytes] | None = None
        (folder / "livekit.yaml").write_text(CONFIG, encoding="utf-8")

    async def start(self) -> None:
        log = (self.folder / "livekit.log").open("ab")
        self.process = subprocess.Popen([SERVER, "--config", str(self.folder / "livekit.yaml")], stdout=log,
                                        stderr=subprocess.STDOUT, cwd=self.folder)
        for _ in range(100):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", SIGNAL_PORT)) == 0:
                    return
            await asyncio.sleep(0.1)
        raise AssertionError("the LiveKit server did not start")

    def stop(self) -> None:
        if self.process is not None:
            self.process.kill()             # a hard stop: the server gives no time to its participants
            self.process.wait(timeout=10)
            self.process = None


class App:
    """A small app: it logs in, joins the room of its user and records what livekit_bot sends."""

    def __init__(self) -> None:
        self.room = rtc.Room()
        self.content: list[dict[str, object]] = []
        self.speech: list[dict[str, object]] = []
        self.loud_frames = 0
        self.frames = 0
        self.tracks: list[str] = []
        self.disconnected: list[object] = []
        self._readers: list[asyncio.Task[None]] = []
        self._started: list[tuple[list[dict[str, object]], dict[str, object]]] = []
        self.room.on("track_subscribed", self._subscribed)
        self.room.on("disconnected", self.disconnected.append)

    def _text(self, into: list[dict[str, object]]):
        """A handler that keeps the items in the order in which their text streams started."""
        def handle(reader, identity: str) -> None:
            slot: dict[str, object] = {}
            self._started.append((into, slot))

            async def read() -> None:
                slot.update(json.loads(await reader.read_all()))
                while self._started and self._started[0][1]:          # each earlier stream is read
                    target, item = self._started.pop(0)
                    target.append(item)
            self._readers.append(asyncio.ensure_future(read()))
        return handle

    def _subscribed(self, track, publication, participant) -> None:
        self.tracks.append(publication.name)

        async def read() -> None:
            async for event in rtc.AudioStream(track, sample_rate=16000, num_channels=1):
                samples = array.array("h", bytes(event.frame.data))
                self.frames += 1
                if max(abs(sample) for sample in samples) > 1000:
                    self.loud_frames += 1
        self._readers.append(asyncio.ensure_future(read()))

    async def login(self, password: str = "password-1") -> tuple[int, dict[str, object]]:
        async with aiohttp.ClientSession() as session:
            async with session.post(f"http://127.0.0.1:{LOGIN_PORT}/v1/login",
                                    json={"user": OWNER, "password": password}) as response:
                return response.status, await response.json()

    async def join(self) -> None:
        status, result = await self.login()
        assert status == 200 and result["room"] == f"voice_code.{OWNER}"
        await self.room.connect(str(result["url"]), str(result["token"]))
        self.room.register_text_stream_handler(messages.CONTENT_TOPIC, self._text(self.content))
        self.room.register_text_stream_handler(messages.SPEECH_TOPIC, self._text(self.speech))

    async def call(self, method: str, body: dict[str, object]) -> dict[str, object]:
        answer = await self.room.local_participant.perform_rpc(
            destination_identity="voice_code.bot", method=method, payload=json.dumps(body), response_timeout=5)
        return json.loads(answer)

    def types(self) -> list[object]:
        return [item["type"] for item in sorted(self.content, key=lambda item: int(str(item["seq"])))]

    async def leave(self) -> None:
        for reader in self._readers:
            reader.cancel()
        await self.room.disconnect()


@pytest.mark.skipif(not SERVER, reason="GUSTAW_VOICE_CODE_LIVEKIT_SERVER gives no server binary")
def test_the_room_protocol_with_a_real_livekit_server(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> None:
        server = Server(folder=tmp_path)
        await server.start()
        rig = await make_rig(tmp_path=tmp_path, store=store, script=reply_script, load=load_with_bot, changes={
            "livekit.url": URL, "livekit.public_url": URL, "livekit.rejoin_s": 2.0, "login.port": LOGIN_PORT,
            "livekit.room_keep_s": 600.0,           # the room stays in the list for the whole outage
            "livekit.api_key": {"system": "Example LiveKit 01", "key": "api_key"},
            "livekit.api_secret": {"system": "Example LiveKit 01", "key": "api_secret"}})
        logs.add_handler(logging.StreamHandler(sys.stderr))       # the log of the bot, for a failed run
        rig.client.voices = ToneVoices()
        rig.client.voices.load({}, {"en": {"en": "voice_en"}})
        rig.client.sounds = {number: tone(rate=48000, seconds=0.2) for number in (1, 2, 3)}
        users = FakeUsers({OWNER: ("password-1", True)})
        bot = LivekitBot(rig.client, CREDENTIALS, store, users=users)          # the room server of the SDK
        running = asyncio.get_running_loop().create_task(bot.run())
        await asyncio.sleep(0.3)
        first, second, third = App(), App(), App()
        try:
            # A login, the join and Hello: the Welcome, then the start items in order, and the track speech.
            assert (await first.login(password="a wrong password"))[0] == 401
            await first.join()
            assert bot.rooms.joined(user=OWNER)
            await asyncio.sleep(1.0)
            assert first.content == [] and first.loud_frames == 0               # nothing before Hello
            welcome = await first.call(messages.HELLO, {"protocol": 1, "speech_side": "service"})
            load = welcome.pop("load")
            assert welcome == {"protocol": 1, "conversation": f"livekit/{OWNER}", "user": OWNER,
                               "administrator": True, "speech_side": "service"}
            await until(lambda: "history_end" in first.types(), timeout=10)
            assert first.types()[:3] == ["catalog", "state", "history_end"]
            await until(lambda: first.tracks == ["speech"], timeout=10)
            await until(lambda: first.loud_frames > 0, timeout=10)              # sound 1 is heard

            # A typed command with a fake Agent Broker: the content items in the order of their seq.
            before = first.loud_frames
            assert await first.call(messages.TYPED, {"request": "r1", "text": "run the tests"}) == {"request": "r1"}
            await until(lambda: any(i.get("text") == "reply to run the tests" for i in first.content), timeout=10)
            await until(lambda: first.types()[-1] == "state" and first.content and sorted(
                first.content, key=lambda i: int(str(i["seq"])))[-1].get("state") == "Listening", timeout=15)
            ordered = sorted(first.content, key=lambda item: int(str(item["seq"])))
            assert [item["seq"] for item in ordered] == list(range(1, len(ordered) + 1))
            assert first.content == ordered                                     # the text streams kept the order
            assert {item["load"] for item in ordered} == {load}
            kinds = [(i.get("kind"), i.get("result")) for i in ordered if i["type"] in ("entry", "delivery")]
            assert kinds == [("typed", None), (None, "accepted"), ("reply", None)]
            assert first.loud_frames > before + 10                              # the speech of the reply is heard
            with pytest.raises(rtc.RpcError) as refused:
                await first.call(messages.RUN, {"request": "c1", "command": "nothing"})
            assert refused.value.code == messages.UNKNOWN_COMMAND

            # A hold: the reply of a command is in the chat at once; it is not heard, also not after the hold.
            await asyncio.sleep(1.0)                                            # sound 1 ended
            quiet, shown = first.loud_frames, len(first.content)
            assert await first.call(messages.HOLD, {"active": True}) == {"request": None}
            assert await first.call(messages.TYPED, {"request": "r2", "text": "wait"}) == {"request": "r2"}
            await until(lambda: any(i.get("text") == "reply to wait" for i in first.content), timeout=10)
            await asyncio.sleep(2.0)
            assert first.loud_frames == quiet                                   # no speech and no sound
            held = [i for i in first.content[shown:] if i["type"] == "state"]
            assert held and all(i["hold"] is True and i["state"] != "Speaking" for i in held)
            assert await first.call(messages.HOLD, {"active": False}) == {"request": None}
            await asyncio.sleep(2.0)
            assert first.loud_frames == quiet
            reply = next(i["id"] for i in first.content if i.get("text") == "reply to wait")
            assert await first.call(messages.REPLAY, {"entry": reply, "active": True}) == {"request": None}
            await until(lambda: first.loud_frames > quiet + 10, timeout=10)     # the replay is heard
            await until(lambda: [(i["state"], i["hold"]) for i in first.content if i["type"] == "state"][-1] == (
                "Listening", False), timeout=15)
            with pytest.raises(rtc.RpcError) as refused:
                await first.call(messages.HOLD, {"active": "yes"})
            assert refused.value.code == messages.BAD_REQUEST

            # The audio of the app comes to livekit_bot as 16 kHz mono; a mute is a state item.
            connection = bot.connection_of(user=OWNER)
            heard: list[int] = []
            given = connection.audio
            connection.audio = lambda identity, pcm: (heard.append(len(pcm)), given(identity, pcm))[1]   # type: ignore
            source = rtc.AudioSource(48000, 1)
            microphone = rtc.LocalAudioTrack.create_audio_track("microphone", source)
            await first.room.local_participant.publish_track(
                microphone, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
            pcm = tone(rate=48000, seconds=1.0)
            for start in range(0, len(pcm.data), 960):
                chunk = pcm.data[start:start + 960]
                await source.capture_frame(rtc.AudioFrame(data=chunk, sample_rate=48000, num_channels=1,
                                                          samples_per_channel=len(chunk) // 2))
            await until(lambda: len(heard) > 20, timeout=10)
            assert set(heard) == {320}                                          # frames of 10 ms at 16 kHz
            microphone.mute()
            await until(lambda: any(i.get("muted") is True for i in first.content), timeout=10)

            # A join with the same identity ends the earlier participant; the new connection gets the start items.
            await second.join()
            await until(lambda: first.disconnected != [], timeout=10)
            await asyncio.sleep(0.5)
            assert (await second.call(messages.HELLO, {"protocol": 1}))["conversation"] == f"livekit/{OWNER}"
            await until(lambda: "history_end" in second.types(), timeout=10)
            entries = [(i["kind"], i["history"]) for i in second.content if i["type"] == "entry"]
            assert entries == [("typed", True), ("reply", True)] * 2 and min(int(str(i["seq"])) for i in second.content) == 1

            # A restart of the server: livekit_bot joins the room again, with no limit of the tries.
            conversation = connection.conversation
            assert conversation is not None
            agent_session = conversation.agents.session_id
            await second.leave()            # its SDK would join again after the restart, with the same identity
            server.stop()
            stopped = time.monotonic()
            await until(lambda: not bot.rooms.joined(user=OWNER), timeout=30)
            assert (await third.login())[0] == 503                              # a login in the outage
            await asyncio.sleep(max(0.0, OUTAGE_S - (time.monotonic() - stopped)))
            assert not bot.rooms.joined(user=OWNER) and bot.rooms.users() == [OWNER]
            await server.start()
            started = time.monotonic()
            await until(lambda: bot.rooms.joined(user=OWNER), timeout=30)
            assert time.monotonic() - started < 2.0 + 3.0                       # within LIVEKIT_REJOIN of the test
            await third.join()
            assert (await third.call(messages.HELLO, {"protocol": 1}))["user"] == OWNER
            await until(lambda: "history_end" in third.types(), timeout=15)
            await until(lambda: third.loud_frames > 0, timeout=15)
            assert connection.conversation is conversation and conversation.agents.session_id == agent_session
        finally:
            for app in (first, second, third):
                await app.leave()
            await bot.stop()
            await running
            await rig.close()
            server.stop()

    asyncio.run(scenario())


class RateVoices(ToneVoices):
    """The text ``<rate> <seconds>`` gives a tone with this rate and length."""

    def _made(self, text: str) -> Pcm:
        words = text.split("|")[-1].rstrip(".").split()
        self.made.append(text)
        return tone(rate=int(words[0]), seconds=float(words[1]) / 10) if words[0].isdigit() else tone(22050, 0.5)


class SlowSignalling:
    """A proxy between livekit_bot and the signalling of the server. It delays what the server sends. The media and
    the data do not use it: an RPC call of an app overtakes the events of the room, as with a slow path."""

    def __init__(self, delay_s: float):
        self.delay_s = delay_s
        self._tasks: set[asyncio.Task[None]] = set()
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", PROXY_PORT)

    async def _copy(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, delay_s: float) -> None:
        loop = asyncio.get_running_loop()
        while data := await reader.read(65536):
            loop.call_later(delay_s, writer.write, data)
        loop.call_later(delay_s, writer.close)

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        from_server, to_server = await asyncio.open_connection("127.0.0.1", SIGNAL_PORT)
        for work in (self._copy(reader, to_server, 0.0), self._copy(from_server, writer, self.delay_s)):
            self._tasks.add(asyncio.ensure_future(work))

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._server is not None:
            self._server.close()


@asynccontextmanager
async def running_bot(tmp_path: Path, store: CredentialStore, voices: VoiceSynthesizer,
                      url: str = URL) -> AsyncIterator[LivekitBot]:
    """A LiveKit server and livekit_bot with the SDK. ``url``: the signalling for livekit_bot."""
    server = Server(folder=tmp_path)
    await server.start()
    rig = await make_rig(tmp_path=tmp_path, store=store, script=reply_script, load=load_with_bot, changes={
        "livekit.url": url, "livekit.public_url": URL, "login.port": LOGIN_PORT,
        "livekit.api_key": {"system": "Example LiveKit 01", "key": "api_key"},
        "livekit.api_secret": {"system": "Example LiveKit 01", "key": "api_secret"}})
    logs.add_handler(logging.StreamHandler(sys.stderr))
    rig.client.voices = voices
    rig.client.sounds = {number: tone(rate=48000, seconds=0.2) for number in (1, 2, 3)}
    bot = LivekitBot(rig.client, CREDENTIALS, store, users=FakeUsers({OWNER: ("password-1", True)}))
    running = asyncio.get_running_loop().create_task(bot.run())
    await asyncio.sleep(0.3)
    try:
        yield bot
    finally:
        await bot.stop()
        await running
        await rig.close()
        server.stop()


async def heard_s(app: App, conversation: Conversation, text: str) -> float:
    """Speak a text. Return the length of the loud audio that the app got."""
    before = app.loud_frames
    await conversation.feedback.say(text, "en")
    await asyncio.sleep(0.5)
    return (app.loud_frames - before) / 100          # frames of 10 ms


@pytest.mark.skipif(not SERVER, reason="GUSTAW_VOICE_CODE_LIVEKIT_SERVER gives no server binary")
def test_speech_of_each_sample_rate_arrives_in_its_length(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> None:
        voices = RateVoices()
        voices.load({}, {"en": {"en": "voice_en"}})
        async with running_bot(tmp_path=tmp_path, store=store, voices=voices) as bot:
            app = App()
            await app.join()
            await app.call(messages.HELLO, {"protocol": 1, "speech_side": "service"})
            conversation = bot.connection_of(user=OWNER).conversation
            assert conversation is not None
            await until(lambda: app.loud_frames > 10, timeout=10)               # sound 1
            await asyncio.sleep(0.5)
            for rate in (22050, 16000, 24000, 48000):                           # outputs of one connection
                length = await heard_s(app, conversation, f"{rate} 20.")
                assert 1.8 <= length <= 2.2, (rate, length)
            length = await heard_s(app, conversation, "22050 10. 16000 10. 24000 10.")      # one output
            assert 2.7 <= length <= 3.3, length
            await app.leave()

    asyncio.run(scenario())


@pytest.mark.skipif(not SERVER, reason="GUSTAW_VOICE_CODE_LIVEKIT_SERVER gives no server binary")
def test_an_app_that_replaces_another_one_and_sends_hello_at_once(tmp_path: Path, store: CredentialStore) -> None:
    """The Hello comes before the server tells the leave of the earlier app and the join of the new one."""
    async def scenario() -> None:
        voices = RateVoices()
        voices.load({}, {"en": {"en": "voice_en"}})
        signalling = SlowSignalling(delay_s=0.3)
        await signalling.start()
        async with running_bot(tmp_path=tmp_path, store=store, voices=voices,
                               url=f"ws://127.0.0.1:{PROXY_PORT}") as bot:
            apps = [App()]
            await apps[0].join()
            await apps[0].call(messages.HELLO, {"protocol": 1, "speech_side": "service"})
            await until(lambda: apps[0].loud_frames > 10, timeout=10)
            connection = bot.connection_of(user=OWNER)
            conversation = connection.conversation
            assert conversation is not None
            for number, side in enumerate(("app", "service", "service", "app"), 1):
                speech: asyncio.Future[None] | None = None
                if connection._side is SpeechSide.SERVICE:
                    speech = asyncio.ensure_future(conversation.feedback.say("22050 80.", "en"))
                    await asyncio.sleep(1.5)                                    # it plays
                app = App()
                apps.append(app)
                await app.join()
                load = (await app.call(messages.HELLO, {"protocol": 1, "speech_side": side}))["load"]
                if speech is not None:
                    await asyncio.wait_for(speech, 2)                           # the output of the earlier app ended
                await app.call(messages.TYPED, {"request": "r1", "text": f"command {number}"})
                await until(lambda: any(i.get("text") == f"reply to command {number}" for i in app.content), timeout=15)
                assert app.types().count("catalog") == app.types().count("history_end") == 1
                content = sorted(app.content, key=lambda item: int(str(item["seq"])))
                assert [item["seq"] for item in content] == list(range(1, len(content) + 1))
                assert {item["load"] for item in app.content} == {load}
                if side == "service":
                    await until(lambda: app.loud_frames > 40, timeout=15)       # the reply is heard
                else:
                    await until(lambda: any(i["type"] == "speech" for i in app.speech), timeout=15)
                assert conversation.connected and connection.present
            await asyncio.sleep(11.0)                                           # longer than JOIN_EVENT_WAIT
            assert conversation.connected
            assert await apps[-1].call(messages.TYPED, {"request": "r2", "text": "still here"}) == {"request": "r2"}
            for app in apps:
                await app.leave()
        signalling.close()

    asyncio.run(scenario())


@pytest.mark.target_models
@pytest.mark.skipif(not SERVER or not VOICE_MODEL, reason="no server binary or no voice model")
def test_a_real_voice_is_heard_in_the_room(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> None:
        from gustaw_voice_code_voice_client.engines import PiperVoices

        voices = PiperVoices(threads=2)
        voices.load({"voice_en": Path(VOICE_MODEL)}, {"en": {"en": "voice_en"}})
        text = "The tests are green. The branch is pushed, and the pull request is open."
        made = [voices.speak(text=sentence, language="en") for sentence in text.split(". ")]
        expected = sum(len(pcm.data) / 2 / pcm.rate for pcm in made)
        async with running_bot(tmp_path=tmp_path, store=store, voices=voices) as bot:
            app = App()
            await app.join()
            await app.call(messages.HELLO, {"protocol": 1, "speech_side": "service"})
            conversation = bot.connection_of(user=OWNER).conversation
            assert conversation is not None
            await until(lambda: app.loud_frames > 10, timeout=10)
            await asyncio.sleep(0.5)
            started = time.monotonic()
            length = await heard_s(app, conversation, text)
            print(f"rate {made[0].rate}, made {expected:.2f} s, loud {length:.2f} s")
            assert time.monotonic() - started > expected * 0.9                  # the end of the playback is not early
            assert length > expected * 0.4                                      # speech has silent parts
            await app.leave()

    asyncio.run(scenario())
