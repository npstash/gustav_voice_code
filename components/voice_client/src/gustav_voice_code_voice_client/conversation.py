"""The conversation part of the voice client: the work for one front end and one user.

A conversation has four states: Listening, Transcribing, Working and Speaking. It has its own command queue, outputs,
current language, agent selection, history and recordings. The front end gives it the audio of each speaker
through the segmenter helper, the finished utterances, the typed commands and the commands of the command
list. The conversation gives the front end the audio to play and its states. The front end gives its own
output channels, e.g. a text channel. A conversation stays when its connection ends. It takes input only while it
has a session of its user.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from gustav_agent_broker_client import (Chat, ChatEvent, LogEvent, NoticeEvent, NoticeKind, ReplyEvent, SessionState,
                                        StateEvent, StatusEvent)

from gustav_voice_code_voice_client import filters, guard, logs, settings
from gustav_voice_code_voice_client.agent_client import AgentClient, DeliveryFailed, Event
from gustav_voice_code_voice_client.commands import Commands
from gustav_voice_code_voice_client.context_terms import TermRules, context_terms
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.feedback import Feedback, SpeechChannel
from gustav_voice_code_voice_client.history import HistoryChannel, HistoryEntry
from gustav_voice_code_voice_client.jsontypes import JsonObject, clean_text
from gustav_voice_code_voice_client.outputs import (TEXT_MODE, VOICE_MODE, Output, OutputChannel, OutputKind,
                                                    Outputs)
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.recording import Recorder, RecordingChannel
from gustav_voice_code_voice_client.segmenter import FRAME_BYTES, Segmenter, Utterance
from gustav_voice_code_voice_client.shared import SharedPart
from gustav_voice_code_voice_client.speech import LISTEN_SOUND, WORK_SOUND, Speech, SpeechDetector
from gustav_voice_code_voice_client.state import ConversationState, conversation_key
from gustav_voice_code_voice_client.timing import SpokenWord
from gustav_voice_code_voice_client.transcriber import TranscriptionError
from gustav_voice_code_voice_client.user_settings import UserSetting
from gustav_voice_code_voice_client.users import SessionEndedError, UserSession

log_watchdog = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_transcription = logs.get("transcription")
log_feedback = logs.get("feedback")
log_server = logs.get("server_client")

LISTENING, TRANSCRIBING, WORKING, SPEAKING = "Listening", "Transcribing", "Working", "Speaking"
RECORDING_STATES = frozenset({LISTENING, TRANSCRIBING})    # the states in which the conversation records speech
END_NOTICES = ("command_failed", "command_dropped", "lifecycle")


class ReplayRefused(Exception):
    """A replay cannot start."""


class UnknownEntry(ReplayRefused):
    """The history of the conversation has no such entry."""


class SpeechOff(ReplayRefused):
    """A hold is active, or the conversation has no voice connection."""


@dataclass(frozen=True)
class Replay:
    """A history entry that is spoken again, or waits for it."""
    entry_id: int
    output: Output
    task: asyncio.Task[None]


class FrontEnd(Protocol):
    """What a conversation gives to its front end."""

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        """Play the mono PCM parts of one output as one stream, without pauses between them.

        The next part can come later than the end of the part before: then the stream plays silence until
        it comes. Return when the playback of the last part ends. A cancel of the call is the start of a hold
        or the stop of a replay: a front end that uses them stops the playback at once.
        """

    def output_channels(self) -> Sequence[OutputChannel]:
        """The output channels of the front end, e.g. a text channel. The conversation adds its own channels."""

    def on_state(self, state: str) -> None:
        """The state changed: Listening, Transcribing, Working or Speaking."""

    def on_agent(self) -> None:
        """The current agent, its state, the current agent chat, the latest status, the hold or the
        replay changed."""

    def on_speech_timing(self, entry: int, words: Sequence[SpokenWord]) -> None:
        """One sentence of the speech of the history entry ``entry`` is made, before it plays: the times of its
        words. Also for a replay of the entry."""

    def on_session_end(self, reason: str) -> None:
        """The session of the user ended: the voice connection ended too, and the conversation takes no input until
        it gets a new session."""


@dataclass
class Job:
    speaker: str
    utterance: Utterance | None = None
    text: str | None = None                                   # a typed command
    mode: str = TEXT_MODE
    on_queued: Callable[[bool], None] | None = None           # a typed command waits for the busy agent
    on_failed: Callable[[str], None] | None = None            # the reason of a failed delivery
    done: asyncio.Future[bool] | None = None                  # True: the agent accepted the typed command


@dataclass(frozen=True)
class ReplyTerms:
    """The context terms of the last reply, and the agent and the agent chat of that reply."""

    agent: str
    chat: str | None
    terms: tuple[str, ...]


class Conversation:
    """The conversation of one front end and one user. ``user_id`` is also its user at the Agent Broker.

    ``history``: the history store is on. ``settings_command``: the commands have the command Settings. An ERROR log
    line of the current agent is a status cue only for an administrator: it names no agent session, and can come from
    the work of another user.
    """

    def __init__(self, shared: SharedPart, *, front_end: str, user_id: str, front: FrontEnd, history: bool,
                 settings_command: bool):
        self.shared = shared
        self.front_end = front_end
        self.user_id = user_id
        self.key = conversation_key(front_end=front_end, user_id=user_id)
        self.front = front
        self.values = shared.values
        self._session: UserSession | None = None
        self._reply_language: str | None = None     # the language of the last reply
        self.connected = False
        self.agents = AgentClient(
            shared.link, ConversationState(database=shared.database, front_end=front_end, user_id=user_id),
            self.values.get_str("agents.default"), shared.agent_settings, user_id=user_id,
            first_agent=lambda: shared.user_settings.agent(user_id=user_id),
            model=lambda agent, models: shared.user_settings.model(user_id=user_id, agent=agent, models=models),
            on_event=self._agent_event, on_connection=self._agent_connection)
        self.agents.on_change = self._agent_changed
        self.recorder = Recorder(
            settings.RECORDINGS_DIR, user_id, self._is_recorded,
            lambda: self.agents.session_id, lambda: self.agents.chat_id, conversation=self.key)
        self._voice = SpeechChannel(play=self._play, parts=self._speech, connected=lambda: self.connected,
                                    on_sentence=self._sentence_made, on_spoken=self._speech_ended)
        self.outputs = Outputs(shared.gap_s, speech_channel=self._voice.id, on_speech=self._update_state)
        self.outputs.add(self._voice)
        self.outputs.add(RecordingChannel(self.recorder))
        self.history = shared.history if history else None
        if self.history is not None:
            self.outputs.add(HistoryChannel(store=self.history, front_end=front_end, user_id=user_id,
                                            agent_session=lambda: self.agents.session_id,
                                            agent_chat=lambda: self.agents.chat_id))
        for channel in front.output_channels():
            self.outputs.add(channel)
        self.feedback = Feedback(self.outputs,
                                 first_s=lambda: self.values.get_float("feedback.narration_first_s"),
                                 interval_s=lambda: self.values.get_float("feedback.narration_interval_s"),
                                 cooldown_s=lambda: self.values.get_float("feedback.status_cooldown_s"),
                                 language=lambda: self.language)
        self.commands = Commands(agents=self.agents, user_settings=shared.user_settings,
                                 username=lambda: self.username, status=self.status_lines,
                                 chat_list_max=lambda: self.values.get_int("agents.chat_list_max"),
                                 settings_command=settings_command, permitted=self._need_session)

        self._segmenters: dict[str, Segmenter] = {}
        self._work_vad: dict[str, SpeechDetector] = {}  # speech while the agent works: one detector for each speaker
        self._work_audio: dict[str, bytes] = {}
        self._jobs: asyncio.Queue[Job] = asyncio.Queue()
        self._job: Job | None = None          # the job that the pipeline runs now
        self._pipeline_busy = False
        self._typed_waiting = 0               # typed commands in the queue
        self._transcribing = 0                # utterances in the queue or in the transcription
        self._agent_working = False
        self.state = LISTENING
        self._current: tuple[str, str] | None = None     # (command ID, text)
        self._unreachable_spoken = False
        self._to_listening: asyncio.Task[None] | None = None    # sound 1, then the state Listening
        self._replay: Replay | None = None
        self._replay_asked: int | None = None    # the entry of a replay that waits for the history store
        self._replay_calls = 0                   # a later call replaces a replay that waits for the history store
        self._delivering = 0                 # commands in delivery
        self._tasks: list[asyncio.Task[None]] = []
        self._sounds: set[asyncio.Task[None]] = set()     # sounds that play while the pipeline goes on
        self._timings: set[asyncio.Task[None]] = set()    # the words of a speech on their way to the history
        self._closed = False               # then no word times go to the front end
        self._started = False
        self._start_failed = False         # then each command is refused until the next start
        self._guard_enabled: bool | None = None     # the guard of the connection; None: the configuration
        self._reply_terms: ReplyTerms | None = None     # the context terms of the prompt (REQ-022)

    # --- the user and its session -----------------------------------------------------------

    @property
    def username(self) -> str:
        return self.shared.users.username(user_id=self.user_id)

    @property
    def language(self) -> str:
        """The current language: the language of the last reply, else the start language of the user."""
        return self._reply_language or self.shared.user_settings.start_language(user_id=self.user_id)

    @property
    def has_session(self) -> bool:
        """The user is logged in at the front end: the conversation takes input."""
        return self._session is not None

    def _need_session(self) -> UserSession:
        if self._session is None:
            raise SessionEndedError("The session of the user ended. Log in again.")
        return self._session

    def take_session(self, session: UserSession) -> None:
        """The user logged in: this session replaces the earlier one."""
        if session is self._session:
            return
        self._session = session
        session.on_end(lambda reason: self._session_ended(session=session, reason=reason))

    def _session_ended(self, session: UserSession, reason: str) -> None:
        if session is not self._session:
            return
        self.end_connection()
        self._session = None
        self.front.on_session_end(reason=reason)

    def _is_recorded(self) -> bool:
        """RECORDING_USERS has the user."""
        return self.username in self.values.get_list("debug.recording.users")

    async def list_settings(self) -> list[UserSetting]:
        """The settings of the user. Raise SessionEndedError without a session."""
        self._need_session()
        return await self.shared.user_settings.list_settings(user_id=self.user_id)

    async def change_setting(self, name: str, value: str | None) -> UserSetting:
        """Change a setting of the user; None: back to the default. Raise SettingRefusedError,
        DatabaseUnavailableError or SessionEndedError."""
        self._need_session()
        return await self.shared.user_settings.change(user_id=self.user_id, name=name, value=value)

    async def change_password(self, current: str, new: str) -> None:
        """Change the password of the user, and end each other session of the user. Raises as
        ``Users.change_password``."""
        await self.shared.users.change_password(session=self._need_session(), current=current, new=new)

    # --- lifecycle -----------------------------------------------------------------------

    async def start(self) -> None:
        """Read the stored entry, take the agent session and start the pipeline. One time.

        After an error, a second call starts again.
        """
        if self._started:
            return
        self._started = True
        self._start_failed = False
        try:
            await self.agents.start()
        except BaseException:
            self._started = False
            self._start_failed = True
            self._refuse_jobs()
            raise
        self._tasks.append(asyncio.get_running_loop().create_task(self._pipeline()))

    def _refuse_jobs(self) -> None:
        """The start failed: nothing runs the commands that wait. The conversation does not stay in Working."""
        while not self._jobs.empty():
            job = self._jobs.get_nowait()
            if job.on_failed is not None:
                job.on_failed("unreachable")
            if job.done is not None and not job.done.done():
                job.done.set_result(False)
        self._typed_waiting = 0
        self._pipeline_busy = False
        self._update_state()

    async def close(self) -> None:
        self._closed = True
        for task in [*self._tasks, *self._sounds, *self._timings]:
            task.cancel()
        self._tasks.clear()
        self._sounds.clear()
        self._timings.clear()
        await self.agents.close()

    # --- connection ------------------------------------------------------------------------

    def start_connection(self) -> None:
        """A voice connection of the conversation starts, e.g. the front end joined the voice channel or the
        room. A new recording starts. Raise SessionEndedError without a session."""
        self._need_session()
        self.connected = True
        self.recorder.start()
        log_capture.info("Connection of %s starts", self.key)

    def end_connection(self) -> None:
        """The voice connection ends. The recording, a hold, the guard value and a replay end. The utterances that wait are
        discarded. The conversation stays."""
        if not self.connected:
            return
        self._drop_replay()
        self._voice.hold(active=False)
        self._guard_enabled = None
        self.connected = False
        self.reset_segmenters()
        for job in self._drain_jobs():
            if job.utterance is None:
                self._jobs.put_nowait(job)
            else:
                self._record_input(kind="discarded", text="", language=None, audio=job.utterance.audio)
        self.recorder.end()
        log_capture.info("Connection of %s ends", self.key)
        self._update_state()

    # --- hold ------------------------------------------------------------------------------

    @property
    def held(self) -> bool:
        """A hold of the speech is active."""
        return self._voice.held

    def hold(self, active: bool) -> None:
        """Start or end a hold of the speech of this connection, e.g. for the time of a phone call.

        During a hold, the conversation plays nothing. It cuts the output that plays, and drops each output that
        waits or comes. It does not speak a dropped output after the hold. A replay ends.
        Each other output channel gets each output at once. The state is never Speaking. A repeated value
        changes nothing. Without a voice connection, the call changes nothing.
        """
        if not self.connected or active == self._voice.held:
            return
        log_feedback.debug("Hold of the speech of %s %s", self.key, "starts" if active else "ends")
        state = self.state
        self._drop_replay()
        self._voice.hold(active=active)
        self._update_state()
        if self.state == state:
            self.front.on_agent()               # a new state tells the hold too

    # --- guard -----------------------------------------------------------------------------

    def set_guard(self, *, enabled: bool | None) -> None:
        """Turn the guard of this connection on or off, from the next utterance. None: the value of the
        configuration. The end of the connection clears the value."""
        if enabled != self._guard_enabled:
            log_transcription.info("Guard of %s: enabled %s", self.key,
                                   "from the configuration" if enabled is None else enabled)
        self._guard_enabled = enabled

    def _guard_values(self) -> tuple[bool, str]:
        """The guard values that apply now: enabled, and the phrase of the user."""
        enabled = self.values.get_bool("guard.enabled") if self._guard_enabled is None else self._guard_enabled
        return enabled, self.shared.user_settings.guard_phrase(user_id=self.user_id)

    # --- replay ----------------------------------------------------------------------------

    @property
    def replayed_entry(self) -> int | None:
        """The ID of the history entry that is spoken again now, or waits for it."""
        return self._replay.entry_id if self._replay is not None else None

    async def start_replay(self, entry_id: int) -> None:
        """Speak a history entry again. Return when it is in the queue of the speech.

        It waits for the outputs before it, as each output does. Only the speech gets it: it is no new
        conversation entry. A replay of another entry ends. A second start of the same replay changes nothing.
        """
        if not self.connected or self._voice.held:
            raise SpeechOff("the speech of the conversation is off")
        if entry_id in (self.replayed_entry, self._replay_asked):
            return
        self._replay_calls += 1
        call = self._replay_calls
        self._replay_asked = entry_id
        entry = None
        try:
            if self.history is not None:
                entry = await self.history.entry(front_end=self.front_end, user_id=self.user_id, entry_id=entry_id)
        finally:
            if call == self._replay_calls:
                self._replay_asked = None
        if entry is None or not entry.text.strip():
            raise UnknownEntry(f"the history has no text with the ID {entry_id}")
        if call != self._replay_calls:
            return                              # a stop, a hold or another replay came during the read
        self._drop_replay()
        log_feedback.debug("Replay of the entry %d of %s", entry_id, self.key)
        language = entry.language or self.language
        stored: asyncio.Future[int | None] = asyncio.get_running_loop().create_future()
        stored.set_result(entry.id)
        # The speech filters of now make the spoken text again from the text of the entry.
        output = Output(kind=OutputKind.REPLY, text=entry.text, language=language, agent=entry.agent, entry=stored,
                        spoken_text=self.shared.spoken_text(text=entry.text, language=language,
                                                            fallback=self.language))
        task = asyncio.get_running_loop().create_task(self.outputs.send(output, only=self._voice.id))
        self._replay = Replay(entry_id=entry_id, output=output, task=task)
        task.add_done_callback(self._replay_ended)
        self._update_state()
        self.front.on_agent()

    def stop_replay(self, entry_id: int) -> None:
        """Stop the replay of an entry, also one that waits. Without such a replay, the call changes nothing."""
        if entry_id in (self.replayed_entry, self._replay_asked):
            self._drop_replay()
            self.front.on_agent()

    def _drop_replay(self) -> None:
        self._replay_calls += 1
        self._replay_asked = None
        replay, self._replay = self._replay, None
        if replay is not None:
            replay.task.cancel()
            self._voice.drop(output=replay.output)

    def _replay_ended(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and task.exception() is not None:
            log_feedback.error("A replay of %s failed", self.key, exc_info=task.exception())
        if self._replay is not None and self._replay.task is task:
            self._replay = None
            self.front.on_agent()
        self._update_state()

    # --- state -----------------------------------------------------------------------------

    @property
    def agent_working(self) -> bool:
        """The session of the current agent reports working."""
        return self.agents.state == SessionState.WORKING

    def _wanted_state(self) -> str:
        if self.outputs.speaking and not self._voice.held:
            return SPEAKING
        if self._pipeline_busy or self._agent_working:
            return WORKING
        if self._transcribing:
            return TRANSCRIBING
        return LISTENING

    def _update_state(self) -> None:
        new = self._wanted_state()
        if new == self.state:
            return
        if new == LISTENING and (self._voice.held or self.state == TRANSCRIBING):
            # A hold drops sound 1: the state does not wait for it. After a transcription that gave no command,
            # the recording goes on: no sound 1.
            self._set_state(new)
            return
        if new == LISTENING:
            # Sound 1 plays first: the voice client listens only after it.
            if self._to_listening is None or self._to_listening.done():
                self._to_listening = asyncio.get_running_loop().create_task(self._listen_after_sound())
            return
        self._set_state(new)

    def _set_state(self, new: str) -> None:
        old, self.state = self.state, new
        log_feedback.debug("State of %s: %s -> %s", self.key, old, new)
        if new == LISTENING and old != TRANSCRIBING:
            self.reset_segmenters()
        self.front.on_state(new)

    async def _listen_after_sound(self) -> None:
        await self.listen_sound()
        if self._wanted_state() == LISTENING and self.state != LISTENING:
            self._set_state(LISTENING)

    async def listen_sound(self) -> None:
        """Play sound 1: the voice client listens."""
        await self.feedback.sound(pcm=self.shared.sound(number=LISTEN_SOUND))

    # --- the agent and the agent chat ----------------------------------------------------------

    @property
    def agent(self) -> str:
        """The current agent of the conversation."""
        return self.agents.agent

    @property
    def agent_state(self) -> SessionState | None:
        """The state of the agent session of the current agent; None without a connection to the agent."""
        return self.agents.state

    @property
    def agent_chat(self) -> Chat | None:
        """The current agent chat of the agent session of the current agent; None while it is not known."""
        return self.agents.chat

    @property
    def latest_status(self) -> tuple[str, str | None] | None:
        """The text and the language of the latest status while the agent works, else None."""
        status = self.feedback.latest_status
        if not self._agent_working or status is None:
            return None
        text, language = status.get("text"), status.get("language")
        if not isinstance(text, str):
            return None
        return text, language if isinstance(language, str) else None

    def _agent_changed(self) -> None:
        self.front.on_agent()

    # --- output ----------------------------------------------------------------------------

    async def _play(self, parts: AsyncIterator[Pcm]) -> None:
        async def audible() -> AsyncIterator[Pcm]:
            async for pcm in parts:
                if pcm.data:
                    yield pcm
        await self.front.play(audible())

    async def _speech(self, text: str, language: str) -> AsyncIterator[Speech]:
        """The parts of the speech of one sentence, with the voice pair that the user selected now."""
        pair = self.shared.user_settings.voice_pair(user_id=self.user_id,
                                                    language=self.shared.speech_language(language=language))
        async for part in self.shared.speech(text=text, pair=pair):
            yield part

    def _message(self, key: str, language: str | None = None) -> str:
        """The text of a spoken message in a language of the messages, else in the current language."""
        messages = self.shared.messages
        return messages.text(key=key, language=language if language in messages.languages() else self.language)

    def _entry_output(self, kind: OutputKind, text: str, language: str | None, *, mode: str = "",
                      original: str | None = None, notice_kind: str | None = None,
                      command_id: str | None = None) -> Output:
        """An output that is a conversation entry: an input, a reply or a notice. A reply and a notice get their
        spoken text from the speech filters."""
        entry = asyncio.get_running_loop().create_future() if self.history is not None else None
        text = clean_text(text=text)
        language = language or self.language
        spoken = None
        if kind in (OutputKind.REPLY, OutputKind.NOTICE):
            spoken = self.shared.spoken_text(text=text, language=language, fallback=self.language)
        return Output(kind, text, language, mode=mode,
                      original=clean_text(text=original) if original is not None else None,
                      notice_kind=notice_kind, command_id=command_id, agent=self.agents.agent, entry=entry,
                      spoken_text=spoken)

    # --- the times of the spoken words -------------------------------------------------------

    def _sentence_made(self, output: Output, words: Sequence[SpokenWord]) -> None:
        """A sentence of an output is made: the front end gets the times of its words with the ID of the entry."""
        if output.entry is None:
            return
        # A future calls its callbacks in the order in which it got them: the order of the sentences.
        output.entry.add_done_callback(lambda stored: self._send_timing(stored=stored, words=words))

    def _spawn_timing(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.get_running_loop().create_task(work)
        self._timings.add(task)
        task.add_done_callback(self._timings.discard)

    def _send_timing(self, stored: asyncio.Future[int | None], words: Sequence[SpokenWord]) -> None:
        entry_id = None if self._closed or stored.cancelled() else stored.result()
        if entry_id is not None:
            self.front.on_speech_timing(entry=entry_id, words=words)

    def _speech_ended(self, output: Output, words: Sequence[SpokenWord], complete: bool) -> None:
        """The speech of an output ended: the history and the recording get the words that were spoken."""
        if output.entry is None or (self._replay is not None and self._replay.output is output):
            return
        try:
            self.recorder.speech(output=output, words=words, complete=complete)
        except OSError as exc:
            log_watchdog.warning("Recording of %s: %s", self.key, exc)
        if self.history is not None:
            self._spawn_timing(self._store_words(output, words))

    async def _store_words(self, output: Output, words: Sequence[SpokenWord]) -> None:
        entry_id = await output.entry if output.entry is not None else None
        if entry_id is None or self.history is None:
            return
        try:
            await self.history.set_spoken_words(front_end=self.front_end, user_id=self.user_id, entry_id=entry_id,
                                                words=words)
        except DatabaseUnavailableError as exc:
            log_watchdog.warning("The history of %s did not store the spoken words: %s", self.key, exc)

    async def last_entries(self, count: int) -> list[HistoryEntry]:
        """The last ``count`` entries of the history, the oldest first. Empty without a history store.
        Raise SessionEndedError without a session."""
        self._need_session()
        if self.history is None:
            return []
        return await self.history.last(front_end=self.front_end, user_id=self.user_id, count=count)

    # --- audio input -----------------------------------------------------------------------

    def segmenter(self, speaker: str) -> Segmenter:
        """The segmenter of a speaker. The front end gives it 16 kHz mono PCM."""
        if speaker not in self._segmenters:
            stream = self.shared.vad.stream()
            self._segmenters[speaker] = Segmenter(
                stream.is_speech,
                silence_timeout_ms=self.values.get_int("segmenter.silence_timeout_ms"),
                post_speech_ms=self.values.get_int("segmenter.post_speech_ms"),
                min_utterance_ms=self.values.get_int("segmenter.min_utterance_ms"),
                max_utterance_ms=self.values.get_int("segmenter.max_utterance_ms"),
                name=speaker, reset_vad=stream.reset, on_noise=self._dropped_as_noise,
                score=lambda: stream.last_probability)
            self._work_vad[speaker] = self.shared.vad.stream()
            self._work_audio[speaker] = b""
            log_capture.debug("New speaker %s of %s", speaker, self.key)
        return self._segmenters[speaker]

    def _dropped_as_noise(self, utterance: Utterance) -> None:
        """An utterance with too little speech: the recording keeps its audio, for debugging."""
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
        """A finished utterance. Return False if the conversation does not listen now.

        The state is Transcribing while an utterance waits or is transcribed, and the conversation keeps
        recording. An utterance that the filters drop changes nothing. An accepted utterance plays sound 2,
        ends the listening and discards the audio and the utterances that came after it.
        """
        if self.state not in RECORDING_STATES or self._start_failed or self._session is None:
            return False
        self._transcribing += 1
        self._jobs.put_nowait(Job(speaker=speaker, utterance=utterance))
        self._update_state()
        return True

    def _listens(self) -> bool:
        """The conversation listens to its voice connection now: an utterance can go on."""
        return self.connected and self.state in RECORDING_STATES

    def _accept_utterance(self) -> None:
        """An utterance goes on: the state is Working, and the speech after the utterance is discarded."""
        self._pipeline_busy = True
        self.reset_segmenters()
        waiting = [job for job in self._drain_jobs() if job.utterance is None]
        for job in waiting:
            self._jobs.put_nowait(job)
        self._update_state()

    def _drain_jobs(self) -> list[Job]:
        jobs: list[Job] = []
        while not self._jobs.empty():
            job = self._jobs.get_nowait()
            if job.utterance is not None:
                self._transcribing -= 1
            jobs.append(job)
        return jobs

    # --- typed commands ----------------------------------------------------------------------

    def typed(self, speaker: str, text: str, mode: str, on_queued: Callable[[bool], None] | None = None,
              on_failed: Callable[[str], None] | None = None) -> asyncio.Future[bool]:
        """A typed command. It waits in the queue in each state.

        The future gives True when the agent accepted the command. ``on_queued(True)`` comes when
        the command starts to wait for the busy agent, ``on_queued(False)`` when it stops.
        ``on_failed(reason)`` gives the reason of a failed delivery. A conversation whose start failed
        refuses the command; before the first start it waits. Raise SessionEndedError without a session.
        """
        self._need_session()
        text = clean_text(text=text)
        log_server.info("Typed command of %s: %s", self.key, text)
        done: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        if self._start_failed:
            log_server.warning("The conversation %s did not start: the command is refused", self.key)
            if on_failed is not None:
                on_failed("unreachable")
            done.set_result(False)
            return done
        self._pipeline_busy = True
        self._typed_waiting += 1
        self._update_state()
        self._jobs.put_nowait(Job(speaker=speaker, text=text, mode=mode, on_queued=on_queued, on_failed=on_failed,
                                  done=done))
        return done

    # --- pipeline ----------------------------------------------------------------------------

    async def _pipeline(self) -> None:
        while True:
            job = await self._jobs.get()
            if job.utterance is None:
                self._typed_waiting -= 1
            self._job = job
            accepted = False
            try:
                if job.utterance is not None:
                    await self._voice_job(job)
                elif job.text is not None:
                    self._record_input("input", job.text, None)
                    await self.feedback.send(self._entry_output(OutputKind.INPUT, job.text, None, mode=TEXT_MODE))
                    accepted = await self._send(job.text, job.mode, job.on_queued, job.on_failed)
            except Exception:  # noqa: BLE001 - one failure must not stop the conversation
                log_feedback.exception("The command failed in the voice client")
                await self.feedback.say(self._message("error"))
            finally:
                if job.done is not None and not job.done.done():
                    job.done.set_result(accepted)
                self._job = None
                self._pipeline_busy = self._typed_waiting > 0     # a typed command that waits keeps Working
                self._update_state()

    async def _voice_job(self, job: Job) -> None:
        if job.utterance is None:
            return
        try:
            await self._transcribe_job(utterance=job.utterance)
        finally:
            self._transcribing -= 1

    async def _transcribe_job(self, utterance: Utterance) -> None:
        audio = utterance.audio
        if not self._listens():
            self._discard_late(audio=audio)
            return
        terms = self._context_terms()
        try:
            transcript = await self.shared.transcriber.transcribe(pcm16k=audio, prompt=self._prompt(terms=terms))
        except TranscriptionError as exc:
            if not self._listens():
                self._discard_late(audio=audio, context=terms)
                return
            # The utterance is dropped. The speaker says it again.
            log_transcription.error("No transcription: %s", exc)
            self._accept_utterance()
            self._record_input("input", "", None, audio, "", context=terms)
            await self.feedback.say(self._message("error"))
            return
        raw = transcript.text
        log_transcription.debug("Raw text (%s): %s", transcript.language, raw)
        models = {item.model: item.text for item in transcript.models}
        reason = filters.reject_reason(transcript=transcript, speech_ms=utterance.speech_ms,
                                       speech_score=utterance.speech_score, values=self._filter_values(terms=terms))
        if reason is not None:
            # A text that the models made up: it gives no message and no conversation entry.
            log_transcription.info("Discarded, %s: %s", reason, json.dumps(models or {"text": raw}, ensure_ascii=False))
            self._record_input("discarded", "", transcript.language, audio, raw, models, context=terms)
            return
        if not self._listens():
            self._discard_late(audio=audio, language=transcript.language, raw=raw, models=models, context=terms)
            return
        text = raw
        guard_enabled, guard_phrase = self._guard_values()
        if guard_enabled:
            guarded = guard.apply(raw=raw, phrase=guard_phrase, fillers=self.shared.languages.all_fillers())
            if guarded is None:
                # Like a dropped utterance: no sound, no message, no conversation entry.
                log_transcription.debug("Discarded, no guard phrase: %s", raw)
                self._record_input("discarded", "", transcript.language, audio, raw, models, context=terms)
                return
            text = guarded
        if not text.strip():
            log_transcription.debug("Discarded, no command: %s", raw)
            self._record_input("discarded", "", transcript.language, audio, raw, models, context=terms)
            return
        self._accept_utterance()
        await self._start_sound(number=WORK_SOUND)
        self._record_input("input", text, transcript.language, audio, raw, models, context=terms)
        # Each channel that shows the conversation gets the spoken command as text, e.g. a text channel.
        await self.feedback.send(self._entry_output(OutputKind.INPUT, text, transcript.language, mode=VOICE_MODE,
                                                    original=raw))
        await self._send(text=text, mode=VOICE_MODE)

    def _discard_late(self, *, audio: bytes, language: str | None = None, raw: str | None = None,
                      models: Mapping[str, str] | None = None, context: Sequence[str] | None = None) -> None:
        """The conversation stopped to listen while the utterance waited: it goes on with no sound."""
        log_transcription.info("Discarded, the conversation does not listen: %s", raw or "")
        self._record_input(kind="discarded", text="", language=language, audio=audio, raw_text=raw, models=models,
                           context=context)

    async def _start_sound(self, *, number: int) -> None:
        """Start a sound and do not wait for its end. The sound keeps its place before the later outputs."""
        task = asyncio.get_running_loop().create_task(self.feedback.sound(pcm=self.shared.sound(number=number)))
        self._sounds.add(task)
        task.add_done_callback(self._sounds.discard)
        # One step of the loop: the sound takes its turn in each output channel before a later output.
        await asyncio.sleep(0)

    def _context_terms(self) -> tuple[str, ...]:
        """The context terms of the last reply, if it is from the current agent chat of the current agent."""
        last = self._reply_terms
        if last is None or last.agent != self.agents.agent or last.chat != self.agents.chat_id:
            return ()
        return last.terms

    def _prompt(self, terms: Sequence[str]) -> str:
        """VOCABULARY_PROMPT of all languages, then the context terms."""
        return " ".join(part for part in (self.shared.languages.prompt(), ", ".join(terms)) if part)

    def _keep_reply_terms(self, event: ReplyEvent) -> None:
        """The reply becomes the source of the context terms of the next utterances."""
        rules = TermRules(score_min=self.values.get_float("transcription.context_score_min"),
                          terms_max=self.values.get_int("transcription.context_terms_max"))
        terms = context_terms(reply=event.message, vocabulary=self.shared.languages.prompt_terms(),
                              languages=self.shared.languages.languages, words=self.shared.words, rules=rules)
        chat = self.agents.chat_id if event.agent == self.agents.agent else None
        self._reply_terms = ReplyTerms(agent=event.agent, chat=chat, terms=tuple(terms))
        log_transcription.debug("Context terms: %s", ", ".join(terms))

    def _filter_values(self, terms: Sequence[str]) -> filters.FilterValues:
        return filters.FilterValues(
            agree_below_ms=self.values.get_int("transcription.agree_below_ms"),
            agree_min_ratio=self.values.get_float("transcription.agree_min_ratio"),
            short_speech_min=self.values.get_float("transcription.short_speech_min"),
            repeat_max=self.values.get_int("transcription.repeat_max"),
            repeat_group_max=self.values.get_int("transcription.repeat_group_max"),
            prompt_echo_terms=self.values.get_int("transcription.prompt_echo_terms"),
            hallucinations=self.shared.languages.hallucinations,
            fillers=self.shared.languages.fillers,
            numbers=self.shared.languages.numbers,
            languages=self.shared.languages.languages,
            prompt_terms=[*self.shared.languages.prompt_terms(), *terms],
            fallback_language=self.language)

    def _record_input(self, kind: str, text: str, language: str | None, audio: bytes | None = None,
                      raw_text: str | None = None, models: Mapping[str, str] | None = None, *,
                      context: Sequence[str] | None = None) -> None:
        """Record an input of the current recording. A failure of the recording does not stop the command.

        ``context``: the context terms of the prompt of an input from speech.
        """
        try:
            self.recorder.input(kind, text, language, audio=audio, raw_text=raw_text, models=models,
                                context_terms=context)
        except OSError as exc:
            log_watchdog.warning("Recording of %s: %s", self.key, exc)

    def _delivery_text(self, reason: str, final: bool) -> str:
        """The reason of a delivery failure, then "please wait" or "delivery failed"."""
        texts = (self._message(reason), self._message("delivery_failed" if final else "retrying"))
        return " ".join(text for text in texts if text.strip())

    async def _send(self, text: str, mode: str, on_queued: Callable[[bool], None] | None = None,
                    on_failed: Callable[[str], None] | None = None) -> bool:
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
            if on_failed is not None:
                on_failed(exc.reason)
            await self.feedback.say(self._delivery_text(exc.reason, True))
            return False
        finally:
            self._delivering -= 1
        self._current = (command_id, text)
        self._agent_working = True
        # The pipeline ends here. The state of the agent keeps the conversation in Working until the reply.
        return True

    # --- events of the agents ------------------------------------------------------------------

    async def _agent_connection(self, connected: bool) -> None:
        if connected:
            log_watchdog.info("Agent %s connected for %s", self.agents.agent, self.key)
            self._unreachable_spoken = False
            return
        log_watchdog.warning("Agent %s not connected for %s; connect again every %s s", self.agents.agent, self.key,
                             self.values.get("server.reconnect_s"))
        self._agent_working = False
        self.feedback.working(False)
        self._update_state()
        if not self._unreachable_spoken:
            self._unreachable_spoken = True
            # A command in delivery speaks the reason itself.
            if not self._delivering:
                asyncio.get_running_loop().create_task(self.feedback.say(self._message("unreachable")))

    async def _agent_event(self, event: Event) -> None:
        current = event.agent == self.agents.agent
        if isinstance(event, StateEvent):
            if current:
                working = event.state == SessionState.WORKING
                self._agent_working = working
                self.feedback.working(working)
                self._update_state()
                self.front.on_agent()
        elif isinstance(event, StatusEvent):
            if current:
                status: JsonObject = {"kind": event.kind.value, "text": event.text}
                if event.language is not None:
                    status["language"] = event.language     # the language of the text, from the broker
                self.feedback.on_status(status)
                self.front.on_agent()
        elif isinstance(event, ReplyEvent):
            self.feedback.drop_cues()                   # a status can hold the first words of this reply
            if self.agents.is_kit_command(command_id=event.command_id):
                # The reply to the kit command is text only. It does not change the language.
                text = event.message or self._message("empty_reply", event.language)
                asyncio.get_running_loop().create_task(self.feedback.send(Output(
                    OutputKind.KIT_REPLY, clean_text(text=text), event.language or self.language,
                    command_id=event.command_id, agent=self.agents.agent)))
            else:
                asyncio.get_running_loop().create_task(self._speak_reply(event))
        elif isinstance(event, LogEvent):
            # An ERROR line of the current agent is also a status for the cues of an administrator. Other
            # levels are never spoken.
            if event.level.value == "ERROR" and current and self.shared.users.is_administrator(user_id=self.user_id):
                self.feedback.on_status({"kind": "error", "text": event.message})
                self.front.on_agent()
        elif isinstance(event, ChatEvent):
            if current:
                self.front.on_agent()
        elif isinstance(event, NoticeEvent):
            # A notice of the broker stream about another agent is not given.
            if current or event.session is not None:
                if event.kind in END_NOTICES:
                    self.feedback.drop_cues()
                if event.kind is NoticeKind.BACKGROUND_RESULT and event.language in self.shared.languages.languages:
                    self._reply_language = event.language      # like a reply
                asyncio.get_running_loop().create_task(self.feedback.send(self._entry_output(
                    OutputKind.NOTICE, event.text, event.language, notice_kind=event.kind.value,
                    command_id=event.command_id)))
            if self._current and event.command_id == self._current[0] and event.kind in END_NOTICES:
                self._current = None

    async def _speak_reply(self, event: ReplyEvent) -> None:
        self._keep_reply_terms(event)
        language = event.language
        if language in self.shared.languages.languages:
            self._reply_language = language
        text = event.message or self._message("empty_reply", language)
        await self.feedback.send(self._entry_output(OutputKind.REPLY, text, language, command_id=event.command_id))
        if self._current and event.command_id == self._current[0]:
            self._current = None

    # --- status ------------------------------------------------------------------------------

    def status_lines(self) -> list[str]:
        """The status of the process and of the conversation for a status view."""
        lines = self.shared.status_lines()
        lines[2:2] = [f"voice connection: {'connected' if self.connected else 'not connected'}",
                      f"state: {self.state}", f"language: {self.language}"]
        return lines


__all__ = ["Conversation", "FrontEnd", "Job", "LISTENING", "RECORDING_STATES", "ReplayRefused", "SPEAKING", "SpeechOff",
           "TRANSCRIBING", "UnknownEntry", "WORKING"]
