"""The shared part of the voice client: what all conversations of the process use together.

It holds the configuration, the models, the one speech worker, the transcriber, the broker link and the
state file. It knows no conversation and no front end.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor

from gustav_agent_broker_client import BrokerEvent, LogEvent

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import gitinfo, logs, settings, speech_filters
from gustav_voice_code_voice_client.agent_client import BrokerLink
from gustav_voice_code_voice_client.credentials import CredentialStore, Credentials
from gustav_voice_code_voice_client.history import HistoryStore
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.plan import ModelPlan
from gustav_voice_code_voice_client.speech import Engines, Speech, VoiceActivity, VoiceSynthesizer, sentence_parts
from gustav_voice_code_voice_client.multilingual import WordFrequency
from gustav_voice_code_voice_client.state import StateFile
from gustav_voice_code_voice_client.transcriber import AudioServiceTranscriber, Transcriber

log_watchdog = logs.get("watchdog")

type AgentLogListener = Callable[[LogEvent], None]


class SharedPart:
    """The models, the speech worker, the transcriber, the broker link, the configuration and the state file.

    ``at_restart(key)`` tells if a key applies only after a restart. ``check(conf)`` raises ConfigError for a
    configuration that stops the next start. ``engines`` gives the engines and the sounds; without it, the
    shared part makes Piper, Silero and the sounds of the service.
    """

    def __init__(self, conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore,
                 at_restart: Callable[[str], bool] = settings.applies_at_restart, *,
                 check: Callable[[cfg.ConfigFile], None] = settings.check_models,
                 engines: Engines | None = None):
        self.conf = conf
        self.at_restart = at_restart
        self.check = check
        # The keys that apply only after a restart keep their start values.
        self.values = cfg.StartValues(conf, at_restart)
        self.languages = settings.load_languages()
        self.plan = ModelPlan(conf_get=self.values.get, models_dir=settings.MODELS_DIR, languages=self.languages)
        self.messages = self.languages.messages
        self.transcriber: Transcriber = AudioServiceTranscriber(
            self.values.get_str("transcription.service_url"), self.values.get_str("transcription.model"),
            self.languages.prompt())
        if engines is None:
            from gustav_voice_code_voice_client.engines import default_engines

            engines = default_engines(threads=self.values.get_int("feedback.speech_threads"),
                                      noise_w=self.values.get_float("feedback.speech_noise_w"),
                                      languages=self.languages.languages,
                                      vad_model=self.plan.file(self.plan.vad_name(), ".onnx"),
                                      vad_threshold=self.values.get_float("segmenter.vad_threshold"))
        self.voices: VoiceSynthesizer = engines.voices
        self.words: WordFrequency = engines.words
        self.vad: VoiceActivity = engines.vad
        self.sounds = dict(engines.sounds)
        # One worker thread makes the speech of all conversations, one part at a time.
        self._speech_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speech")
        self.started = time.monotonic()
        self.commit = gitinfo.git_commit(settings.PROJECT)
        self.link = BrokerLink.http(
            url=self.values.get_str("server.url"),
            username=store.get_secret(vault=creds.vault, system=creds.broker_username.system,
                                      key=creds.broker_username.key),
            password=store.get_secret(vault=creds.vault, system=creds.broker_password.system,
                                      key=creds.broker_password.key),
            client_id=self.values.get_str("server.client_id"),
            reconnect_s=self.values.get_float("server.reconnect_s"))
        self.link.subscribe(self._broker_event)
        self.state_file = StateFile(settings.STATE_FILE)
        self.history = HistoryStore(path=settings.HISTORY_FILE)
        self.restart_requested = False
        self._agent_log_listeners: list[AgentLogListener] = []

    # --- models and speech -------------------------------------------------------------------

    def load_models(self) -> None:
        """Load all models one time. Call it before the start."""
        started = time.monotonic()
        self.transcriber.load()
        self.voices.load({name: self.plan.file(name, ".onnx") for name in self.plan.used_voices()},
                         self.plan.voice_roles())
        self.words.load()
        self.vad.load()
        log_watchdog.info("All models loaded in %.1f s", time.monotonic() - started)

    def sound(self, number: int) -> Pcm:
        """The PCM of sound 1 or 2."""
        return self.sounds[number]

    def speech_language(self, language: str) -> str:
        """The language of the voice for a text: ``language``, or the first language with a voice."""
        if language in self.voices.languages():
            return language
        return next(iter(self.voices.languages()), language)

    def _method(self, language: str) -> str:
        voices = self.languages.sentences.get(language)
        return voices.method if voices is not None else "none"

    def spoken_text(self, text: str, language: str, fallback: str) -> str:
        """The spoken text of a reply or a notice: the text after the speech filters of SPEECH_FILTERS (REQ-197).

        ``language``: the language of the text; ``fallback``: the language of the phrases when the language has
        no phrases, e.g. the current language of the conversation.
        """
        names = cfg.as_str_list("speech.filters", self.values.get("speech.filters"))
        phrases = self.languages.phrases
        phrase_language = language if language in phrases.languages() else fallback
        context = speech_filters.FilterContext(
            language=language, code_omitted=phrases.text(key="code_omitted", language=phrase_language))
        return speech_filters.SpeechFilters.of(names).apply(text=text, context=context)

    async def speech(self, text: str, language: str) -> AsyncIterator[Speech]:
        """The parts of the speech of one sentence (REQ-034, REQ-154), made one by one on the speech worker.

        The next part enters the queue of the worker only after the part before is made. Thus the parts of
        two conversations alternate.
        """
        language = self.speech_language(language=language)
        loop = asyncio.get_running_loop()
        makers = await loop.run_in_executor(self._speech_worker, sentence_parts, self.voices, self.words, text,
                                            language, self._method(language=language), self.languages.split)
        for make in makers:
            yield await loop.run_in_executor(self._speech_worker, make)

    # --- log lines of the agents ---------------------------------------------------------------

    def on_agent_log(self, listener: AgentLogListener) -> None:
        """Give each log line of an agent to the listener. The line is not in the log of the voice client."""
        self._agent_log_listeners.append(listener)

    def _broker_event(self, event: BrokerEvent) -> None:
        if isinstance(event, LogEvent):
            for listener in self._agent_log_listeners:
                listener(event)

    # --- process -------------------------------------------------------------------------------

    def request_restart(self) -> None:
        """Restart bot: the front end that ran the command sends its answer, then the process ends."""
        self.restart_requested = True

    def gap_s(self, channel: str, default: float) -> float:
        """The gap of an output channel: the key outputs.<channel>.gap_s, or the default of the channel."""
        value = self.values.get(f"outputs.{channel}.gap_s", None)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

    def status_lines(self) -> list[str]:
        """The status of the process for a status view."""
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
            f"free memory: {gitinfo.free_memory_mb()} MB",
            "model files: " + ", ".join(files),
            "log levels: " + ", ".join(f"{c} {levels[c]}" for c in settings.COMPONENTS),
        ]

    async def close_shared(self) -> None:
        await self.link.close()
        await self.transcriber.close()
        await self.history.close()
        self._speech_worker.shutdown(wait=False, cancel_futures=True)
