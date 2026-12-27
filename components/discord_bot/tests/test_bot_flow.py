"""The Discord front end without Discord and without models: fakes for the models, the fake Agent Broker.

The flow of the voice client itself is in the tests of voice_client (test_client_flow.py).
These tests need Pycord and the audio libraries: only the image has them. run.sh qas of process runs them.
"""
import asyncio
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.voice
pytest.importorskip("discord")
pytest.importorskip("soxr")

from broker_fake import ScriptedBroker  # noqa: E402
from gustav_agent_broker_client import LogEvent, LogLevel, SessionState  # noqa: E402
from maya_creds import CredentialStore  # noqa: E402
from secrets_rig import CREDENTIALS  # noqa: E402
from gustav_voice_code_discord_bot import bot as bot_module  # noqa: E402
from gustav_voice_code_discord_bot import settings as bot_settings  # noqa: E402
from gustav_voice_code_discord_bot.frontend import DiscordFrontEnd, DiscordStart  # noqa: E402
from gustav_voice_code_voice_client import client as client_module  # noqa: E402
from gustav_voice_code_voice_client import logs, settings, sounds  # noqa: E402
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue  # noqa: E402
from gustav_voice_code_voice_client.multilingual import Span  # noqa: E402
from gustav_voice_code_voice_client.outputs import TEXT_MODE, VOICE_MODE, Output, OutputKind  # noqa: E402
from gustav_voice_code_voice_client.pcm import Pcm  # noqa: E402
from gustav_voice_code_voice_client.segmenter import Utterance  # noqa: E402
from gustav_voice_code_voice_client.speech import Speech  # noqa: E402
from gustav_voice_code_voice_client.transcriber import Transcript  # noqa: E402

RIG_STORE: list[CredentialStore] = []


@pytest.fixture(autouse=True)
def rig_store(store: CredentialStore) -> None:
    """The credential store of the test process, for ``make``."""
    RIG_STORE[:] = [store]


VOICE_CHANNEL = 222
TEXT_CHANNEL = 555


class FakeVoices:
    def __init__(self) -> None:
        self.loaded: set[str] = {"en", "pl"}

    def load(self, models: Mapping[str, Path], roles: Mapping[str, Mapping[str, str]]) -> None:
        pass

    def languages(self) -> set[str]:
        return set(self.loaded)

    def part_languages(self, language: str) -> set[str]:
        return set(self.loaded)

    def speak(self, text: str, language: str) -> Speech:
        return Speech(pcm=Pcm(f"{language}|{text}".encode(), 22050))

    def speak_phonemes(self, spans: Sequence[Span], language: str) -> Speech:
        return self.speak("".join(s.text for s in spans), language)

    def speak_span(self, span: Span, language: str) -> Speech:
        return self.speak(span.text, language)


class FakeWords:
    """Word frequencies of the test: each word is unknown, so each sentence has one language."""

    def load(self) -> None:
        pass

    def zipf(self, word: str, language: str) -> float:
        return 0.0


class FakeTranscriber:
    def load(self) -> None:
        pass

    async def transcribe(self, pcm16k: bytes, prompt: str) -> Transcript:
        return Transcript("git push the branch", "en")

    async def close(self) -> None:
        pass


class RigBot(bot_module.VoiceBot):
    """The bot with the fakes of the test."""

    posted: list[str]                 # the text that the bot writes into the text channel
    spoken: list[str]


def script(command_id: str, text: str, mode: str) -> list[tuple[str, JsonObject]]:
    return [("reply", {"command_id": command_id, "message": f"reply to {text}", "language": "en"})]


