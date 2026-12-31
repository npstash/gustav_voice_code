"""The Discord front end without Discord and without models: fakes for the models, the fake Agent Broker.

The flow of the voice client itself is in the tests of voice_client (test_client_flow.py).
These tests need Pycord and the audio libraries: only the image has them. run.sh qas of process runs them.
"""
import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.voice
pytest.importorskip("discord")
pytest.importorskip("soxr")

from gustav_agent_broker_client import LogEvent, LogLevel, SessionState  # noqa: E402
from maya_creds import CredentialStore  # noqa: E402
from postgres_server import PostgresServer  # noqa: E402
from secrets_rig import CREDENTIALS  # noqa: E402
from voice_rig import Rig, make_rig, until, wait_listening  # noqa: E402

from gustav_voice_code_discord_bot import bot as bot_module  # noqa: E402
from gustav_voice_code_discord_bot import settings as bot_settings  # noqa: E402
from gustav_voice_code_discord_bot.frontend import DiscordFrontEnd, DiscordStart  # noqa: E402
from gustav_voice_code_voice_client import logs, sounds  # noqa: E402
from gustav_voice_code_voice_client.config import ComponentConfig  # noqa: E402
from gustav_voice_code_voice_client.conversation import Conversation  # noqa: E402
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue  # noqa: E402
from gustav_voice_code_voice_client.outputs import TEXT_MODE, VOICE_MODE, Output, OutputKind  # noqa: E402
from gustav_voice_code_voice_client.pcm import Pcm  # noqa: E402
from gustav_voice_code_voice_client.segmenter import Utterance  # noqa: E402

VOICE_CHANNEL, COMMAND_CHANNEL, LOG_CHANNEL, TEXT_CHANNEL = 222, 333, 444, 555
USER = "user-1"                       # DISCORD_USER of the tests


class RigBot(bot_module.VoiceBot):
    """The bot with the fakes of the test."""

    posted: list[str]                 # the text that the bot writes into the text channel
    spoken: list[str]
    answers: list[str]                # the text that the bot writes into the command channel

    @property
    def conversation(self) -> Conversation:
        assert self.voice is not None
        return self.voice


def script(command_id: str, text: str, mode: str) -> list[tuple[str, JsonObject]]:
    return [("reply", {"command_id": command_id, "message": f"reply to {text}", "language": "en"})]


def discord_config(tmp_path: Path, changes: dict[str, JsonValue]) -> ComponentConfig:
    """The configuration of discord_bot, with the values of discord.yaml of the test."""
    local = tmp_path / "discord.yaml"
    conf = bot_settings.config(local_path=local).conf
    values: dict[str, JsonValue] = {
            "discord.guild_id": 1, "discord.voice_channel_id": VOICE_CHANNEL, "discord.text_channel_id": TEXT_CHANNEL,
            "discord.command_channel_id": COMMAND_CHANNEL, "discord.log_channel_id": LOG_CHANNEL,
            "discord.allowed_user_ids": ["7"], "discord.user": USER,
            "discord.bot_token": {
                "system": "Example Discord 01", "key": "token", "env": "GUSTAV_VOICE_CODE_DISCORD_BOT_TOKEN"},
            **changes}
    for key, value in values.items():
        conf.set(key, value)
    return bot_settings.config(local_path=local)


