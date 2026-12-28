"""The flow of the voice client through its API, without Discord and without models.

The tests use fakes for the models, a fake front end and the fake Agent Broker with a scripted agent.
They need numpy: only the image has it. run.sh qas of process runs them.
"""
import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path

import pytest

pytestmark = pytest.mark.voice
pytest.importorskip("numpy")

from broker_fake import ScriptedBroker  # noqa: E402
from gustav_agent_broker_client import LogEvent, LogLevel, SessionState  # noqa: E402
from maya_creds import CredentialStore  # noqa: E402
from secrets_rig import CREDENTIALS  # noqa: E402
from gustav_voice_code_voice_client import client as client_module  # noqa: E402
from gustav_voice_code_voice_client import logs, settings, sounds  # noqa: E402
from gustav_voice_code_voice_client.agent_client import DeliveryFailed  # noqa: E402
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue  # noqa: E402
from gustav_voice_code_voice_client.multilingual import Span  # noqa: E402
from gustav_voice_code_voice_client.outputs import (VOICE_MODE, Delivery, Output, OutputChannel,  # noqa: E402
                                                    OutputKind)
from gustav_voice_code_voice_client.pcm import Pcm  # noqa: E402
from gustav_voice_code_voice_client.segmenter import Utterance  # noqa: E402
from gustav_voice_code_voice_client.speech import Speech  # noqa: E402
from gustav_voice_code_voice_client.timing import SpokenWord  # noqa: E402
from gustav_voice_code_voice_client.transcriber import ModelText, Transcript, TranscriptionError  # noqa: E402

UTTERANCE = Utterance(audio=b"\x00" * 32000, speech_ms=1000, reason="pause")
RIG_STORE: list[CredentialStore] = []
USER = "user-1"          # the user of the conversation at the Agent Broker


@pytest.fixture(autouse=True)
def rig_store(store: CredentialStore) -> None:
    """The credential store of the test process, for ``make``."""
    RIG_STORE[:] = [store]


class FakeVoices:
    def __init__(self) -> None:
        self.loaded: set[str] = set()
        self.loads: list[list[str]] = []

    def load(self, models: Mapping[str, Path], roles: Mapping[str, Mapping[str, str]]) -> None:
        self.loaded |= set(roles)
        self.loads.append(sorted(models))

    def languages(self) -> set[str]:
        return set(self.loaded)

    def part_languages(self, language: str) -> set[str]:
        return set(self.loaded)

    def speak(self, text: str, language: str) -> Speech:
        return Speech(pcm=Pcm(f"{language}|{text}".encode(), 22050))

    def speak_phonemes(self, spans: Sequence[Span], language: str) -> Speech:
        parts = "".join(f"<{s.language}:{s.text}>" if s.language != language else s.text for s in spans)
        return Speech(pcm=Pcm(f"{language}|phonemes|{parts}".encode(), 22050))

    def speak_span(self, span: Span, language: str) -> Speech:
        return Speech(pcm=Pcm(f"{language}|split|{span.language}:{span.text.strip()}".encode(), 22050))


class FakeWords:
    """Word frequencies of the test: the listed words are English, the other words are unknown."""

    ENGLISH = {"github", "actions", "push"}

    def load(self) -> None:
        pass

    def zipf(self, word: str, language: str) -> float:
        return 5.0 if language == "en" and word.lower() in self.ENGLISH else 0.0


class FakeTranscriber:
    def __init__(self) -> None:
        self.raw_text = "git push the branch"
        self.fail = False
        self.guard_text: str | None = None      # the text of the second model, if it differs
        self.prompts: list[str] = []            # the prompt of each transcription
        self.gate: asyncio.Event | None = None  # if set: each transcription waits for it

    def load(self) -> None:
        pass

    async def transcribe(self, pcm16k: bytes, prompt: str) -> Transcript:
        self.prompts.append(prompt)
        if self.gate is not None:
            await self.gate.wait()
        if self.fail:
            raise TranscriptionError("the audio service answered 500")
        models = (ModelText("primary", self.raw_text), ModelText("guard", self.guard_text or self.raw_text))
        return Transcript(self.raw_text, "en", models)

    async def close(self) -> None:
        pass