async def make(tmp_path: Path, **changes: JsonValue) -> tuple[RigBot, ScriptedBroker]:
    logs.setup({}, None, settings.COMPONENTS)
    server = ScriptedBroker(script=script)
    await server.start()
    settings.STATE_FILE = tmp_path / "state" / "agents.json"     # not the state file of the machine
    settings.LANGUAGES_FILE = tmp_path / "languages.yaml"        # not the language settings of the machine
    settings.RECORDINGS_DIR = tmp_path / "recordings"            # not the recordings of the machine
    settings.LEGACY_RECORDINGS_DIR = tmp_path / "sessions"
    settings.HISTORY_FILE = tmp_path / "state" / "history.sqlite"
    conf = bot_settings.load(local_path=tmp_path / "local.yaml")
    conf.set("server.url", server.url)
    conf.set("discord.voice_channel_id", VOICE_CHANNEL)
    conf.set("discord.text_channel_id", TEXT_CHANNEL)
    conf.set("discord.allowed_user_ids", ["7"])
    conf.set("discord.user", "user-1")
    conf.set("outputs.voice.gap_s", 0)          # the tests do not wait for the gap
    conf.set("agents.kits", [])                 # no kit command
    for key, value in changes.items():
        conf.set(key.replace("__", "."), value)
    client = client_module.VoiceClient(conf, CREDENTIALS, RIG_STORE[0], bot_settings.applies_at_restart,
                                       check=bot_settings.check)
    bot = RigBot(client, CREDENTIALS, RIG_STORE[0])
    bot.spoken = []
    names = {sounds.listen_sound().data: "<listen>", sounds.work_sound().data: "<work>"}

    async def play(parts: AsyncIterator[Pcm]) -> None:
        async for pcm in parts:
            bot.spoken.append(pcm.data.decode() if pcm.data[:3] in (b"en|", b"pl|") else names[pcm.data])
            await asyncio.sleep(0.005)

    setattr(bot, "play", play)
    bot.posted = []

    async def post(text: str, **kwargs: object) -> None:
        bot.posted.append(text)

    chat = SimpleNamespace(id=TEXT_CHANNEL, send=post)
    setattr(bot, "bot", SimpleNamespace(user=SimpleNamespace(id=999), guilds=[], get_channel={TEXT_CHANNEL: chat}.get))
    client.voices = FakeVoices()
    client.words = FakeWords()
    client.transcriber = FakeTranscriber()
    await client.start()
    await bot.voice.start()
    bot.voice.start_connection()                # the bot of the test is in the voice channel
    await bot.voice.agents.wait_state(lambda s: s is not None, 5)
    return bot, server


async def finish(bot: RigBot, server: ScriptedBroker) -> None:
    for task in bot._tasks:
        task.cancel()
    await bot.client.close()
    await server.stop()


async def wait_listening(bot: RigBot, timeout: float = 5.0) -> None:
    voice = bot.voice
    for _ in range(int(timeout / 0.01)):
        if voice.state == client_module.LISTENING and voice._jobs.empty() and not voice._pipeline_busy:
            await asyncio.sleep(0.05)
            if voice.state == client_module.LISTENING:
                return
        await asyncio.sleep(0.01)
    raise AssertionError(f"state {voice.state}")


def test_end_of_an_utterance_plays_sound_2_and_gives_it_to_the_voice_client(tmp_path: Path) -> None:
    async def scenario() -> tuple[list[str], list[str]]:
        bot, server = await make(tmp_path)
        try:
            bot._end("7", Utterance(b"\x00" * 32000, 1000, "pause"))
            await wait_listening(bot)
            return bot.spoken, [str(c["text"]) for c in server.commands]
        finally:
            await finish(bot, server)

    spoken, commands = asyncio.run(scenario())
    assert commands == ["git push the branch"]
    assert spoken[0] == "<work>" and spoken[-1] == "<listen>"      # sound 2 first, sound 1 last
    assert "en|reply to git push the branch" in spoken


def test_typed_command_waits_with_an_hourglass_while_the_agent_is_busy(tmp_path: Path) -> None:
    """a typed command waits in the queue while the agent works, then goes out."""
    async def scenario() -> tuple[list[JsonObject], list[tuple[str, str, str]], list[str], list[str]]:
        bot, server = await make(tmp_path)
        try:
            reactions: list[tuple[str, str, str]] = []

            def message(text: str, user: int = 7, channel: int = TEXT_CHANNEL) -> SimpleNamespace:
                async def add_reaction(emoji: str) -> None:
                    reactions.append((text, "+", emoji))

                async def remove_reaction(emoji: str, member: object) -> None:
                    reactions.append((text, "-", emoji))
                return SimpleNamespace(id=hash(text), author=SimpleNamespace(bot=False, id=user),
                                       add_reaction=add_reaction, remove_reaction=remove_reaction,
                                       channel=SimpleNamespace(id=channel), content=text)

            await bot._on_message(message("run the tests", user=99))   # not allowed
            await bot._on_message(message("in the voice chat", channel=VOICE_CHANNEL))
            await bot._on_message(message("run the tests"))
            await bot.voice.agents.wait_state(lambda s: s == SessionState.WORKING, 5)
            await bot._on_message(message("while working"))   # waits in the queue
            await asyncio.wait_for(asyncio.gather(*bot._tasks), 5)
            await wait_listening(bot)
            return server.commands, reactions, bot.posted, bot.spoken
        finally:
            await finish(bot, server)

    commands, reactions, posted, spoken = asyncio.run(scenario())
    assert [(c["text"], c["mode"]) for c in commands] == [("run the tests", "text"), ("while working", "text")]
    thumbs, hourglass = bot_module.THUMBS_UP, bot_module.HOURGLASS
    assert ("while working", "+", hourglass) in reactions and ("while working", "-", hourglass) in reactions
    assert reactions.index(("while working", "-", hourglass)) < reactions.index(("while working", "+", thumbs))
    assert ("run the tests", "+", thumbs) in reactions and len(reactions) == 4
    assert posted == ["reply to run the tests", "reply to while working"]   # also without a voice connection