async def make_bot(rig: Rig, store: CredentialStore, config: ComponentConfig) -> RigBot:
    """The bot with fake channels. Its user did not log in yet."""
    bot = RigBot(client=rig.client, config=config, store=store, vault=CREDENTIALS.vault)
    bot.spoken, bot.posted, bot.answers = [], [], []

    async def play(parts: AsyncIterator[Pcm]) -> None:
        async for pcm in parts:
            bot.spoken.append(pcm.data.decode())
            await asyncio.sleep(0.005)

    async def post(text: str, **kwargs: object) -> None:
        bot.posted.append(text)

    setattr(bot, "play", play)
    chat = SimpleNamespace(id=TEXT_CHANNEL, send=post)
    setattr(bot, "bot", SimpleNamespace(user=SimpleNamespace(id=999), guilds=[], get_channel={TEXT_CHANNEL: chat}.get))
    return bot


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[RigBot, Rig], Awaitable[None]], *,
        account: bool = True, changes: dict[str, JsonValue] | None = None) -> None:
    """Run a scenario with the bot. ``account``: the user of the bot has an account with the Discord flag, is logged
    in and has a voice connection."""
    async def main() -> None:
        rig = await make_rig(tmp_path=tmp_path, store=store, script=script)
        bot = await make_bot(rig=rig, store=store, config=discord_config(tmp_path=tmp_path, changes=changes or {}))
        try:
            if account:
                await rig.account(username=USER, discord=True)
                await bot._logged_in()
                bot.conversation.start_connection()          # the bot of the test is in the voice channel
                await bot.conversation.agents.wait_state(lambda s: s is not None, 5)
            await scenario(bot, rig)
        finally:
            for task in bot._tasks:
                task.cancel()
            await rig.close()

    asyncio.run(main())


def message(bot: RigBot, text: str, *, user: int = 7, channel: int = TEXT_CHANNEL,
            reactions: list[tuple[str, str, str]] | None = None) -> SimpleNamespace:
    """A message of a Discord user. ``reactions`` records the reactions of the bot."""
    seen = reactions if reactions is not None else []

    async def add_reaction(emoji: str) -> None:
        seen.append((text, "+", emoji))

    async def remove_reaction(emoji: str, member: object) -> None:
        seen.append((text, "-", emoji))

    async def send(answer: str, **kwargs: object) -> None:
        bot.answers.append(answer)

    return SimpleNamespace(id=hash(text), author=SimpleNamespace(bot=False, id=user), add_reaction=add_reaction,
                           remove_reaction=remove_reaction, channel=SimpleNamespace(id=channel, send=send), content=text)


