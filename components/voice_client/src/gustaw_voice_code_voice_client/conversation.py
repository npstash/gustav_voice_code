"""The conversation part of the voice client: the work for one front end and one user.

A conversation has three states: Listening, Working and Speaking. It has its own command queue, outputs,
current language, agent selection, history and recordings. The front end gives it the audio of each speaker
through the segmenter helper, the finished utterances, the typed commands and the commands of the command
list. The conversation gives the front end the audio to play or the speech items, and its states. The front
end gives its own output channels, e.g. a text channel. A conversation stays when its connection ends.
"""
from __future__ import annotations

import asyncio
import enum
import json
import uuid
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from gustaw_agent_broker_client import (Chat, ChatEvent, LogEvent, NoticeEvent, NoticeKind, ReplyEvent, SessionState,
                                        StateEvent, StatusEvent)

from gustaw_voice_code_voice_client import guard, logs, settings
from gustaw_voice_code_voice_client.agent_client import AgentClient, DeliveryFailed, Event
from gustaw_voice_code_voice_client.commands import Commands
from gustaw_voice_code_voice_client.feedback import Feedback, SpeechChannel, message, sentences
from gustaw_voice_code_voice_client.history import HistoryChannel, HistoryEntry
from gustaw_voice_code_voice_client.jsontypes import JsonObject, clean_text
from gustaw_voice_code_voice_client.outputs import TEXT_MODE, VOICE_MODE, Output, OutputChannel, OutputKind, Outputs
from gustaw_voice_code_voice_client.pcm import Pcm
from gustaw_voice_code_voice_client.recording import Recorder, RecordingChannel
from gustaw_voice_code_voice_client.segmenter import FRAME_BYTES, Segmenter, Utterance
from gustaw_voice_code_voice_client.shared import SharedPart
from gustaw_voice_code_voice_client.speech import (LISTEN_SOUND, SENT_SOUND, WORK_SOUND, SpeechDetector, SpeechItem,
                                                   SpeechPart)
from gustaw_voice_code_voice_client.state import conversation_key
from gustaw_voice_code_voice_client.transcriber import TranscriptionError

log_watchdog = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_transcription = logs.get("transcription")
log_feedback = logs.get("feedback")
log_server = logs.get("server_client")

LISTENING, WORKING, SPEAKING = "Listening", "Working", "Speaking"
END_NOTICES = ("command_failed", "command_dropped", "lifecycle")


class SpeechSide(enum.StrEnum):
    """Where the speech of a connection is made."""
    SERVICE = "service"      # the voice client makes the audio, the front end plays it
    APP = "app"              # the voice client gives speech items, the front end makes the speech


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

    async def speak_items(self, items: Sequence[SpeechItem], on_start: Callable[[], None]) -> None:
        """Speak the items of one output, with the speech side app.

        Call ``on_start`` when the playback of the first item starts. Return when the playback of the last
        item ends, or when the connection ends. A cancel of the call is the start of a hold or the
        stop of a replay: the items do not count any more. A call whose last item ended already returns as usual.
        """

    def output_channels(self) -> Sequence[OutputChannel]:
        """The output channels of the front end, e.g. a text channel. The conversation adds its own channels."""

    def on_state(self, state: str) -> None:
        """The state changed: Listening, Working or Speaking."""

    def on_agent(self) -> None:
        """The current agent, its state, the current agent chat, the latest status, the hold or the
        replay changed."""


@dataclass
class Job:
    speaker: str
    utterance: Utterance | None = None
    text: str | None = None                                   # a typed command
    mode: str = TEXT_MODE
    on_queued: Callable[[bool], None] | None = None           # a typed command waits for the busy agent
    on_failed: Callable[[str], None] | None = None            # the reason of a failed delivery
    done: asyncio.Future[bool] | None = None                  # True: the agent accepted the typed command