def test_the_bot_has_one_conversation_of_its_user_for_each_allowed_discord_user(tmp_path: Path) -> None:
    async def scenario() -> None:
        bot, server = await make(tmp_path, discord__allowed_user_ids=["7", "8"])
        try:
            def message(text: str, user: int) -> SimpleNamespace:
                async def react(emoji: str, member: object = None) -> None:
                    pass
                return SimpleNamespace(id=hash(text), author=SimpleNamespace(bot=False, id=user), add_reaction=react,
                                       remove_reaction=react, channel=SimpleNamespace(id=TEXT_CHANNEL), content=text)

            voice = bot.voice
            assert bot.client.conversations() == [voice]             # one conversation, opened at the start
            assert (voice.key, voice.user, voice.front_end) == ("discord/user-1", "user-1", "discord")
            assert voice.history is None and "history" not in voice.outputs.ids      # no history store
            assert voice.administrator
            await bot._on_message(message("from the first user", user=7))
            await asyncio.wait_for(asyncio.gather(*bot._tasks), 5)
            await wait_listening(bot)
            bot._end("8", Utterance(b"\x00" * 32000, 1000, "pause"))      # speech of the second allowed user
            await wait_listening(bot)
            await bot._on_message(message("from a stranger", user=99))
            await asyncio.sleep(0.1)
            assert [(c["text"], c["mode"]) for c in server.commands] == [("from the first user", "text"),
                                                                         ("git push the branch", "voice")]
            assert bot.client.conversations() == [voice] and len(voice.segmenters()) <= 2
            assert await bot.client.history.last(conversation=voice.key, count=10) == []    # no entry is stored
            assert "en|reply to from the first user" in bot.spoken and "en|reply to git push the branch" in bot.spoken
        finally:
            await finish(bot, server)

    asyncio.run(scenario())


def test_long_replies_are_split_and_the_text_channel_takes_replies_and_notices(tmp_path: Path) -> None:
    async def scenario() -> tuple[list[str], list[bool]]:
        bot, server = await make(tmp_path)
        try:
            text = bot.text_output
            deliver = await text.prepare(Output(OutputKind.REPLY, "\n".join(["x" * 900] * 5)))
            await deliver()
            kinds = [text.accepts(Output(kind, "a text", mode=VOICE_MODE)) for kind in OutputKind] + [
                text.accepts(Output(OutputKind.REPLY, " ")),
                text.accepts(Output(OutputKind.INPUT, "a typed command", mode=TEXT_MODE))]
            spoken = await text.prepare(Output(OutputKind.INPUT, "run the tests", mode=VOICE_MODE))
            await spoken()
            return bot.posted, kinds
        finally:
            await finish(bot, server)

    posted, kinds = asyncio.run(scenario())
    assert [len(p) for p in posted[:3]] == [1801, 1801, 900]
    assert posted[3] == "> run the tests"              # a spoken command is a quote block
    # reply, notice, message, cue, sound, spoken input, kit_reply, an empty reply, typed input
    assert kinds == [True, True, False, False, False, True, True, False, False]