class FakeText:
    """The text channel of the test front end: it records the replies and the notices."""

    id = "text"
    default_gap_s = 0.0

    def __init__(self) -> None:
        self.posted: list[Output] = []

    def accepts(self, output: Output) -> bool:
        if output.kind is OutputKind.INPUT:
            return output.mode == VOICE_MODE        # a typed command is in the channel already
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE, OutputKind.KIT_REPLY)

    async def prepare(self, output: Output) -> Delivery:
        async def post() -> None:
            self.posted.append(output)
        return post


class FakeFront:
    """The front end of the test: it records what the voice client gives it."""

    def __init__(self) -> None:
        names = {sounds.listen_sound().data: "<listen>", sounds.work_sound().data: "<work>"}
        self.names = names
        self.spoken: list[str] = []
        self.rates: list[int] = []
        self.text = FakeText()
        self.states: list[str] = []
        self.timeline: list[str] = []      # the spoken texts and sounds and the states, in order
        self.agent_logs: list[LogEvent] = []

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        async for pcm in parts:
            self.spoken.append(pcm.data.decode() if pcm.data[:3] in (b"en|", b"pl|") else self.names[pcm.data])
            self.timeline.append(self.spoken[-1])
            self.rates.append(pcm.rate)
            await asyncio.sleep(0.005)

    @property
    def shown(self) -> list[str]:
        """The spoken commands that the text channel got."""
        return [o.text for o in self.text.posted if o.kind is OutputKind.INPUT]

    @property
    def replies(self) -> list[str]:
        return [o.text for o in self.text.posted if o.kind is OutputKind.REPLY]

    def output_channels(self) -> list[OutputChannel]:
        return [self.text]

    def on_state(self, state: str) -> None:
        self.states.append(state)
        self.timeline.append(state)

    def on_agent(self) -> None:
        pass

    def on_speech_timing(self, entry: int, words: Sequence[SpokenWord]) -> None:
        pass


class Rig:
    """``client`` is the shared part. ``voice`` is the conversation of the test front end."""

    def __init__(self, client: client_module.VoiceClient, voice: client_module.Conversation, front: FakeFront,
                 broker: ScriptedBroker, voices: FakeVoices, transcriber: FakeTranscriber):
        self.client, self.voice, self.front, self.broker = client, voice, front, broker
        self.voices, self.transcriber = voices, transcriber


def said(spoken: list[str], text: str, language: str = "en") -> bool:
    """True if the sentences of the text were spoken one after the other."""
    from gustav_voice_code_voice_client.feedback import sentences

    parts = [f"{language}|{s}" for s in sentences(text)]
    return any(spoken[i:i + len(parts)] == parts for i in range(len(spoken)))


def script(command_id: str, text: str, mode: str) -> list[tuple[str, JsonObject]]:
    language = "pl" if "polsku" in text else "en"
    return [("status", {"kind": "activity", "text": "editing a.py", "language": "en"}),
            ("reply", {"command_id": command_id, "message": f"reply to {text}", "language": language})]


