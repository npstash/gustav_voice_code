"""The shared part of the voice client: what all conversations of the process use together.

It holds the configuration, the models, the one speech worker, the transcriber, the broker link, the database
and the users. It knows no conversation and no front end.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor

from gustav_agent_broker_client import BrokerEvent, LogEvent

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import gitinfo, logs, settings, speech_filters
from gustav_voice_code_voice_client.accounts import AccountStore
from gustav_voice_code_voice_client.agent_client import AgentSettings, BrokerLink
from gustav_voice_code_voice_client.credentials import CredentialStore, Credentials
from gustav_voice_code_voice_client.database import Database, DatabaseLogin
from gustav_voice_code_voice_client.history import HistoryStore
from gustav_voice_code_voice_client.languages import VoicePair
from gustav_voice_code_voice_client.login_limit import LoginLimit, RefusedLoginLog
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.plan import ModelPlan
from gustav_voice_code_voice_client.schema import SCHEMA_UPDATES
from gustav_voice_code_voice_client.speech import Engines, Speech, VoiceActivity, VoiceSynthesizer, sentence_parts
from gustav_voice_code_voice_client.spoken_text import SpokenText
from gustav_voice_code_voice_client.multilingual import WordFrequency
from gustav_voice_code_voice_client.transcriber import AudioServiceTranscriber, Transcriber
from gustav_voice_code_voice_client.user_settings import UserSettings
from gustav_voice_code_voice_client.users import Users
from gustav_voice_code_voice_client.web import WebServer

log_watchdog = logs.get("watchdog")

type AgentLogListener = Callable[[LogEvent], None]

# The front ends of the process itself that can log in a user with the Discord flag without a password.
PASSWORDLESS_FRONT_ENDS = frozenset({"discord"})


class SharedPart:
    """The models, the speech worker, the transcriber, the broker link, the configuration, the database, the users
    and the web server.

    ``at_restart(key)`` tells if a key applies only after a restart. ``check(conf)`` raises ConfigError for a
    configuration that stops the next start. ``release(user_id)`` removes the data of a deleted user outside the
    database. ``engines`` gives the engines and the sounds; without it, the
    shared part makes Piper, Silero and the sounds of the service.
    """

    def __init__(self, conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore,
                 at_restart: Callable[[str], bool] = settings.applies_at_restart, *,
                 release: Callable[[str], Awaitable[None]],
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
            self.values.get_str("transcription.service_url"), self.values.get_str("transcription.model"))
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
        self.database = Database(updates=SCHEMA_UPDATES, login=DatabaseLogin(
            host=self.values.get_str("database.host"), port=self.values.get_int("database.port"),
            name=self.values.get_str("database.name"), role=self.values.get_str("database.role"),
            password=store.get_secret(vault=creds.vault, system=creds.database_password.system,
                                      key=creds.database_password.key)))
        self.history = HistoryStore(database=self.database)
        self._admin_password = store.get_secret(vault=creds.vault, system=creds.admin_password.system,
                                                key=creds.admin_password.key)
        self.refused_logins = RefusedLoginLog()
        self.users = Users(
            AccountStore(database=self.database), policy=lambda: settings.password_policy(conf=conf),
            limit=LoginLimit(attempts_max=self.values.get_int("login.attempts_max"),
                             block_s=self.values.get_float("login.block_min") * 60,
                             user_attempts_max=self.values.get_int("login.user_attempts_max"),
                             known=lambda username: self.users.known(username=username)),
            release=release, refused=self.refused_logins, passwordless=PASSWORDLESS_FRONT_ENDS)
        self.user_settings = UserSettings(
            users=self.users, languages=self.languages, link=self.link, agents=self.agent_settings,
            default_agent=lambda: self.values.get_str("agents.default"))
        self.web = WebServer(trusted_proxies=settings.trusted_proxies(conf=conf), refused=self.refused_logins)
        self._agent_log_listeners: list[AgentLogListener] = []

    def agent_settings(self) -> AgentSettings:
        """The service settings of a new session and of a new chat."""
        return settings.agent_settings(self.values.get_str, self.values.get)

    async def open_stores(self) -> None:
        """Wait for the database, then read the accounts."""
        await self.database.open()
        await self.users.start(admin_password=self._admin_password)

    # --- models and speech -------------------------------------------------------------------

    def load_models(self) -> None:
        """Load all models one time. Call it before the start."""
        started = time.monotonic()
        self.transcriber.load()
        self.voices.load({name: self.plan.file(name, ".onnx") for name in self.plan.used_voices()})
        self.words.load()
        self.vad.load()
        log_watchdog.info("All models loaded in %.1f s", time.monotonic() - started)

    def sound(self, number: int) -> Pcm:
        """The PCM of sound 1 or 2."""
        return self.sounds[number]

    def speech_language(self, language: str) -> str:
        """The language of the voice for a text: ``language``, or the first language with a voice."""
        return language if language in self.languages.voice_pairs else self.languages.languages[0]

    def spoken_text(self, text: str, language: str, fallback: str) -> SpokenText:
        """The spoken text of a reply or a notice: the text after the speech filters of SPEECH_FILTERS, with its map
        to ``text``.

        ``language``: the language of the text; ``fallback``: the language of the phrases when the language has
        no phrases, e.g. the current language of the conversation.
        """
        names = cfg.as_str_list("speech.filters", self.values.get("speech.filters"))
        phrases = self.languages.phrases
        phrase_language = language if language in phrases.languages() else fallback
        context = speech_filters.FilterContext(
            language=language, code_omitted=phrases.text(key="code_omitted", language=phrase_language))
        return speech_filters.SpeechFilters.of(names).apply(text=text, context=context)

    async def speech(self, text: str, pair: VoicePair) -> AsyncIterator[Speech]:
        """The parts of the speech of one sentence with a voice pair, made one by one on the speech worker.

        The next part enters the queue of the worker only after the part before is made. Thus the parts of
        two conversations alternate.
        """
        loop = asyncio.get_running_loop()
        makers = await loop.run_in_executor(self._speech_worker, sentence_parts, self.voices, self.words, text,
                                            pair, self.languages.split)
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
        await self.web.stop()
        await self.users.close()
        self.refused_logins.close()
        await self.link.close()
        await self.transcriber.close()
        await self.database.close()
        self._speech_worker.shutdown(wait=False, cancel_futures=True)