def test_audio_conversion() -> None:
    import numpy as np

    from gustav_voice_code_discord_bot import audio

    t = np.arange(48000) / 48000
    tone = (np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16)
    stereo = np.repeat(tone, 2).tobytes()
    mixer = audio.Downmixer()
    out = b"".join(mixer.feed(stereo[i:i + 3840]) for i in range(0, len(stereo), 3840)) + mixer.flush()
    assert abs(len(out) // 2 - 16000) < 100
    upmixer = audio.Upmixer()
    half = Pcm(np.zeros(11025, dtype=np.int16).tobytes(), 22050)
    pcm = upmixer.feed(half) + upmixer.feed(half) + upmixer.flush()       # two parts of 0.5 s: one stream
    assert abs(len(pcm) - 48000 * 4) <= 4 * 10
    for sound in (sounds.listen_sound(), sounds.work_sound()):
        assert len(audio.Upmixer().feed(sound)) == len(sound.data) * 2       # 48 kHz: no resampling, stereo
    assert audio.Upmixer().feed(Pcm(b"", 22050)) == b""


def test_stream_source_gives_frames_silence_while_it_waits_and_the_padded_rest_at_the_end() -> None:
    from gustav_voice_code_discord_bot.capture import StreamSource

    source = StreamSource()
    source.write(b"\x01" * 5000)
    assert source.read() == b"\x01" * 3840
    assert source.read() == b"\x00" * 3840 and source.underruns == 1      # 1160 bytes wait for more
    source.write(b"\x02" * 3000)
    assert source.read() == b"\x01" * 1160 + b"\x02" * 2680
    source.close()
    assert source.read() == b"\x02" * 320 + b"\x00" * 3520
    assert source.read() == b"" and source.underruns == 1


class FakeVoiceChannel:
    def __init__(self, users: list[int], bots: Sequence[int] = ()) -> None:
        self.id = VOICE_CHANNEL
        self.name = "voice-code"
        self.voice_states = {u: object() for u in [*users, *bots]}
        bot_ids = set(bots)
        self.guild = SimpleNamespace(get_member=lambda uid: SimpleNamespace(bot=uid in bot_ids))


def test_voice_presence_joins_for_allowed_users_and_leaves_when_empty(tmp_path: Path) -> None:
    async def scenario() -> list[str]:
        bot, server = await make(tmp_path)
        actions: list[str] = []

        class FakeVc:
            def is_connected(self) -> bool:
                return True

        async def join(channel: FakeVoiceChannel) -> bool:
            actions.append("join")
            setattr(bot, "_vc", FakeVc())
            return True

        async def leave(reason: str) -> None:
            actions.append("leave")
            bot._vc = None

        setattr(bot, "_join_voice", join)
        setattr(bot, "_leave_voice", leave)
        setattr(bot, "bot", SimpleNamespace(user=SimpleNamespace(id=999)))
        try:
            for channel in (FakeVoiceChannel([], bots=[999]),        # nobody: stay out
                            FakeVoiceChannel([8]),                   # user not allowed: stay out
                            FakeVoiceChannel([7]),                   # allowed user: join
                            FakeVoiceChannel([7, 8], bots=[999]),    # still users: stay
                            FakeVoiceChannel([8], bots=[999]),       # a user is left: stay
                            FakeVoiceChannel([], bots=[999, 5])):    # only bots: leave
                await bot._voice_presence(channel)
            bot.conf.set("discord.allowed_user_ids", ["*"], save=False)
            await bot._voice_presence(FakeVoiceChannel([8]))   # wildcard: join
            return actions
        finally:
            await finish(bot, server)

    assert asyncio.run(scenario()) == ["join", "leave", "join"]


def test_restart_sends_the_reply_then_ends_with_exit_code_3(tmp_path: Path) -> None:
    async def scenario() -> tuple[list[tuple[str, str | None]], int]:
        bot, server = await make(tmp_path)
        bot.conf.set("discord.command_channel_id", 333, save=False)
        events: list[tuple[str, str | None]] = []

        async def send(text: str, **kwargs: object) -> None:
            events.append(("sent", text.splitlines()[0]))

        async def close() -> None:
            events.append(("closed", None))

        async def start(token: str) -> None:
            await asyncio.sleep(0)
            raise RuntimeError("Session is closed")

        setattr(bot, "bot", SimpleNamespace(close=close, start=start, user=None))
        msg = SimpleNamespace(author=SimpleNamespace(bot=False, id=7), channel=SimpleNamespace(id=333, send=send),
                              content="5")
        try:
            await bot._on_message(msg)
            code = await bot.run()
            return events, code
        finally:
            await bot.client.close()
            await server.stop()

    events, code = asyncio.run(scenario())
    assert events == [("sent", "The bot restarts."), ("closed", None)]
    assert code == 3


def test_the_bot_opens_its_conversation_when_the_front_end_runs(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> tuple[list[str], list[str], int]:
        settings.STATE_FILE = tmp_path / "state" / "agents.json"
        settings.LANGUAGES_FILE = tmp_path / "languages.yaml"
        settings.RECORDINGS_DIR = tmp_path / "recordings"
        settings.LEGACY_RECORDINGS_DIR = tmp_path / "sessions"
        settings.HISTORY_FILE = tmp_path / "state" / "history.sqlite"
        conf = bot_settings.load(local_path=tmp_path / "local.yaml")
        conf.set("discord.user", "user-1")
        client = client_module.VoiceClient(conf=conf, creds=CREDENTIALS, store=RIG_STORE[0],
                                           at_restart=bot_settings.applies_at_restart, check=bot_settings.check)
        front = DiscordStart().open(client=client, creds=CREDENTIALS, store=RIG_STORE[0], alone=True)
        assert isinstance(front, DiscordFrontEnd)
        logs.remove_handler(handler=front.channel_log)
        before = [conversation.key for conversation in client.conversations()]
        handlers: list[logging.Handler] = []

        async def run(bot: bot_module.VoiceBot) -> int:
            handlers.append(bot.channel_log)
            return 3

        monkeypatch.setattr(bot_module.VoiceBot, "run", run)
        try:
            code = await front.run()
        finally:
            await client.close()
        assert handlers == [front.channel_log]               # the bot sends the lines that waited from the start
        return before, [conversation.key for conversation in client.conversations()], code

    logs.setup({}, None, settings.COMPONENTS)
    before, after, code = asyncio.run(scenario())
    assert before == [] and after == ["discord/user-1"] and code == 3


def test_log_lines_go_to_the_log_channel_only(tmp_path: Path) -> None:
    async def scenario() -> dict[int, list[str]]:
        bot, server = await make(tmp_path, discord__log_channel_id=444)
        sent: dict[int, list[str]] = {444: [], VOICE_CHANNEL: [], TEXT_CHANNEL: []}

        def channel(cid: int) -> SimpleNamespace:
            async def send(text: str, **kwargs: object) -> None:
                sent[cid].append(text)
            return SimpleNamespace(id=cid, send=send, voice_states={}, name=str(cid),
                                   guild=SimpleNamespace(get_member=lambda uid: None))

        channels = {444: channel(444), VOICE_CHANNEL: channel(VOICE_CHANNEL), TEXT_CHANNEL: channel(TEXT_CHANNEL)}
        setattr(bot, "bot", SimpleNamespace(user="Voice Code#1", guilds=[], get_channel=channels.get))

        async def no_start() -> None:
            return None

        setattr(bot.voice, "start", no_start)
        logs.add_handler(bot.channel_log, by_level=True)
        try:
            await bot._on_ready()
            logs.get("watchdog").info("a line for the log channel")
            await bot.channel_log.flush_once()
            return sent
        finally:
            logs.remove_handler(bot.channel_log)
            await bot.channel_log.close_async()
            await finish(bot, server)

    sent = asyncio.run(scenario())
    assert sent[VOICE_CHANNEL] == [] and sent[TEXT_CHANNEL] == []
    assert any("a line for the log channel" in m for m in sent[444])


class _Collector(logging.Handler):
    def __init__(self, records: list[logging.LogRecord]) -> None:
        super().__init__()
        self.records = records

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_agent_log_lines_go_to_the_log_channel_with_the_name_of_the_agent(tmp_path: Path) -> None:
    async def scenario() -> tuple[list[str], list[logging.LogRecord]]:
        bot, server = await make(tmp_path)
        records: list[logging.LogRecord] = []
        root = logging.getLogger(logs.ROOT)
        handler = _Collector(records)
        root.addHandler(handler)
        try:
            bot.on_agent_log(LogEvent("claude", "watchdog", LogLevel.WARNING, "t", "slow"))
            bot.on_agent_log(LogEvent("opencode", "api", LogLevel.ERROR, "t", "it failed"))
            return [f"{entry.component} {entry.text}" for entry in bot.channel_log._entries], records
        finally:
            root.removeHandler(handler)
            await finish(bot, server)

    lines, records = asyncio.run(scenario())
    assert lines == ["claude watchdog: slow", "opencode api: it failed"]
    assert not any(r.name == "voice_code.server" for r in records)


def _segmenter_records(frames: list[bytes], min_ms: int) -> list[logging.LogRecord]:
    from gustav_voice_code_voice_client.segmenter import Segmenter

    records: list[logging.LogRecord] = []
    handler = _Collector(records)
    logger = logging.getLogger("voice_code.segmenter")
    old = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        seg = Segmenter(lambda f: f[0] == 1, silence_timeout_ms=200, post_speech_ms=150,
                        min_utterance_ms=min_ms, max_utterance_ms=90000)
        t = 0.0
        for frame in frames:
            seg.feed(frame, t)
            t += 0.032
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old)
    return records


def test_noise_and_end_of_utterance_are_debug() -> None:
    speech, silence = b"\x01" * 1024, b"\x00" * 1024
    noise = _segmenter_records([speech] * 5 + [silence] * 20, 500)
    ends = _segmenter_records([speech] * 20 + [silence] * 20, 100)
    assert any("Noise discarded" in r.getMessage() for r in noise)
    assert any("End of utterance" in r.getMessage() for r in ends)
    assert all(r.levelno == logging.DEBUG for r in noise + ends)