async def make(tmp_path: Path, **changes: JsonValue) -> Rig:
    logs.setup({}, None, settings.COMPONENTS)
    broker = ScriptedBroker(script=script)
    await broker.start()
    settings.STATE_FILE = tmp_path / "state" / "agents.json"     # not the state file of the machine
    settings.LANGUAGES_FILE = tmp_path / "languages.yaml"        # not the language settings of the machine
    settings.RECORDINGS_DIR = tmp_path / "recordings"            # not the recordings of the machine
    settings.LEGACY_RECORDINGS_DIR = tmp_path / "sessions"
    settings.HISTORY_FILE = tmp_path / "state" / "history.sqlite"
    path = tmp_path / "config.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    conf = settings.load(path, None)
    conf.set("server.url", broker.url)
    conf.set("outputs.voice.gap_s", 0)          # the tests do not wait for the gap
    conf.set("agents.kits", [])                 # no kit command; a test of the kit command sets a kit
    for key, value in changes.items():
        conf.set(key.replace("__", "."), value)
    front = FakeFront()
    client = client_module.VoiceClient(conf, CREDENTIALS, RIG_STORE[0])
    client.on_agent_log(front.agent_logs.append)
    voices, transcriber = FakeVoices(), FakeTranscriber()
    client.voices = voices
    client.words = FakeWords()
    client.transcriber = transcriber
    voices.load({"voice_en": Path("en.onnx"), "voice_pl": Path("pl.onnx")},   # all voices at start
                {"en": {"en": "voice_en", "pl": "voice_pl"}, "pl": {"pl": "voice_pl", "en": "voice_en"}})
    await client.start()
    voice = client.open_conversation(front_end="test", user=USER, front=front, administrator=True)
    await voice.start()
    voice.start_connection()                    # the front end of the test has a voice connection
    await voice.agents.wait_state(lambda s: s is not None, 5)
    return Rig(client, voice, front, broker, voices, transcriber)


async def finish(rig: Rig) -> None:
    await rig.client.close()
    await rig.broker.stop()