class Conversation:
    """The conversation of one front end and one user. ``user`` is its user at the Agent Broker.

    ``history``: the history store is on. ``administrator``: the user gets the global commands, and an ERROR
    log line of the current agent is a status cue. A log line names no agent session: it can come from the work
    of another user. ``read_administrator()`` reads the present flag when such a line comes; without it, the
    flag is the value that the front end set last.
    """

    def __init__(self, shared: SharedPart, *, front_end: str, user: str, front: FrontEnd, history: bool,
                 administrator: bool, read_administrator: Callable[[], bool] | None = None):
        self.shared = shared
        self.front_end = front_end
        self.user = user
        self.key = conversation_key(front_end=front_end, user=user)
        self.front = front
        self.administrator = administrator
        self._read_administrator = read_administrator
        self.values = shared.values
        self.language = self.values.get_str("language.default")
        self.speech_side = SpeechSide.SERVICE
        self.connected = False
        self.agents = AgentClient(
            shared.link, shared.state_file.conversation(key=self.key), self.values.get_str("agents.default"),
            lambda: settings.agent_settings(self.values.get_str, self.values.get), user=user,
            on_event=self._agent_event, on_connection=self._agent_connection)
        self.agents.on_change = self._agent_changed
        self.recorder = Recorder(
            settings.RECORDINGS_DIR, lambda: self.values.get_bool("debug.recording.enabled"),
            lambda: self.agents.session_id, lambda: self.agents.chat_id, conversation=self.key)
        self.outputs = Outputs(shared.gap_s)
        self._voice = SpeechChannel(self._play, shared.speech, connected=lambda: self.connected,
                                    items=self._speech_items, speak_items=self._speak_items)
        self.outputs.add(self._voice)
        self.outputs.add(RecordingChannel(self.recorder))
        self.history = shared.history if history else None
        if self.history is not None:
            self.outputs.add(HistoryChannel(store=self.history, conversation=self.key,
                                            agent_session=lambda: self.agents.session_id,
                                            agent_chat=lambda: self.agents.chat_id))
        for channel in front.output_channels():
            self.outputs.add(channel)
        self.feedback = Feedback(self.outputs,
                                 first_s=lambda: self.values.get_float("feedback.narration_first_s"),
                                 interval_s=lambda: self.values.get_float("feedback.narration_interval_s"),
                                 cooldown_s=lambda: self.values.get_float("feedback.status_cooldown_s"))
        self.feedback.language = self.language
        self.commands = Commands(agents=self.agents, conf=shared.conf, status=self.status_lines,
                                 restart=shared.request_restart, at_restart=shared.at_restart, check=shared.check,
                                 administrator=lambda: self.administrator,
                                 chat_list_max=lambda: self.values.get_int("agents.chat_list_max"))

        self._segmenters: dict[str, Segmenter] = {}
        self._work_vad: dict[str, SpeechDetector] = {}  # speech while the agent works: one detector for each speaker
        self._work_audio: dict[str, bytes] = {}
        self._jobs: asyncio.Queue[Job] = asyncio.Queue()
        self._pipeline_busy = False
        self._speaking = 0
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
        self._started = False
        self._start_failed = False         # then each command is refused until the next start

    # --- lifecycle -----------------------------------------------------------------------

    async def start(self) -> None:
        """Read the entry of the state file, take the agent session and start the pipeline. One time.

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
        self._pipeline_busy = False
        self._update_state()

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        await self.agents.close()

    # --- connection ------------------------------------------------------------------------

    def start_connection(self, speech_side: SpeechSide = SpeechSide.SERVICE) -> None:
        """A voice connection of the conversation starts, e.g. the front end joined the voice channel or the
        room. A new recording starts (REQ-155)."""
        self.speech_side = speech_side
        self.connected = True
        self.recorder.start()
        log_capture.info("Connection of %s starts, speech side %s", self.key, speech_side.value)

    def end_connection(self) -> None:
        """The voice connection ends. The recording, a hold and a replay end. The conversation stays."""
        if not self.connected:
            return
        self._drop_replay()
        self._voice.hold(active=False)
        self.connected = False
        self.reset_segmenters()
        self.recorder.end()
        log_capture.info("Connection of %s ends", self.key)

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
                entry = await self.history.entry(conversation=self.key, entry_id=entry_id)
        finally:
            if call == self._replay_calls:
                self._replay_asked = None
        if entry is None or not entry.text.strip():
            raise UnknownEntry(f"the history has no text with the ID {entry_id}")
        if call != self._replay_calls:
            return                              # a stop, a hold or another replay came during the read
        self._drop_replay()
        log_feedback.debug("Replay of the entry %d of %s", entry_id, self.key)
        output = Output(OutputKind.REPLY, entry.text, entry.language or self.language, agent=entry.agent,
                        replay=entry_id)
        self._speaking += 1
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
        self._speaking -= 1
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
        if self._speaking and not self._voice.held:
            return SPEAKING
        if self._pipeline_busy or self._agent_working:
            return WORKING
        return LISTENING

    def _update_state(self) -> None:
        new = self._wanted_state()
        if new == self.state:
            return
        if new == LISTENING and self._voice.held:
            self._set_state(new)                # a hold drops sound 1: the state does not wait for it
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
        if new == LISTENING:
            self.reset_segmenters()
        self.front.on_state(new)

    async def _listen_after_sound(self) -> None:
        await self.listen_sound()
        if self._wanted_state() == LISTENING and self.state != LISTENING:
            self._set_state(LISTENING)

    async def listen_sound(self) -> None:
        """Play sound 1: the voice client listens."""
        await self.feedback.sound(self.shared.sound(number=LISTEN_SOUND), number=LISTEN_SOUND)

    async def end_sound(self) -> None:
        """Play sound 2: the front end ended an utterance."""
        await self.feedback.sound(self.shared.sound(number=WORK_SOUND), number=WORK_SOUND)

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

    def _speech_items(self, output: Output) -> Sequence[SpeechItem]:
        """The speech items of an output with the speech side app; no items with the speech side service."""
        if self.speech_side is not SpeechSide.APP:
            return ()
        output_id = uuid.uuid4().hex
        if output.kind is OutputKind.SOUND:
            return (SpeechItem(output=output_id, index=0, last=True, kind=output.kind.value, text="",
                               language=self.language, parts=(), sound=output.sound),)
        language = self.shared.speech_language(language=output.language)
        texts = sentences(output.text) or [output.text]
        return tuple(
            SpeechItem(output=output_id, index=index, last=index == len(texts) - 1, kind=output.kind.value,
                       text=text, language=language, parts=self._text_parts(text=text, language=language),
                       replay=output.replay)
            for index, text in enumerate(texts))

    def _text_parts(self, text: str, language: str) -> tuple[SpeechPart, ...]:
        return self.shared.text_parts(text=text, language=language)

    async def _speak_items(self, items: Sequence[SpeechItem]) -> None:
        def started() -> None:
            log_feedback.debug("Playback of the output %s of %s started", items[0].output, self.key)
        log_feedback.debug("Speech items (%s, %s): %d", items[0].kind, items[0].language, len(items))
        await self.front.speak_items(items, started)

    def _set_language(self, language: str) -> None:
        """The current language: the language of the last reply."""
        self.language = language
        self.feedback.language = language

    def _entry_output(self, kind: OutputKind, text: str, language: str | None, *, mode: str = "",
                      original: str | None = None, not_sent: bool = False, notice_kind: str | None = None,
                      command_id: str | None = None) -> Output:
        """An output that is a conversation entry: an input, a reply or a notice."""
        entry = asyncio.get_running_loop().create_future() if self.history is not None else None
        return Output(kind, clean_text(text=text), language or self.language, mode=mode,
                      original=clean_text(text=original) if original is not None else None, not_sent=not_sent,
                      notice_kind=notice_kind, command_id=command_id, agent=self.agents.agent, entry=entry)

    async def last_entries(self, count: int) -> list[HistoryEntry]:
        """The last ``count`` entries of the history, the oldest first. Empty without a history store."""
        if self.history is None:
            return []
        return await self.history.last(conversation=self.key, count=count)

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
                name=speaker, reset_vad=stream.reset, on_noise=self._dropped_as_noise)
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
        """A finished utterance. Return False if the conversation does not listen now."""
        if self.state != LISTENING or self._start_failed:
            return False
        self.reset_segmenters()
        self._pipeline_busy = True
        self._update_state()
        self._jobs.put_nowait(Job(speaker, utterance=utterance))
        return True

    # --- typed commands ----------------------------------------------------------------------

    def typed(self, speaker: str, text: str, mode: str, on_queued: Callable[[bool], None] | None = None,
              on_failed: Callable[[str], None] | None = None) -> asyncio.Future[bool]:
        """A typed command. It waits in the queue in each state.

        The future gives True when the agent accepted the command. ``on_queued(True)`` comes when
        the command starts to wait for the busy agent, ``on_queued(False)`` when it stops.
        ``on_failed(reason)`` gives the reason of a failed delivery. A conversation whose start failed
        refuses the command; before the first start it waits.
        """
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
        self._update_state()
        self._jobs.put_nowait(Job(speaker, text=text, mode=mode, on_queued=on_queued, on_failed=on_failed, done=done))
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
                    await self.feedback.send(self._entry_output(OutputKind.INPUT, job.text, None, mode=TEXT_MODE))
                    accepted = await self._send(job.text, job.mode, job.on_queued, job.on_failed)
            except Exception:  # noqa: BLE001 - one failure must not stop the conversation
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
            transcript = await self.shared.transcriber.transcribe(audio)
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
            await self.feedback.send(self._entry_output(
                OutputKind.INPUT, " / ".join(models.values()), transcript.language, mode=VOICE_MODE, original=raw,
                not_sent=True))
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
        # Each channel that shows the conversation gets the spoken command as text, e.g. a text channel.
        await self.feedback.send(self._entry_output(OutputKind.INPUT, text, transcript.language, mode=VOICE_MODE,
                                                    original=raw))
        if await self._send(text, VOICE_MODE):
            await self.feedback.sound(self.shared.sound(number=SENT_SOUND), number=SENT_SOUND)

    def _record_input(self, kind: str, text: str, language: str | None, audio: bytes | None = None,
                      raw_text: str | None = None, models: Mapping[str, str] | None = None) -> None:
        """Record an input of the current recording. A failure of the recording does not stop the command."""
        try:
            self.recorder.input(kind, text, language, audio=audio, raw_text=raw_text, models=models)
        except OSError as exc:
            log_watchdog.warning("Recording of %s: %s", self.key, exc)

    def _delivery_text(self, reason: str, final: bool) -> str:
        """The reason of a delivery failure, then "please wait" or "delivery failed"."""
        return f"{message(reason, self.language)} {message('delivery_failed' if final else 'retrying', self.language)}"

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
                asyncio.get_running_loop().create_task(self.feedback.say_key("unreachable"))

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
            asyncio.get_running_loop().create_task(self._speak_reply(event))
        elif isinstance(event, LogEvent):
            # An ERROR line of the current agent is also a status for the cues of an administrator. Other
            # levels are never spoken.
            if event.level.value == "ERROR" and current and self._administrator_now():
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
                if event.kind is NoticeKind.BACKGROUND_RESULT and event.language in self.shared.voices.languages():
                    self._set_language(event.language)      # like a reply
                asyncio.get_running_loop().create_task(self._speak(self._entry_output(
                    OutputKind.NOTICE, event.text, event.language, notice_kind=event.kind.value,
                    command_id=event.command_id)))
            if self._current and event.command_id == self._current[0] and event.kind in END_NOTICES:
                self._current = None

    def _administrator_now(self) -> bool:
        """The present administrator flag of the user."""
        if self._read_administrator is not None:
            self.administrator = self._read_administrator()
        return self.administrator

    async def _speak(self, output: Output) -> None:
        self._speaking += 1
        self._update_state()
        try:
            await self.feedback.send(output)
        finally:
            self._speaking -= 1
            self._update_state()

    async def _speak_reply(self, event: ReplyEvent) -> None:
        self._speaking += 1
        self._update_state()
        try:
            language = event.language
            if language in self.shared.voices.languages():
                self._set_language(language)
            text = event.message or message("empty_reply", language)
            await self.feedback.send(self._entry_output(OutputKind.REPLY, text, language,
                                                        command_id=event.command_id))
            if self._current and event.command_id == self._current[0]:
                self._current = None
        finally:
            self._speaking -= 1
            self._update_state()

    # --- status ------------------------------------------------------------------------------

    def status_lines(self) -> list[str]:
        """The status of the process and of the conversation for a status view."""
        lines = self.shared.status_lines()
        lines[2:2] = [f"voice connection: {'connected' if self.connected else 'not connected'}",
                      f"state: {self.state}", f"language: {self.language}"]
        return lines


__all__ = ["Conversation", "FrontEnd", "Job", "LISTENING", "ReplayRefused", "SPEAKING", "SpeechOff",
           "SpeechSide", "UnknownEntry", "WORKING"]
