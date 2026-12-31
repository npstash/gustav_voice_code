"""A voice client for the tests: fakes for the models, the sounds and the transcriber, and a fake front end.

The rig loads no audio library and no model. It uses the fake Agent Broker with a scripted agent.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path

from broker_fake import Script, ScriptedBroker
from maya_creds import CredentialStore
import postgres_server
from secrets_rig import CREDENTIALS

from gustav_voice_code_voice_client import logs, passwords, settings
from gustav_voice_code_voice_client.accounts import Account
from gustav_voice_code_voice_client.agent_client import AgentClient
from gustav_voice_code_voice_client.client import LISTENING, Conversation, VoiceClient
from gustav_voice_code_voice_client.config import ConfigFile
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.languages import VoicePair
from gustav_voice_code_voice_client.multilingual import Span
from gustav_voice_code_voice_client.outputs import VOICE_MODE, Delivery, Output, OutputChannel, OutputKind
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.segmenter import Utterance
from gustav_voice_code_voice_client.speech import Engines, Speech
from gustav_voice_code_voice_client.timing import SpokenWord, WordTime, word_spans
from gustav_voice_code_voice_client.transcriber import ModelText, Transcript, TranscriptionError
from gustav_voice_code_voice_client.users import UserSession

UTTERANCE = Utterance(b"\x00" * 32000, 1000, "pause")
SOUNDS = {1: Pcm(b"<listen>", 48000), 2: Pcm(b"<work>", 48000)}
USER_PASSWORD = "a-test-password-of-a-user"
SPEECH_FRAME = b"\x01"         # a frame that starts with this byte is speech for the fake detector


class FakeVoices:
    """The speech of a text is the bytes ``<language>|<text>``. Each word of the text gets WORD_MS, in order."""

    WORD_MS = 100

    def __init__(self) -> None:
        self.loaded: set[str] = set()
        self.loads = 0
        self.made: list[str] = []          # each part, in the order in which the speech worker made it
        self.pairs: list[str] = []         # the voice pair of each part
        self.delay_s = 0.0

    def load(self, models: Mapping[str, Path]) -> None:
        self.loaded |= set(models)
        self.loads += 1

    def _made(self, text: str, spoken: str) -> Speech:
        import time

        if self.delay_s:
            time.sleep(self.delay_s)
        self.made.append(text)
        words = [WordTime(start=start, end=end, start_ms=self.WORD_MS * n, end_ms=self.WORD_MS * (n + 1))
                 for n, (start, end) in enumerate(word_spans(spoken))]
        return Speech(pcm=Pcm(text.encode(), 22050), words=tuple(words))

    def speak(self, text: str, pair: VoicePair) -> Speech:
        self.pairs.append(pair.name)
        return self._made(f"{pair.language}|{text}", text)

    def speak_phonemes(self, spans: Sequence[Span], pair: VoicePair) -> Speech:
        self.pairs.append(pair.name)
        parts = "".join(f"<{s.language}:{s.text}>" if s.language != pair.language else s.text for s in spans)
        return self._made(f"{pair.language}|phonemes|{parts}", "".join(s.text for s in spans))

    def speak_span(self, span: Span, pair: VoicePair) -> Speech:
        self.pairs.append(pair.name)
        return self._made(f"{pair.language}|split|{span.language}:{span.text.strip()}", span.text.strip())


class FakeWords:
    """Word frequencies of the test: the listed words are English, the other words are unknown."""

    ENGLISH = {"github", "actions", "push"}

    def load(self) -> None:
        pass

    def zipf(self, word: str, language: str) -> float:
        return 5.0 if language == "en" and word.lower() in self.ENGLISH else 0.0


class FakeDetector:
    def is_speech(self, frame_pcm16: bytes) -> bool:
        return frame_pcm16[:1] == SPEECH_FRAME

    @property
    def last_probability(self) -> float:
        return 1.0

    def reset(self) -> None:
        pass


class FakeVad:
    def __init__(self) -> None:
        self.loads = 0

    def load(self) -> None:
        self.loads += 1

    def stream(self) -> FakeDetector:
        return FakeDetector()


class FakeTranscriber:
    """The text of an utterance: the audio as text, if it is text, else ``raw_text``."""

    def __init__(self) -> None:
        self.raw_text = "git push the branch"
        self.fail = False
        self.guard_text: str | None = None      # the text of the second model, if it differs
        self.prompts: list[str] = []            # the prompt of each transcription
        self.loads = 0

    def load(self) -> None:
        self.loads += 1

    async def transcribe(self, pcm16k: bytes, prompt: str) -> Transcript:
        self.prompts.append(prompt)
        if self.fail:
            raise TranscriptionError("the audio service answered 500")
        text = pcm16k.decode() if pcm16k[:5] == b"text:" else self.raw_text
        text = text.removeprefix("text:")
        models = (ModelText("primary", text), ModelText("guard", self.guard_text or text))
        return Transcript(text, "en", models)

    async def close(self) -> None:
        pass


def fake_engines() -> Engines:
    return Engines(voices=FakeVoices(), words=FakeWords(), vad=FakeVad(), sounds=SOUNDS)


def spoken_utterance(text: str) -> Utterance:
    """An utterance that the fake transcriber changes into ``text``."""
    return Utterance(f"text:{text}".encode(), 1000, "pause")


class FakeText:
    """A text channel of a test front end: it records the inputs, the replies and the notices."""

    id = "text"
    default_gap_s = 0.0

    def __init__(self) -> None:
        self.posted: list[Output] = []

    def accepts(self, output: Output) -> bool:
        if output.kind is OutputKind.INPUT:
            return output.mode == VOICE_MODE
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE)

    async def prepare(self, output: Output) -> Delivery:
        async def post() -> None:
            self.posted.append(output)
        return post


class FakeFront:
    """The front end of a test: it records what the conversation gives it."""

    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.text = FakeText()
        self.states: list[str] = []
        self.agent_changes = 0
        self.timings: list[tuple[int, tuple[SpokenWord, ...]]] = []    # the entry and the words of each sentence
        self.session_ends: list[str] = []
        self.play_s = 0.005             # the playback time of each part

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        async for pcm in parts:
            self.spoken.append(pcm.data.decode())
            await asyncio.sleep(self.play_s)

    def output_channels(self) -> list[OutputChannel]:
        return [self.text]

    def on_state(self, state: str) -> None:
        self.states.append(state)

    def on_agent(self) -> None:
        self.agent_changes += 1

    def on_speech_timing(self, entry: int, words: Sequence[SpokenWord]) -> None:
        self.timings.append((entry, tuple(words)))

    def on_session_end(self, reason: str) -> None:
        self.session_ends.append(reason)

    @property
    def shown(self) -> list[str]:
        return [o.text for o in self.text.posted if o.kind is OutputKind.INPUT]

    @property
    def replies(self) -> list[str]:
        return [o.text for o in self.text.posted if o.kind is OutputKind.REPLY]


def reply_script(command_id: str, text: str, mode: str) -> list[tuple[str, JsonObject]]:
    return [("status", {"kind": "activity", "text": "editing a.py", "language": "en"}),
            ("reply", {"command_id": command_id, "message": f"reply to {text}", "language": "en"})]


class Rig:
    """A voice client with fakes and a scripted Agent Broker. ``voices`` and ``transcriber`` are the fakes."""

    def __init__(self, client: VoiceClient, broker: ScriptedBroker):
        self.client, self.broker = client, broker
        voices, transcriber = client.voices, client.transcriber
        assert isinstance(voices, FakeVoices) and isinstance(transcriber, FakeTranscriber)
        self.voices, self.transcriber = voices, transcriber

    def user_id(self, username: str) -> str:
        """The user ID of an account."""
        return next(a.user_id for a in self.client.users.accounts() if a.username == username)

    async def account(self, username: str, *, administrator: bool = False, discord: bool = False) -> Account:
        """The account of a username. A missing account is made with USER_PASSWORD."""
        found = next((a for a in self.client.users.accounts() if a.username == username), None)
        return found or await self.client.users.add(username=username, password=USER_PASSWORD,
                                                    administrator=administrator, discord=discord)

    async def login(self, front_end: str, username: str) -> UserSession:
        """Log in the user of an account, at ``discord`` without a password."""
        return await self.client.users.login(front_end=front_end, username=username,
                                             password=None if front_end == "discord" else USER_PASSWORD)

    async def open(self, front_end: str, user: str, *, history: bool = False, administrator: bool = True,
                   connect: bool = True, settings_command: bool = False) -> tuple[Conversation, FakeFront]:
        """Log in a user, and open and start a conversation with a fake front end. ``connect``: it has a voice
        connection. A missing account is made."""
        await self.account(username=user, administrator=administrator, discord=True)
        session = await self.login(front_end=front_end, username=user)
        front = FakeFront()
        conversation = self.client.open_conversation(session_id=session.id, front_end=front_end, front=front,
                                                     history=history, settings_command=settings_command)
        await conversation.start()
        if connect:
            conversation.start_connection()
        await conversation.agents.wait_state(lambda s: s is not None, 5)
        return conversation, front

    async def close(self) -> None:
        await self.client.close()
        await self.broker.stop()


async def start_agent_client(client: AgentClient) -> None:
    """Start the broker link of the agent client, then the agent client."""
    client.link.start()
    await client.start()


async def close_agent_client(client: AgentClient) -> None:
    """Close the agent client, then its broker link."""
    await client.close()
    await client.link.close()


def point_settings_at(tmp_path: Path) -> None:
    """The language settings and the recordings of a test are not those of the machine. The hash of a password is
    fast."""
    passwords.SCRYPT_N = 2
    settings.LANGUAGES_FILE = tmp_path / "languages.yaml"        # not the language settings of the machine
    settings.RECORDINGS_DIR = tmp_path / "recordings"
    settings.LEGACY_RECORDINGS_DIR = tmp_path / "sessions"


def database_values() -> dict[str, JsonValue]:
    """The configuration values of the database of the tests."""
    return {"database.host": "127.0.0.1", "database.port": postgres_server.current_port(),
            "database.name": postgres_server.DATABASE, "database.role": postgres_server.ROLE}


async def make_rig(tmp_path: Path, store: CredentialStore, script: Script = reply_script,
                   changes: Mapping[str, JsonValue] | None = None,
                   load: Callable[[Path], ConfigFile] | None = None,
                   at_restart: Callable[[str], bool] = settings.applies_at_restart) -> Rig:
    """``load(path)`` loads the configuration with the copy ``path`` of the default file of voice_client, e.g.
    with the default file of a front end."""
    logs.setup({}, None, settings.COMPONENTS)
    broker = ScriptedBroker(script=script)
    await broker.start()
    point_settings_at(tmp_path=tmp_path)
    path = tmp_path / "config.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    conf = load(path) if load is not None else settings.load(path, None)
    conf.set("server.url", broker.url)
    conf.set("outputs.voice.gap_s", 0)          # the tests do not wait for the gap
    conf.set("agents.kits", [])                 # no kit command; a test of the kit command sets a kit
    conf.set("debug.recording.users", ["user-1", "user-2"])
    for key, value in {**database_values(), **(changes or {})}.items():
        conf.set(key, value)
    client = VoiceClient(conf, CREDENTIALS, store, at_restart, engines=fake_engines())
    client.transcriber = FakeTranscriber()
    await client.start()
    return Rig(client=client, broker=broker)


async def wait_listening(conversation: Conversation, timeout: float = 5.0) -> None:
    """Wait until the conversation listens and has no job."""
    for _ in range(int(timeout / 0.01)):
        if conversation.state == LISTENING and conversation._jobs.empty() and conversation._job is None and not conversation._pipeline_busy:
            await asyncio.sleep(0.05)
            if conversation.state == LISTENING:
                return
        await asyncio.sleep(0.01)
    raise AssertionError(f"state {conversation.state}")


async def until(check: Callable[[], bool], timeout: float = 5.0) -> None:
    async def wait() -> None:
        while not check():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), timeout)


__all__ = ["FakeFront", "FakeText", "FakeTranscriber", "FakeVad", "FakeVoices", "FakeWords", "Rig", "SOUNDS",
           "SPEECH_FRAME", "USER_PASSWORD", "UTTERANCE", "database_values", "fake_engines", "make_rig", "point_settings_at", "reply_script",
           "spoken_utterance", "until", "wait_listening"]