async def wait_listening(voice: client_module.Conversation, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if voice.state == client_module.LISTENING and voice._jobs.empty() and voice._job is None and not voice._pipeline_busy:
            await asyncio.sleep(0.05)
            if voice.state == client_module.LISTENING:
                return
        await asyncio.sleep(0.01)
    raise AssertionError(f"state {voice.state}")


def run(tmp_path: Path, scenario: Callable[[Rig], object], **changes: JsonValue) -> None:
    async def main() -> None:
        rig = await make(tmp_path, **changes)
        try:
            result = scenario(rig)
            if asyncio.iscoroutine(result):
                await result
        finally:
            await finish(rig)

    asyncio.run(main())


def test_spoken_command_is_sent_unchanged_and_the_reply_spoken(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        assert rig.voice.utterance("7", UTTERANCE)
        assert rig.voice.state == client_module.TRANSCRIBING    # it records while the utterance is transcribed
        assert rig.voice.utterance("7", UTTERANCE)           # it waits; the accepted first one discards it
        await wait_listening(rig.voice)
        assert [(c["text"], c["mode"]) for c in rig.broker.commands] == [("git push the branch", "voice")]
        assert "en|reply to git push the branch" in rig.front.spoken
        assert rig.front.spoken[0] == "<work>"              # sound 2 when the utterance is accepted
        assert rig.front.spoken[-1] == "<listen>"                    # sound 1 after the reply
        assert rig.front.replies == ["reply to git push the branch"]
        assert set(rig.front.rates) <= {22050, 48000}       # each audio has the rate of its source
        assert rig.front.states[:2] == [client_module.TRANSCRIBING, client_module.WORKING]
        assert rig.front.states[-1] == client_module.LISTENING

    run(tmp_path, scenario)


def test_reply_in_another_language_uses_its_voice_without_a_load(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        rig.transcriber.raw_text = "odpowiedz po polsku"
        rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        assert rig.voices.loads == [["voice_en", "voice_pl"]]             # only the load at start
        assert rig.voice.language == "pl"
        assert "pl|reply to odpowiedz po polsku" in rig.front.spoken

    run(tmp_path, scenario)


def test_parts_in_another_language_use_the_method_of_the_sentence_language(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        rig.transcriber.raw_text = "zrób push po polsku"          # the reply is Polish: "reply to zrób push ..."
        rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        spoken = [s for s in rig.front.spoken if s.startswith("pl|")]
        assert spoken == ["pl|phonemes|reply to zrób <en:push> po polsku"]

    run(tmp_path, scenario)


def test_the_methods_come_from_the_language_settings_of_the_machine(tmp_path: Path) -> None:
    (tmp_path / "languages.yaml").write_text("sentences:\n  pl:\n    method: split\n  en:\n    method: none\n",
                                            encoding="utf-8")

    async def scenario(rig: Rig) -> None:
        await rig.voice.feedback.say("Testy w GitHub Actions.", "pl")
        await rig.voice.feedback.say("Push to GitHub.", "en")
        await rig.voice.feedback.say("Nothing foreign here.", "pl")
        assert rig.front.spoken[-4:] == ["pl|split|pl:Testy w", "pl|split|en:GitHub Actions", "en|Push to GitHub.",
                                         "pl|Nothing foreign here."]

    run(tmp_path, scenario)


def test_a_made_up_text_is_dropped_with_no_message_and_no_entry(tmp_path: Path) -> None:
    short = Utterance(audio=b"\x00" * 32000, speech_ms=736, reason="pause")
    long = Utterance(audio=b"\x00" * 64000, speech_ms=2000, reason="pause")

    async def scenario(rig: Rig) -> None:
        rig.voice.start_connection()
        rig.transcriber.raw_text, rig.transcriber.guard_text = "Thanks, bye boy.", "Tak, spróbuj."
        rig.voice.utterance("7", short)                                     # short, and the models do not agree
        await wait_listening(rig.voice)
        rig.transcriber.raw_text, rig.transcriber.guard_text = "Dziękuję.", "Yeah, okay."
        rig.voice.utterance("7", long)                                      # long, and the models do not agree
        await wait_listening(rig.voice)
        assert rig.broker.commands == []                                  # nothing goes to the agent
        assert rig.front.shown == []                                      # no conversation entry
        assert not any(line.startswith(("en|", "pl|")) for line in rig.front.spoken)   # no message
        assert rig.front.spoken == []                                     # no sound 2, no sound 1
        assert rig.front.states == [client_module.TRANSCRIBING, client_module.LISTENING] * 2     # no Working
        rig.transcriber.raw_text, rig.transcriber.guard_text = "Count from 1 to 20.", "Count from one to twenty."
        rig.voice.utterance("7", long)                                      # long, and the words agree enough
        await wait_listening(rig.voice)
        rig.transcriber.raw_text, rig.transcriber.guard_text = "Yes.", "yes"
        rig.voice.utterance("7", short)                                     # short, and the models agree
        await wait_listening(rig.voice)
        assert [c["text"] for c in rig.broker.commands] == ["Count from 1 to 20.", "Yes."]
        folder = next((tmp_path / "recordings").iterdir())
        first = json.loads((folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()[0])
        assert (first["kind"], first["text"], first["raw_text"]) == ("discarded", "", "Thanks, bye boy.")
        assert first["models"] == {"primary": "Thanks, bye boy.", "guard": "Tak, spróbuj."}
        assert rig.front.shown == ["Count from 1 to 20.", "Yes."]

    run(tmp_path, scenario)


def test_the_state_is_transcribing_while_an_utterance_is_open(tmp_path: Path) -> None:
    """A second utterance comes during the transcription; both are dropped: Listening again, with no sound 1."""
    short = Utterance(audio=b"\x00" * 32000, speech_ms=736, reason="pause")

    async def scenario(rig: Rig) -> None:
        rig.voice.start_connection()
        rig.transcriber.gate = asyncio.Event()
        rig.transcriber.raw_text, rig.transcriber.guard_text = "Thanks, bye boy.", "Tak, spróbuj."
        assert rig.voice.utterance("7", short)
        await asyncio.sleep(0.05)                       # the utterance is in the transcription
        assert rig.voice.state == client_module.TRANSCRIBING
        assert rig.voice.utterance("7", short)          # the recording goes on during the transcription
        rig.transcriber.gate.set()
        await wait_listening(rig.voice)
        assert rig.front.states == [client_module.TRANSCRIBING, client_module.LISTENING]
        assert "<listen>" not in rig.front.spoken and rig.broker.commands == []

    run(tmp_path, scenario)


def test_speech_during_the_transcription_discards_its_result(tmp_path: Path) -> None:
    """A notice plays while the utterance is transcribed: Speaking, and the result is discarded."""
    async def scenario(rig: Rig) -> None:
        rig.voice.start_connection()
        rig.transcriber.gate = asyncio.Event()
        assert rig.voice.utterance("7", UTTERANCE)
        await asyncio.sleep(0.05)
        session = rig.voice.agents.session_id
        assert session is not None
        gate = rig.transcriber.gate
        assert gate is not None
        record = rig.voice.front.on_state

        def on_state(state: str) -> None:
            record(state)
            if state == client_module.SPEAKING:
                gate.set()                              # the transcription ends while the notice plays
        rig.voice.front.on_state = on_state             # type: ignore[method-assign]
        rig.broker.push(session, "notice", {"agent": rig.voice.agents.agent, "session": session,
                                            "kind": "background_result", "command_id": None,
                                            "text": "A background result.", "language": "en"})
        await asyncio.wait_for(gate.wait(), 5)
        assert not rig.voice.utterance("7", UTTERANCE)   # no recording during the speech
        await wait_listening(rig.voice)
        assert rig.broker.commands == [] and "<work>" not in rig.front.spoken
        assert rig.front.states[:2] == [client_module.TRANSCRIBING, client_module.SPEAKING]
        folder = next((tmp_path / "recordings").iterdir())
        first = json.loads((folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()[0])
        assert (first["kind"], first["raw_text"]) == ("discarded", "git push the branch")

    run(tmp_path, scenario)


def test_a_recording_holds_the_inputs_and_the_outputs(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        rig.voice.end_connection()
        rig.voice.utterance("7", UTTERANCE)                  # without a connection: not recorded
        await wait_listening(rig.voice)
        rig.voice.start_connection()
        rig.transcriber.raw_text = "delete the branch"
        rig.voice.utterance("7", UTTERANCE)                  # the guard discards it
        await wait_listening(rig.voice)
        rig.transcriber.raw_text = "Gustav, git push the branch."
        rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        noise = rig.voice.segmenter("7").on_noise           # an utterance with too little speech
        assert noise is not None
        noise(UTTERANCE)
        session = rig.voice.recorder.current
        rig.voice.end_connection()
        rig.voice.utterance("7", UTTERANCE)                  # after the connection: not recorded
        await wait_listening(rig.voice)
        folders = list((tmp_path / "recordings").iterdir())
        assert session is not None and [f.name for f in folders] == [session]
        entries = [json.loads(line) for line in (folders[0] / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
        kinds = [(e["kind"], e["text"]) for e in entries]
        assert kinds[0] == ("discarded", "")
        assert not any(kind == "message" for kind, _ in kinds)
        assert ("input", "git push the branch") in kinds and ("reply", "reply to git push the branch") in kinds
        assert entries[0]["raw_text"] == "delete the branch" and entries[0]["audio"] == "0001.wav"
        assert sorted(p.name for p in folders[0].iterdir()) == ["0001.wav", "0002.wav", "0003.wav",
                                                                "transcript.jsonl"]
        assert (entries[-1]["kind"], entries[-1]["audio"], "raw_text" in entries[-1]) == ("discarded", "0003.wav", False)
        assert all(e["agent_session"] == rig.voice.agents.session_id for e in entries)
        assert rig.voice.agents.chat_id is not None
        assert all(e["agent_chat"] == rig.voice.agents.chat_id for e in entries)

    run(tmp_path, scenario, guard__enabled=True)


def test_guard_drops_input_without_the_phrase_or_without_a_command_silently(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        rig.voice.start_connection()
        rig.transcriber.raw_text = "delete the branch"
        rig.voice.utterance("7", UTTERANCE)                  # no guard phrase
        await wait_listening(rig.voice)
        rig.transcriber.raw_text = "Gustav, um."
        rig.voice.utterance("7", UTTERANCE)                  # the guard phrase with no command
        await wait_listening(rig.voice)
        assert rig.broker.commands == [] and rig.front.shown == []
        assert rig.front.spoken == []                                     # no sound, no message
        assert rig.front.states == [client_module.TRANSCRIBING, client_module.LISTENING] * 2     # no Working
        rig.transcriber.raw_text = "Gustav, delete the branch."
        rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        assert [c["text"] for c in rig.broker.commands] == ["delete the branch"]
        folder = next((tmp_path / "recordings").iterdir())
        entries = [json.loads(line) for line in (folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
        assert [(e["kind"], e["raw_text"]) for e in entries[:2]] == [("discarded", "delete the branch"),
                                                                     ("discarded", "Gustav, um.")]

    run(tmp_path, scenario, guard__enabled=True)


def test_empty_transcription_sends_nothing_and_says_nothing(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        rig.transcriber.raw_text = "  "
        rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        assert rig.broker.commands == [] and rig.front.shown == []
        assert not any(line.startswith("en|") for line in rig.front.spoken)

    run(tmp_path, scenario)


def test_failed_transcription_is_spoken_and_drops_the_utterance(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        rig.transcriber.fail = True
        rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        assert "en|Error." in rig.front.spoken and rig.broker.commands == []

    run(tmp_path, scenario)


def test_restart_keys_keep_the_start_value(tmp_path: Path) -> None:
    """a menu change of a restart key does not change the running voice client."""
    def scenario(rig: Rig) -> None:
        rig.client.conf.set("segmenter.silence_timeout_ms", 3000, save=False)
        rig.client.conf.set("guard.enabled", True, save=False)
        assert (rig.voice.values.get("segmenter.silence_timeout_ms"), rig.voice.values.get("guard.enabled"),
                rig.client.conf.get("segmenter.silence_timeout_ms")) == (1500, True, 3000)

    run(tmp_path, scenario)


def test_typed_command_waits_in_the_queue_while_the_agent_is_busy(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        queued: list[bool] = []
        first = rig.voice.typed("7", "run the tests", "text")
        await rig.voice.agents.wait_state(lambda s: s == SessionState.WORKING, 5)
        second = rig.voice.typed("7", "while working", "text", queued.append)
        assert await asyncio.wait_for(first, 5) is True
        assert await asyncio.wait_for(second, 5) is True
        await wait_listening(rig.voice)
        assert [(c["text"], c["mode"]) for c in rig.broker.commands] == [("run the tests", "text"),
                                                                       ("while working", "text")]
        assert queued == [True, False]
        assert rig.front.replies == ["reply to run the tests", "reply to while working"]
        assert not any("busy" in s.lower() for s in rig.front.spoken)   # no spoken notice in the queue

    run(tmp_path, scenario)


def test_refused_delivery_is_spoken_and_the_typed_command_is_not_accepted(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        async def refuse(text: str, mode: str, on_wait: Callable[[str], None] | None = None,
                         on_queued: Callable[[bool], None] | None = None) -> str:
            if on_wait is not None:
                on_wait("busy")
            raise DeliveryFailed("busy")

        setattr(rig.voice.agents, "send_command", refuse)
        accepted = await asyncio.wait_for(rig.voice.typed("7", "status", "text"), 5)
        await wait_listening(rig.voice)
        assert accepted is False
        assert said(rig.front.spoken, "The agent is busy. Please wait, retrying.")
        assert said(rig.front.spoken, "The agent is busy. Command delivery failed.")

    run(tmp_path, scenario)


def test_unreachable_agent_is_spoken_once(tmp_path: Path) -> None:
    async def scenario(rig: Rig) -> None:
        await rig.broker.stop()
        await asyncio.sleep(0.3)
        await rig.voice._agent_connection(False)
        await asyncio.sleep(0.2)
        assert rig.front.spoken.count("en|Server not reachable.") == 1

    run(tmp_path, scenario)


def test_a_message_of_the_machine_file_is_spoken_and_an_empty_one_is_not(tmp_path: Path) -> None:
    """The file languages.yaml of the machine changes one text; an empty text is not spoken."""
    for folder, text, expected in (("changed", "No server here.", ["en|No server here."]), ("empty", "", [])):
        path = tmp_path / folder
        path.mkdir()
        (path / "languages.yaml").write_text(f"messages:\n  unreachable:\n    en: \"{text}\"\n", encoding="utf-8")

        async def scenario(rig: Rig) -> None:
            await rig.voice._agent_connection(False)
            await asyncio.sleep(0.2)
            assert [s for s in rig.front.spoken if "erver" in s or s.startswith("en|No")] == expected

        run(path, scenario)


def test_no_connection_notice_while_a_command_is_in_delivery(tmp_path: Path) -> None:
    """the command in delivery speaks the reason; the one-time notice does not play."""
    async def scenario(rig: Rig) -> None:
        rig.voice._delivering = 1
        await rig.voice._agent_connection(False)
        await asyncio.sleep(0.1)
        during = list(rig.front.spoken)
        rig.voice._delivering = 0
        await rig.voice._agent_connection(True)
        await rig.voice._agent_connection(False)
        await asyncio.sleep(0.1)
        assert "en|Server not reachable." not in during
        assert rig.front.spoken.count("en|Server not reachable.") == 1

    run(tmp_path, scenario)


def test_agent_log_lines_go_to_the_front_end_only(tmp_path: Path) -> None:
    """ERROR lines of the current agent are status cues; no line goes to the log of the voice client."""
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def scenario(rig: Rig) -> None:
        handler = Collector()
        root = logging.getLogger(logs.ROOT)
        root.addHandler(handler)
        try:
            await rig.client.link.dispatch(LogEvent("claude", "watchdog", LogLevel.WARNING, "t", "slow"))
            after_warning = rig.voice.feedback.latest_status
            await rig.client.link.dispatch(LogEvent("opencode", "api", LogLevel.ERROR, "t", "other agent"))
            after_other = rig.voice.feedback.latest_status
            await rig.client.link.dispatch(LogEvent("claude", "api", LogLevel.ERROR, "t", "it failed"))
        finally:
            root.removeHandler(handler)
        assert [e.message for e in rig.front.agent_logs] == ["slow", "other agent", "it failed"]
        assert after_warning is None and after_other is None
        assert rig.voice.feedback.latest_status == {"kind": "error", "text": "it failed"}
        assert not any("it failed" in r.getMessage() for r in records)

    run(tmp_path, scenario)


def test_sounds_are_mono_at_the_sound_rate() -> None:
    from gustav_voice_code_voice_client.pcm import SOUND_RATE

    all_sounds = [sounds.listen_sound(), sounds.work_sound()]
    assert len({s.data for s in all_sounds}) == 2
    assert all(s.rate == SOUND_RATE and len(s.data) % 2 == 0 and s.data for s in all_sounds)


def test_status_lines(tmp_path: Path) -> None:
    def scenario(rig: Rig) -> None:
        lines = rig.voice.status_lines()
        assert lines[0].startswith("uptime: ") and "state: Listening" in lines
        assert any(line.startswith("model files: ") for line in lines)

    run(tmp_path, scenario)


def test_the_reply_to_the_kit_command_is_posted_and_not_spoken(tmp_path: Path) -> None:
    """The new chat of the first session gets the kit command. Its reply is text only and keeps the language."""
    async def scenario(rig: Rig) -> None:
        for _ in range(500):
            if rig.front.text.posted:
                break
            await asyncio.sleep(0.01)
        await wait_listening(rig.voice)
        assert [c["mode"] for c in rig.broker.commands] == ["text"]
        kit_text = str(rig.broker.commands[0]["text"])
        assert kit_text.startswith("Agent kits.") and "polsku-kit" in kit_text
        assert [(o.kind, o.text, o.language) for o in rig.front.text.posted] == [
            (OutputKind.KIT_REPLY, f"reply to {kit_text}", "pl")]
        assert not any("reply to" in text for text in rig.front.spoken)
        assert rig.voice.language == "en"
        assert rig.voice.utterance("7", UTTERANCE)          # the next command is a usual command
        await wait_listening(rig.voice)
        assert rig.front.replies == ["reply to git push the branch"]
        assert "en|reply to git push the branch" in rig.front.spoken

    run(tmp_path, scenario, agents__kits=["https://example.com/org/polsku-kit"])


def test_a_background_result_is_spoken_in_its_language_and_posted(tmp_path: Path) -> None:
    """A notice background_result with no command: spoken and posted; its language becomes the current one."""
    async def scenario(rig: Rig) -> None:
        session = rig.voice.agents.session_id
        assert session is not None
        rig.broker.push(session, "notice", {"agent": rig.voice.agents.agent, "session": session,
                                            "kind": "background_result", "command_id": None,
                                            "text": "Oto dowcip.", "language": "pl"})
        for _ in range(200):
            if rig.front.text.posted:
                break
            await asyncio.sleep(0.01)
        await wait_listening(rig.voice)
        assert "pl|Oto dowcip." in rig.front.spoken
        assert [(o.kind, o.text, o.language) for o in rig.front.text.posted] == [
            (OutputKind.NOTICE, "Oto dowcip.", "pl")]
        assert rig.voice.language == "pl"

    run(tmp_path, scenario)


def test_the_voice_client_listens_only_after_sound_1(tmp_path: Path) -> None:
    """Sound 1 waits for the gap after the reply; capture must not start before it."""
    async def scenario(rig: Rig) -> None:
        assert rig.voice.utterance("7", UTTERANCE)
        await wait_listening(rig.voice)
        timeline = rig.front.timeline
        reply = timeline.index("en|reply to git push the branch")
        after = timeline[reply:]
        assert after.index("<listen>") < after.index(client_module.LISTENING)
        assert client_module.LISTENING not in after[:after.index("<listen>")]

    run(tmp_path, scenario, outputs__voice__gap_s=0.2)


def test_a_typed_command_during_a_dropped_utterance_keeps_working(tmp_path: Path) -> None:
    """The typed command waits behind an utterance that the filters drop: no sound 1 and no Listening before
    its reply."""
    async def scenario(rig: Rig) -> None:
        rig.transcriber.gate = asyncio.Event()
        rig.transcriber.raw_text, rig.transcriber.guard_text = "Thanks, bye boy.", "Tak, spróbuj."
        short = Utterance(audio=b"\x00" * 32000, speech_ms=736, reason="pause")
        assert rig.voice.utterance("7", short)
        await asyncio.sleep(0.05)                       # the utterance is in the transcription
        typed = rig.voice.typed(speaker="7", text="run the tests", mode="text")
        rig.transcriber.gate.set()
        assert await asyncio.wait_for(typed, 5) is True
        await wait_listening(rig.voice)
        timeline = rig.front.timeline
        reply = timeline.index("en|reply to run the tests")
        assert "<listen>" not in timeline[:reply] and client_module.LISTENING not in timeline[:reply]
        assert "<work>" not in timeline
        assert [c["text"] for c in rig.broker.commands] == ["run the tests"]

    run(tmp_path, scenario)


def test_an_utterance_after_the_end_of_the_listening_is_discarded(tmp_path: Path) -> None:
    """An utterance that waits while the conversation stops to listen goes on with no sound and no command."""
    async def scenario(rig: Rig) -> None:
        rig.transcriber.gate = asyncio.Event()
        assert rig.voice.utterance("7", UTTERANCE)
        await asyncio.sleep(0.05)                       # the utterance is in the transcription
        typed = rig.voice.typed(speaker="7", text="run the tests", mode="text")
        rig.transcriber.gate.set()
        assert await asyncio.wait_for(typed, 5) is True
        await wait_listening(rig.voice)
        assert [c["text"] for c in rig.broker.commands] == ["run the tests"]
        assert "<work>" not in rig.front.timeline
        folder = next((tmp_path / "recordings").iterdir())
        first = json.loads((folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()[0])
        assert (first["kind"], first["raw_text"]) == ("discarded", "git push the branch")

        rig.transcriber.gate = asyncio.Event()
        assert rig.voice.utterance("7", UTTERANCE)      # in the transcription
        assert rig.voice.utterance("7", UTTERANCE)      # waits in the queue
        await asyncio.sleep(0.05)
        rig.voice.end_connection()
        assert rig.voice._jobs.empty()                  # the waiting utterance is discarded
        rig.transcriber.gate.set()
        await wait_listening(rig.voice)
        assert [c["text"] for c in rig.broker.commands] == ["run the tests"]
        assert rig.front.timeline.count("<work>") == 0

    run(tmp_path, scenario)
