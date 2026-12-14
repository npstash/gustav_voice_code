"""The API of voice_client: the voice client with no Discord dependency.

A front end makes one ``VoiceClient`` and gives it a ``FrontEnd``. The voice client has three
states: Listening, Working and Speaking. The front end gives it the audio of each speaker
through the segmenter helper, the finished utterances and the typed commands. The voice client
gives the front end the audio to play, the states and the log lines of the agents. The front end gives
its own output channels, e.g. a text channel. The replies and the notices go to each output channel.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

from gustaw_agent_broker_client import (LogEvent, NoticeEvent, NoticeKind, ReplyEvent, SessionState, StateEvent,
                                        StatusEvent)

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import downloader, gitinfo, guard, logs, multilingual, settings, sounds
from gustaw_voice_code_voice_client.credentials import (CredentialStore, CredentialStoreError, Credentials, SecretRef,
                                                        from_config, open_store)
from gustaw_voice_code_voice_client.agent_client import AgentClient, DeliveryFailed, Event
from gustaw_voice_code_voice_client.engines import PiperVoices, SileroVad, VadStream, VoiceSynthesizer, sentence_parts
from gustaw_voice_code_voice_client.feedback import Feedback, SpeechChannel, message
from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.outputs import OutputChannel, OutputKind, Outputs
from gustaw_voice_code_voice_client.pcm import Pcm
from gustaw_voice_code_voice_client.plan import LANGUAGES, ModelPlan
from gustaw_voice_code_voice_client.recording import CLEANUP_INTERVAL_S, RecordingChannel, SessionRecorder
from gustaw_voice_code_voice_client.segmenter import FRAME_BYTES, Segmenter, Utterance
from gustaw_voice_code_voice_client.transcriber import AudioServiceTranscriber, Transcriber, TranscriptionError

log_watchdog = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_transcription = logs.get("transcription")
log_feedback = logs.get("feedback")
log_server = logs.get("server_client")

LISTENING, WORKING, SPEAKING = "Listening", "Working", "Speaking"
END_NOTICES = ("command_failed", "command_dropped", "lifecycle")
NOT_SENT = "(not sent)"         # the mark of a spoken command that did not go to the agent


class FrontEnd(Protocol):
    """What the voice client gives to its front end."""

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        """Play the mono PCM parts of one output as one stream, without pauses between them.

        The next part can come later than the end of the part before: then the stream plays silence until
        it comes. Return when the playback of the last part ends.
        """

    def output_channels(self) -> Sequence[OutputChannel]:
        """The output channels of the front end, e.g. a text channel. The voice client adds the channel voice."""

    def on_state(self, state: str) -> None:
        """The state changed: Listening, Working or Speaking."""

    def on_agent_log(self, event: LogEvent) -> None:
        """A log line of an agent. It is not in the log of the voice client."""


@dataclass
class Job:
    speaker: str
    utterance: Utterance | None = None
    text: str | None = None                                   # a typed command
    mode: str = "text"
    on_queued: Callable[[bool], None] | None = None           # a typed command waits for the busy agent
    done: asyncio.Future[bool] | None = None                  # True: the agent accepted the typed command


class VoiceClient:
    """The voice client of one front end. ``user`` is the user of the front end at the Agent Broker."""

    def __init__(self, conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore, front: FrontEnd,
                 at_restart: Callable[[str], bool] = settings.applies_at_restart, *, user: str):
        self.conf = conf
        self.front = front
        # The keys that apply only after a restart keep their start values. A front end with keys of
        # its own gives the rule for all keys.
        self.values = cfg.StartValues(conf, at_restart)
        self.plan = ModelPlan(self.values.get, settings.MODELS_DIR)
        self.language = self.values.get_str("language.default")
        self.transcriber: Transcriber = AudioServiceTranscriber(
            self.values.get_str("transcription.service_url"), self.values.get_str("transcription.model"),
            self.values.get_str("transcription.vocabulary_prompt"))
        self.voices: VoiceSynthesizer = PiperVoices(self.values.get_int("feedback.speech_threads"))
        self._speech_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speech")  # one part at a time
        self.words: multilingual.WordFrequency = multilingual.WordfreqFrequency(LANGUAGES)
        self.vad = SileroVad(self.plan.file(self.plan.vad_name(), ".onnx"),
                             self.values.get_float("segmenter.vad_threshold"))
        self.started = time.monotonic()
        self.commit = gitinfo.git_commit(settings.PROJECT)
        self.agents = AgentClient.http(
            self.values.get_str("server.url"),
            store.get_secret(vault=creds.vault, system=creds.broker_username.system, key=creds.broker_username.key),
            store.get_secret(vault=creds.vault, system=creds.broker_password.system, key=creds.broker_password.key),
            self.values.get_str("server.client_id"), settings.ca_file(self.values.get_str("server.ca_file")),
            settings.STATE_FILE, self.values.get_str("agents.default"),
            lambda: settings.agent_settings(self.values.get_str, self.values.get), user=user,
            reconnect_s=self.values.get_float("server.reconnect_s"),
            on_event=self._agent_event, on_connection=self._agent_connection)
        self.recorder = SessionRecorder(
            settings.SESSIONS_DIR, lambda: self.values.get_bool("debug.recording.enabled"),
            lambda: self.values.get_float("debug.recording.retention_days"),
            lambda: self.values.get_float("debug.recording.storage_max_mb"),
            lambda: self.agents.session_id, agent_chat=lambda: self.agents.chat_id)
        self.outputs = Outputs(self._gap_s)
        self.outputs.add(SpeechChannel(self._play, self._speech_parts))
        self.outputs.add(RecordingChannel(self.recorder))
        for channel in front.output_channels():
            self.outputs.add(channel)
        self.feedback = Feedback(self.outputs,
                                 first_s=lambda: self.values.get_float("feedback.narration_first_s"),
                                 interval_s=lambda: self.values.get_float("feedback.narration_interval_s"),
                                 cooldown_s=lambda: self.values.get_float("feedback.status_cooldown_s"))
        self.feedback.language = self.language

        self._segmenters: dict[str, Segmenter] = {}
        self._work_vad: dict[str, VadStream] = {}      # speech while the agent works: one VAD stream for each speaker
        self._work_audio: dict[str, bytes] = {}
        self._jobs: asyncio.Queue[Job] = asyncio.Queue()
        self._pipeline_busy = False
        self._speaking = 0
        self._agent_working = False
        self.state = LISTENING
        self._current: tuple[str, str] | None = None     # (command ID, text)
        self._unreachable_spoken = False
        self._to_listening: asyncio.Task[None] | None = None    # sound 1, then the state Listening
        self._delivering = 0                 # commands in delivery
        self._tasks: list[asyncio.Task[None]] = []

    # --- lifecycle -----------------------------------------------------------------------

    def load_models(self) -> None:
        """Load all models. Call it before the start."""
        started = time.monotonic()
        self.transcriber.load()
        self.voices.load({name: self.plan.file(name, ".onnx") for name in self.plan.used_voices()},
                         self.plan.voice_roles())
        self.words.load()
        self.vad.load()
        log_watchdog.info("All models loaded in %.1f s", time.monotonic() - started)

    async def start(self) -> None:
        """Open the agent client and start the pipeline."""
        await self.agents.start()
        self._tasks.append(asyncio.get_running_loop().create_task(self._pipeline()))
        self._tasks.append(asyncio.get_running_loop().create_task(self._cleanup_recordings()))

    def start_session(self) -> None:
        """The front end joined the voice channel: a new recorded session starts (REQ-155)."""
        self.recorder.start()

    def end_session(self) -> None:
        """The front end left the voice channel: the recorded session ends."""
        self.recorder.end()

    async def _cleanup_recordings(self) -> None:
        """Delete old recorded sessions at the start and every SESSION_CLEANUP_INTERVAL (REQ-157)."""
        while True:
            try:
                await asyncio.to_thread(self.recorder.cleanup)
            except OSError as exc:
                log_watchdog.warning("Session recording: cleanup failed: %s", exc)
            await asyncio.sleep(CLEANUP_INTERVAL_S)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await self.agents.close()
        await self.transcriber.close()
        self._speech_worker.shutdown(wait=False, cancel_futures=True)

    # --- state -----------------------------------------------------------------------------

    @property
    def agent_working(self) -> bool:
        """The session of the current agent reports working."""
        return self.agents.state == SessionState.WORKING

    def _wanted_state(self) -> str:
        if self._speaking:
            return SPEAKING
        if self._pipeline_busy or self._agent_working:
            return WORKING
        return LISTENING

    def _update_state(self) -> None:
        new = self._wanted_state()
        if new == self.state:
            return
        if new == LISTENING:
            # Sound 1 plays first: the voice client listens only after it.
            if self._to_listening is None or self._to_listening.done():
                self._to_listening = asyncio.get_running_loop().create_task(self._listen_after_sound())
            return
        self._set_state(new)

    def _set_state(self, new: str) -> None:
        old, self.state = self.state, new
        log_feedback.debug("State %s -> %s", old, new)
        if new == LISTENING:
            self.reset_segmenters()
        self.front.on_state(new)

    async def _listen_after_sound(self) -> None:
        await self.feedback.sound(sounds.listen_sound())
        if self._wanted_state() == LISTENING and self.state != LISTENING:
            self._set_state(LISTENING)

    async def listen_sound(self) -> None:
        """Play sound 1: the voice client listens."""
        await self.feedback.sound(sounds.listen_sound())

    async def end_sound(self) -> None:
        """Play sound 2: the front end ended an utterance."""
        await self.feedback.sound(sounds.work_sound())

    # --- output ----------------------------------------------------------------------------

    def _gap_s(self, channel: str, default: float) -> float:
        """The gap of an output channel: the key outputs.<channel>.gap_s, or the default of the channel."""
        value = self.values.get(f"outputs.{channel}.gap_s", None)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

    async def _play(self, parts: AsyncIterator[Pcm]) -> None:
        async def audible() -> AsyncIterator[Pcm]:
            async for pcm in parts:
                if pcm.data:
                    yield pcm
        await self.front.play(audible())

    async def _speech_parts(self, text: str, language: str) -> AsyncIterator[Pcm]:
        """The parts of the speech of one sentence (REQ-034, REQ-154), made one by one on the speech worker."""
        if language not in self.voices.languages():
            language = next(iter(self.voices.languages()), language)
        method = str(self.values.get(f"feedback.multilingual.{language}.method", "none"))
        loop = asyncio.get_running_loop()
        makers = await loop.run_in_executor(self._speech_worker, sentence_parts, self.voices, self.words, text,
                                            language, method)
        for make in makers:
            yield await loop.run_in_executor(self._speech_worker, make)

    def _set_language(self, language: str) -> None:
        """The current language: the language of the last reply."""
        self.language = language
        self.feedback.language = language

    # --- audio input -----------------------------------------------------------------------

    def segmenter(self, speaker: str) -> Segmenter:
        """The segmenter of a speaker. The front end gives it 16 kHz mono PCM."""
        if speaker not in self._segmenters:
            stream = self.vad.stream()
            self._segmenters[speaker] = Segmenter(
                stream.is_speech,
                silence_timeout_ms=self.values.get_int("segmenter.silence_timeout_ms"),
                post_speech_ms=self.values.get_int("segmenter.post_speech_ms"),
                min_utterance_ms=self.values.get_int("segmenter.min_utterance_ms"),
                max_utterance_ms=self.values.get_int("segmenter.max_utterance_ms"),
                name=speaker, reset_vad=stream.reset, on_noise=self._dropped_as_noise)
            self._work_vad[speaker] = self.vad.stream()
            self._work_audio[speaker] = b""
            log_capture.debug("New speaker %s", speaker)
        return self._segmenters[speaker]

    def _dropped_as_noise(self, utterance: Utterance) -> None:
        """An utterance with too little speech: the session recording keeps its audio, for debugging."""
        self._record_input("discarded", "", None, utterance.audio)

    def segmenters(self) -> dict[str, Segmenter]:
        return dict(self._segmenters)

    def reset_segmenters(self) -> None:
        for segmenter in self._segmenters.values():
            segmenter.reset()

    def speech_while_working(self, speaker: str, pcm16k: bytes) -> None:
        """Audio of a speaker while the agent works: speech gives the latest status at once."""
        if self.state != WORKING or not self._agent_working or self._pipeline_busy:
            return
        self.segmenter(speaker)
        pending = self._work_audio[speaker] + pcm16k
        speech = False
        while len(pending) >= FRAME_BYTES:
            speech = self._work_vad[speaker].is_speech(pending[:FRAME_BYTES]) or speech
            pending = pending[FRAME_BYTES:]
        self._work_audio[speaker] = pending
        if speech:
            asyncio.get_running_loop().create_task(self.feedback.on_demand())

    def utterance(self, speaker: str, utterance: Utterance) -> bool:
        """A finished utterance. Return False if the voice client does not listen now."""
        if self.state != LISTENING:
            return False
        self.reset_segmenters()
        self._pipeline_busy = True
        self._update_state()
        self._jobs.put_nowait(Job(speaker, utterance=utterance))
        return True

    # --- typed commands ----------------------------------------------------------------------

    def typed(self, speaker: str, text: str, mode: str,
              on_queued: Callable[[bool], None] | None = None) -> asyncio.Future[bool]:
        """A typed command. It waits in the queue in each state.

        The future gives True when the agent accepted the command. ``on_queued(True)`` comes when
        the command starts to wait for the busy agent, ``on_queued(False)`` when it stops.
        """
        log_server.info("Typed command: %s", text)
        done: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pipeline_busy = True
        self._update_state()
        self._jobs.put_nowait(Job(speaker, text=text, mode=mode, on_queued=on_queued, done=done))
        return done

    # --- pipeline ----------------------------------------------------------------------------

    async def _pipeline(self) -> None:
        while True:
            job = await self._jobs.get()
            accepted = False
            try:
                if job.utterance is not None:
                    await self._voice_job(job)
                elif job.text is not None:
                    self._record_input("input", job.text, None)
                    accepted = await self._send(job.text, job.mode, job.on_queued)
            except Exception:  # noqa: BLE001 - one failure must not stop the voice client
                log_feedback.exception("The command failed in the voice client")
                await self.feedback.say(message("error", self.language))
            finally:
                if job.done is not None and not job.done.done():
                    job.done.set_result(accepted)
                self._pipeline_busy = False
                self._update_state()

    async def _voice_job(self, job: Job) -> None:
        if job.utterance is None:
            return
        audio = job.utterance.audio
        try:
            transcript = await self.transcriber.transcribe(audio)
        except TranscriptionError as exc:
            # The utterance is dropped. The speaker says it again.
            log_transcription.error("No transcription: %s", exc)
            self._record_input("input", "", None, audio, "")
            await self.feedback.say_key("error")
            return
        raw = transcript.text
        log_transcription.debug("Raw text (%s): %s", transcript.language, raw)
        models = {item.model: item.text for item in transcript.models}
        if job.utterance.speech_ms < self.values.get_int("transcription.agree_below_ms") \
                and not transcript.models_agree():
            # A short utterance for which the models write different texts is not reliable: nothing goes
            # to the agent.
            log_transcription.info("Discarded, %d ms of speech and the models do not agree: %s",
                                   job.utterance.speech_ms, json.dumps(models, ensure_ascii=False))
            self._record_input("discarded", "", transcript.language, audio, raw, models)
            await self._show_input(f"{NOT_SENT} {' / '.join(models.values())}", transcript.language)
            await self.feedback.say_key("too_short")
            return
        text = raw
        if self.values.get_bool("guard.enabled"):
            guarded = guard.apply(raw, self.values.get_str("guard.phrase"))
            if guarded is None:
                log_transcription.debug("Discarded, no guard phrase: %s", raw)
                self._record_input("discarded", "", transcript.language, audio, raw, models)
                await self.feedback.say_key("incomplete")
                return
            text = guarded
        self._record_input("input", text, transcript.language, audio, raw, models)
        if not text.strip():
            await self.feedback.say_key("no_command")
            return
        await self._show_input(text, transcript.language)
        if await self._send(text, "voice"):
            await self.feedback.sound(sounds.sent_sound())

    async def _show_input(self, text: str, language: str | None) -> None:
        """Give a spoken command as text to each channel that shows the conversation, e.g. a text channel."""
        await self.feedback.say(text, language, kind=OutputKind.INPUT)

    def _record_input(self, kind: str, text: str, language: str | None, audio: bytes | None = None,
                      raw_text: str | None = None, models: Mapping[str, str] | None = None) -> None:
        """Record an input of the current session. A failure of the recording does not stop the command."""
        try:
            self.recorder.input(kind, text, language, audio=audio, raw_text=raw_text, models=models)
        except OSError as exc:
            log_watchdog.warning("Session recording: %s", exc)

    def _delivery_text(self, reason: str, final: bool) -> str:
        """The reason of a delivery failure, then "please wait" or "delivery failed"."""
        return f"{message(reason, self.language)} {message('delivery_failed' if final else 'retrying', self.language)}"

    async def _send(self, text: str, mode: str, on_queued: Callable[[bool], None] | None = None) -> bool:
        """Send a command to the current agent. Return True if the agent accepted it.

        While the command waits, speak the reason every DELIVERY_NOTICE_INTERVAL. A typed command
        (``on_queued``) waits in a queue while the agent is busy.
        """
        def waiting(reason: str) -> None:
            asyncio.get_running_loop().create_task(self.feedback.say(self._delivery_text(reason, False)))

        self._delivering += 1
        try:
            command_id = await self.agents.send_command(text, mode, on_wait=waiting, on_queued=on_queued)
        except DeliveryFailed as exc:
            log_server.error("Command not sent: %s", exc)
            await self.feedback.say(self._delivery_text(exc.reason, True))
            return False
        finally:
            self._delivering -= 1
        self._current = (command_id, text)
        self._agent_working = True
        # The pipeline ends here. The state of the agent keeps the voice client in Working until the reply.
        return True

    # --- events of the agents ------------------------------------------------------------------

    async def _agent_connection(self, connected: bool) -> None:
        if connected:
            log_watchdog.info("Agent %s connected", self.agents.agent)
            self._unreachable_spoken = False
            return
        log_watchdog.warning("Agent %s not connected; connect again every %s s", self.agents.agent,
                             self.values.get("server.reconnect_s"))
        self._agent_working = False
        self.feedback.working(False)
        self._update_state()
        if not self._unreachable_spoken:
            self._unreachable_spoken = True
            # A command in delivery speaks the reason itself.
            if not self._delivering:
                asyncio.get_running_loop().create_task(self.feedback.say_key("unreachable"))

    async def _agent_event(self, event: Event) -> None:
        current = event.agent == self.agents.agent
        if isinstance(event, StateEvent):
            if current:
                working = event.state == SessionState.WORKING
                self._agent_working = working
                self.feedback.working(working)
                self._update_state()
        elif isinstance(event, StatusEvent):
            if current:
                status: JsonObject = {"kind": event.kind.value, "text": event.text}
                if event.language is not None:
                    status["language"] = event.language     # the language of the text, from the broker
                self.feedback.on_status(status)
        elif isinstance(event, ReplyEvent):
            if self.agents.is_kit_command(command_id=event.command_id):
                # The reply to the kit command is text only. It does not change the language.
                asyncio.get_running_loop().create_task(self.feedback.say(
                    event.message or message("empty_reply", event.language), event.language,
                    kind=OutputKind.KIT_REPLY))
            else:
                asyncio.get_running_loop().create_task(self._speak_reply(event))
        elif isinstance(event, LogEvent):
            self.front.on_agent_log(event)
            # An ERROR line of the current agent is also a status for the cues. Other levels are never spoken.
            if event.level.value == "ERROR" and current:
                self.feedback.on_status({"kind": "error", "text": event.message})
        elif isinstance(event, NoticeEvent):
            # A notice of the broker stream about another agent is not given.
            if current or event.session is not None:
                if event.kind is NoticeKind.BACKGROUND_RESULT and event.language in self.voices.languages():
                    self._set_language(event.language)      # like a reply
                asyncio.get_running_loop().create_task(self._speak(event.text, event.language, OutputKind.NOTICE))
            if self._current and event.command_id == self._current[0] and event.kind in END_NOTICES:
                self._current = None

    async def _speak(self, text: str, language: str | None = None, kind: OutputKind = OutputKind.MESSAGE) -> None:
        self._speaking += 1
        self._update_state()
        try:
            await self.feedback.say(text, language, kind=kind)
        finally:
            self._speaking -= 1
            self._update_state()

    async def _speak_reply(self, event: ReplyEvent) -> None:
        self._speaking += 1
        self._update_state()
        try:
            language = event.language
            if language in self.voices.languages():
                self._set_language(language)
            text = event.message or message("empty_reply", language)
            await self.feedback.say(text, language, kind=OutputKind.REPLY)
            if self._current and event.command_id == self._current[0]:
                self._current = None
        finally:
            self._speaking -= 1
            self._update_state()

    # --- status ------------------------------------------------------------------------------

    def status_lines(self) -> list[str]:
        """The status of the voice client for a status view."""
        files = []
        for name in self.plan.names():
            folder = self.plan.folder(name)
            size = sum(p.stat().st_size for p in folder.rglob("*")
                       if p.is_file() and not p.name.endswith((".done", ".download"))) if folder.is_dir() else 0
            files.append(f"{name} ({size // (1024 * 1024)} MB)" if size else f"{name} (missing)")
        levels = logs.levels_now(settings.COMPONENTS)
        return [
            f"uptime: {int(time.monotonic() - self.started)} s",
            f"git commit: {self.commit}",
            f"state: {self.state}",
            f"language: {self.language}",
            f"free memory: {gitinfo.free_memory_mb()} MB",
            "model files: " + ", ".join(files),
            "log levels: " + ", ".join(f"{c} {levels[c]}" for c in settings.COMPONENTS),
        ]


# --- start of a process ----------------------------------------------------------------------

def fetch_models(conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore) -> int:
    """Download the missing model files. Return 0, or 1 if a file is not available."""
    plan = ModelPlan(conf.get, settings.MODELS_DIR)
    try:
        asyncio.run(downloader.fetch_all(conf.get("models"), plan.names(), settings.MODELS_DIR,
                                         token=store.get_secret(vault=creds.vault, system=creds.hf_token.system,
                                                                key=creds.hf_token.key)))
    except (downloader.DownloadError, OSError) as exc:
        log_watchdog.error("Models not available: %s", exc)
        return 1
    return 0


def download_main() -> int:
    """Only the model download."""
    try:
        conf = settings.load()
    except cfg.ConfigError as exc:
        print(f"error {exc}", file=sys.stderr)
        return 1
    logs.setup(conf.get_str_map("logging.levels"), settings.LOG_FILE, settings.COMPONENTS)
    logs.add_handler(logging.StreamHandler(sys.stdout))
    try:
        creds = from_config(conf)
        store = open_store(creds)
    except CredentialStoreError as exc:
        log_watchdog.error("Start failed: %s", exc)
        return 1
    return fetch_models(conf, creds, store)


def prepare(load: Callable[[], cfg.ConfigFile] = settings.load,
            front_refs: Callable[[cfg.ConfigFile], Sequence[SecretRef]] | None = None,
            ) -> tuple[cfg.ConfigFile, Credentials, CredentialStore] | None:
    """Load the configuration and the secrets, set up the logs and fetch the models. None: the start failed.

    ``load`` loads the configuration of the process. ``front_refs`` gives the secret references of a
    front end from the configuration. The store preloads them too.
    """
    try:
        conf = load()
        settings.ca_file(conf.get_str("server.ca_file"))
    except cfg.ConfigError as exc:
        logs.setup({}, settings.LOG_FILE, settings.COMPONENTS)
        logs.get("watchdog").error("Configuration: %s", exc)
        return None
    logs.setup(conf.get_str_map("logging.levels"), settings.LOG_FILE, settings.COMPONENTS)
    try:
        creds = from_config(conf)
        store = open_store(creds, front_refs(conf) if front_refs is not None else ())
    except CredentialStoreError as exc:
        log_watchdog.error("Start failed: %s", exc)
        return None
    if fetch_models(conf, creds, store) != 0:
        return None
    return conf, creds, store


__all__ = ["FrontEnd", "LISTENING", "SPEAKING", "VoiceClient", "WORKING", "download_main", "fetch_models", "prepare"]