def test_end_of_an_utterance_plays_sound_2_and_gives_it_to_the_voice_client(tmp_path: Path,
                                                                            store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        bot._end("7", Utterance(b"\x00" * 32000, 1000, "pause"))
        await wait_listening(bot.conversation)
        assert [c["text"] for c in rig.broker.commands] == ["git push the branch"]
        assert bot.spoken[0] == "<work>" and bot.spoken[-1] == "<listen>"      # sound 2 first, sound 1 last
        assert "en|reply to git push the branch" in bot.spoken

    run(tmp_path, store, scenario)


def test_the_guard_of_the_discord_conversation_comes_from_the_configuration_and_a_change_applies_at_once(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        bot._end("7", Utterance(b"\x00" * 32000, 1000, "pause"))           # DISCORD_GUARD_ENABLED is off
        await wait_listening(bot.conversation)
        assert not bot.conversation.guard_enabled
        bot.conf.set(bot_settings.GUARD_ENABLED_KEY, True, save=False)
        bot._end("7", Utterance(b"\x00" * 32000, 1000, "pause"))           # no guard phrase: dropped
        await wait_listening(bot.conversation)
        assert bot.conversation.guard_enabled
        rig.transcriber.raw_text = "Agent, run the tests"
        bot._end("7", Utterance(b"\x00" * 32000, 1000, "pause"))
        await wait_listening(bot.conversation)
        assert [c["text"] for c in rig.broker.commands] == ["git push the branch", "run the tests"]

    run(tmp_path, store, scenario)


def test_typed_command_waits_with_an_hourglass_while_the_agent_is_busy(tmp_path: Path, store: CredentialStore) -> None:
    """a typed command waits in the queue while the agent works, then goes out."""
    async def scenario(bot: RigBot, rig: Rig) -> None:
        reactions: list[tuple[str, str, str]] = []
        await bot._on_message(message(bot, "run the tests", user=99, reactions=reactions))   # not allowed
        await bot._on_message(message(bot, "in the voice chat", channel=VOICE_CHANNEL, reactions=reactions))
        await bot._on_message(message(bot, "run the tests", reactions=reactions))
        await bot.conversation.agents.wait_state(lambda s: s == SessionState.WORKING, 5)
        await bot._on_message(message(bot, "while working", reactions=reactions))            # waits in the queue
        await asyncio.wait_for(asyncio.gather(*bot._tasks), 5)
        await wait_listening(bot.conversation)
        assert [(c["text"], c["mode"]) for c in rig.broker.commands] == [("run the tests", "text"),
                                                                         ("while working", "text")]
        thumbs, hourglass = bot_module.THUMBS_UP, bot_module.HOURGLASS
        assert ("while working", "+", hourglass) in reactions and ("while working", "-", hourglass) in reactions
        assert reactions.index(("while working", "-", hourglass)) < reactions.index(("while working", "+", thumbs))
        assert ("run the tests", "+", thumbs) in reactions and len(reactions) == 4
        assert bot.posted == ["reply to run the tests", "reply to while working"]   # also without a voice connection

    run(tmp_path, store, scenario)


def test_the_bot_has_one_conversation_of_its_user_for_each_allowed_discord_user(tmp_path: Path,
                                                                                store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        voice, user_id = bot.conversation, rig.user_id(USER)
        assert rig.client.conversations() == [voice]                             # one conversation
        assert (voice.key, voice.user_id, voice.front_end) == (f"discord/{user_id}", user_id, "discord")
        assert voice.history is None and "history" not in voice.outputs.ids      # no history store
        assert "settings" in [command.id for command in voice.commands.catalog()]
        await bot._on_message(message(bot, "from the first user", user=7))
        await asyncio.wait_for(asyncio.gather(*bot._tasks), 5)
        await wait_listening(voice)
        bot._end("8", Utterance(b"\x00" * 32000, 1000, "pause"))                 # speech of the second allowed user
        await wait_listening(voice)
        await bot._on_message(message(bot, "from a stranger", user=99))
        await asyncio.sleep(0.1)
        assert [(c["text"], c["mode"]) for c in rig.broker.commands] == [("from the first user", "text"),
                                                                         ("git push the branch", "voice")]
        assert rig.client.conversations() == [voice] and len(voice.segmenters()) <= 2
        assert await rig.client.history.last(front_end="discord", user_id=user_id, count=10) == []
        assert "en|reply to from the first user" in bot.spoken and "en|reply to git push the branch" in bot.spoken

    run(tmp_path, store, scenario, changes={"discord.allowed_user_ids": ["7", "8"]})


def test_without_a_valid_user_the_bot_answers_each_request_with_the_reason_and_tries_again(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        async def ask(text: str) -> None:
            await bot._on_message(message(bot, text, channel=COMMAND_CHANNEL))
            await bot._on_message(message(bot, text))
            await asyncio.wait_for(asyncio.gather(*bot._tasks), 5)

        await ask("1")
        account = await rig.account(username=USER)
        await ask("1")
        start = f"The user {USER} of the Discord front end is not available: "
        reasons = [f"{start}There is no such user.", f"{start}The account does not have the Discord flag."]
        assert bot.answers == bot.posted == reasons and rig.client.conversations() == []
        await rig.client.users.set_discord(user_id=account.user_id, discord=True)
        await ask("1")
        assert bot.answers[2].startswith("Bot:")
        await until(lambda: bot.posted[2:] == ["reply to 1"])
        voice = bot.conversation
        # The end of the session: the next request logs in again, with the same conversation.
        rig.client.users.end_sessions(user_id=account.user_id, reason="the test")
        assert not voice.has_session
        await ask("1")
        assert bot.answers[3].startswith("Bot:") and bot.voice is voice and voice.has_session
        # A deleted account, and a new one with the same username: another conversation.
        await rig.client.users.delete(user_id=account.user_id)
        await until(lambda: rig.client.users.account(user_id=account.user_id) is None)
        await ask("1")
        assert bot.answers[4] == reasons[0]
        await rig.account(username=USER, discord=True)
        await ask("1")
        assert bot.answers[5].startswith("Bot:") and bot.conversation is not voice

    run(tmp_path, store, scenario, account=False)


def test_without_the_database_a_request_gets_the_reason_and_an_open_session_goes_on(
        tmp_path: Path, store: CredentialStore, database: PostgresServer) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        await asyncio.to_thread(database.stop)
        try:
            await bot._on_message(message(bot, "still here"))
            await asyncio.wait_for(asyncio.gather(*bot._tasks), 5)
            assert [c["text"] for c in rig.broker.commands] == ["still here"]
            await wait_listening(bot.conversation)
            rig.client.users.end_sessions(user_id=rig.user_id(USER), reason="the test")
            await bot._on_message(message(bot, "1", channel=COMMAND_CHANNEL))
            assert bot.answers == [f"The user {USER} of the Discord front end is not available: "
                                   "The service is not available."]
        finally:
            await asyncio.to_thread(database.start)

    run(tmp_path, store, scenario)


def test_the_end_of_the_session_leaves_the_voice_channel_and_a_person_who_joins_gets_the_reason(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        actions: list[str] = []

        class FakeVc:
            def is_connected(self) -> bool:
                return True

            def stop_recording(self) -> None:
                actions.append("stop recording")

            async def disconnect(self, force: bool) -> None:
                actions.append("disconnect")

        async def join(channel: FakeVoiceChannel) -> bool:
            actions.append("join")
            setattr(bot, "_vc", FakeVc())
            return True

        setattr(bot, "_vc", FakeVc())
        setattr(bot, "_join_voice", join)
        await rig.client.users.set_discord(user_id=rig.user_id(USER), discord=False)
        await until(lambda: "disconnect" in actions)
        assert bot._vc is None and not bot.conversation.connected
        channel = FakeVoiceChannel([7])
        await bot._voice_presence(channel)                       # the watchdog: no login and no answer
        assert bot.posted == [] and "join" not in actions
        member, away = SimpleNamespace(bot=False, id=7), SimpleNamespace(channel=None)
        await bot._on_voice_state_update(member, away, SimpleNamespace(channel=channel))
        assert len(bot.posted) == 1 and bot.posted[0].endswith("The account does not have the Discord flag.")
        await rig.client.users.set_discord(user_id=rig.user_id(USER), discord=True)
        await bot._on_voice_state_update(member, away, SimpleNamespace(channel=channel))
        assert actions[-1] == "join" and len(bot.posted) == 1

    run(tmp_path, store, scenario)


def test_long_replies_are_split_and_the_text_channel_takes_replies_and_notices(tmp_path: Path,
                                                                               store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        text = bot.text_output
        await (await text.prepare(Output(OutputKind.REPLY, "\n".join(["x" * 900] * 5))))()
        kinds = [text.accepts(Output(kind, "a text", mode=VOICE_MODE)) for kind in OutputKind] + [
            text.accepts(Output(OutputKind.REPLY, " ")),
            text.accepts(Output(OutputKind.INPUT, "a typed command", mode=TEXT_MODE))]
        await (await text.prepare(Output(OutputKind.INPUT, "run the tests", mode=VOICE_MODE)))()
        assert [len(p) for p in bot.posted[:3]] == [1801, 1801, 900]
        assert bot.posted[3] == "> run the tests"              # a spoken command is a quote block
        # reply, notice, message, cue, sound, spoken input, kit_reply, an empty reply, typed input
        assert kinds == [True, True, False, False, False, True, True, False, False]

    run(tmp_path, store, scenario)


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


def test_voice_presence_joins_for_allowed_users_and_leaves_when_empty(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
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
        for channel in (FakeVoiceChannel([], bots=[999]),        # nobody: stay out
                        FakeVoiceChannel([8]),                   # user not allowed: stay out
                        FakeVoiceChannel([7]),                   # allowed user: join
                        FakeVoiceChannel([7, 8], bots=[999]),    # still users: stay
                        FakeVoiceChannel([8], bots=[999]),       # a user is left: stay
                        FakeVoiceChannel([], bots=[999, 5])):    # only bots: leave
            await bot._voice_presence(channel)
        bot.conf.set("discord.allowed_user_ids", ["*"], save=False)
        await bot._voice_presence(FakeVoiceChannel([8]))         # wildcard: join
        assert actions == ["join", "leave", "join"]

    run(tmp_path, store, scenario)


def test_a_stop_sends_the_log_lines_and_the_run_ends_without_an_error(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        events: list[str] = []
        closed = asyncio.Event()

        async def send(text: str) -> None:
            events.append(f"sent {text.split()[-1]}")

        async def close() -> None:
            events.append("closed")
            closed.set()

        async def start(token: str) -> None:
            await closed.wait()
            raise RuntimeError("Session is closed")              # as Pycord after close()

        setattr(bot, "bot", SimpleNamespace(close=close, start=start, user=None))
        bot.channel_log.attach(send)
        running = asyncio.get_running_loop().create_task(bot.run())
        await asyncio.sleep(0)
        bot.on_agent_log(LogEvent("claude", "watchdog", LogLevel.WARNING, "t", "last"))
        await bot.stop()
        assert await running == 0 and events == ["sent last", "closed"]

    run(tmp_path, store, scenario)


def test_the_front_end_makes_the_bot_when_it_runs(tmp_path: Path, store: CredentialStore,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        rig = await make_rig(tmp_path=tmp_path, store=store, script=script)
        front = DiscordStart().open(client=rig.client, config=discord_config(tmp_path=tmp_path, changes={}), web=None,
                                    store=store, vault=CREDENTIALS.vault)
        assert isinstance(front, DiscordFrontEnd)
        logs.remove_handler(handler=front.channel_log)
        handlers: list[logging.Handler] = []

        async def bot_run(bot: bot_module.VoiceBot) -> int:
            handlers.append(bot.channel_log)
            return 0

        monkeypatch.setattr(bot_module.VoiceBot, "run", bot_run)
        try:
            assert await front.run() == 0
        finally:
            await rig.close()
        assert handlers == [front.channel_log]               # the bot sends the lines that waited from the start

    asyncio.run(main())


def test_log_lines_go_to_the_log_channel_only(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        sent: dict[int, list[str]] = {LOG_CHANNEL: [], VOICE_CHANNEL: [], TEXT_CHANNEL: []}

        def channel(cid: int) -> SimpleNamespace:
            async def send(text: str, **kwargs: object) -> None:
                sent[cid].append(text)
            return SimpleNamespace(id=cid, send=send, voice_states={}, name=str(cid),
                                   guild=SimpleNamespace(get_member=lambda uid: None))

        channels = {cid: channel(cid) for cid in sent}
        setattr(bot, "bot", SimpleNamespace(user="Voice Code#1", guilds=[], get_channel=channels.get))
        logs.add_handler(bot.channel_log, by_level=True)
        try:
            await bot._on_ready()
            logs.get("watchdog").info("a line for the log channel")
            await bot.channel_log.flush_once()
        finally:
            logs.remove_handler(bot.channel_log)
            await bot.channel_log.close_async()
        assert sent[VOICE_CHANNEL] == [] and sent[TEXT_CHANNEL] == []
        assert any("a line for the log channel" in m for m in sent[LOG_CHANNEL])

    run(tmp_path, store, scenario)


class _Collector(logging.Handler):
    def __init__(self, records: list[logging.LogRecord]) -> None:
        super().__init__()
        self.records = records

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_agent_log_lines_go_to_the_log_channel_with_the_name_of_the_agent(tmp_path: Path,
                                                                          store: CredentialStore) -> None:
    async def scenario(bot: RigBot, rig: Rig) -> None:
        records: list[logging.LogRecord] = []
        root = logging.getLogger(logs.ROOT)
        handler = _Collector(records)
        root.addHandler(handler)
        try:
            bot.on_agent_log(LogEvent("claude", "watchdog", LogLevel.WARNING, "t", "slow"))
            bot.on_agent_log(LogEvent("opencode", "api", LogLevel.ERROR, "t", "it failed"))
        finally:
            root.removeHandler(handler)
        assert [f"{entry.component} {entry.text}" for entry in bot.channel_log._entries] == [
            "claude watchdog: slow", "opencode api: it failed"]
        assert not any(r.name == "voice_code.server" for r in records)

    run(tmp_path, store, scenario)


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
