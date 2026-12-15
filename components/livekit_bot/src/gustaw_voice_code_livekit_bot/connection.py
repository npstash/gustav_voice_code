"""The connection of one user: the app of the user in its room, and the front end of its conversation.

One object exists for each user of the app. It opens the conversation ``livekit/<user>`` with the history
store. It gives the audio of the app to the segmenter of the user, plays the speech of the conversation or
sends its speech items, sends the content items and answers the RPC calls of the app. A new participant
with the identity of the user replaces the earlier one.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass

from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.client import LISTENING, Conversation, SpeechSide, VoiceClient
from gustaw_voice_code_voice_client.commands import CommandError, NotAllowed, UnknownChoice, UnknownCommand
from gustaw_voice_code_voice_client.history import HistoryEntry, entry_kind, iso_time
from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.outputs import TEXT_MODE, Delivery, Output, OutputChannel, OutputKind
from gustaw_voice_code_voice_client.pcm import Pcm
from gustaw_voice_code_voice_client.speech import SpeechItem

from . import messages
from .messages import RpcRefused
from .sdk import RoomSession

log = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_feedback = logs.get("feedback")

FRONT_END = "livekit"            # the front end ID of the conversations of the app
HELLO_WAIT_S = 10.0              # HELLO_WAIT: the time after a join until a WARNING for a missing Hello
CALL_SID = ""                    # the presence of an app whose call came before the room told its join
JOIN_EVENT_WAIT_S = 10.0         # the longest time from a Hello to the join event of the app that sent it
FRESH_PRESENCE_S = 10.0          # a Hello in this time after a join event comes from that presence
PRESENCE_GRACE_S = 2.0           # the wait of a Hello for a join event when an older presence is known
# The number of each accepted Hello of the process. A number is never used again.
LOADS = itertools.count(1)
SEGMENT_CHECK_S = 0.05           # the interval of the check for the end of an utterance without audio frames


class ContentChannel:
    """The output channel ``content``: each conversation entry goes to the app as a content item."""

    id = "content"
    default_gap_s = 0.0

    def __init__(self, send: Callable[[Output, float], Awaitable[None]]):
        self._send = send

    def accepts(self, output: Output) -> bool:
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE, OutputKind.INPUT)

    async def prepare(self, output: Output) -> Delivery:
        at = time.time()                      # the time of the event, not of the delivery

        async def deliver() -> None:
            await self._send(output, at)
        return deliver


@dataclass
class _WaitingOutput:
    """The output whose speech items wait for the playback reports of the app."""
    output: str
    last: int
    ended: asyncio.Future[None]
    on_start: Callable[[], None]


class Connection:
    """The connection of one user, and the ``FrontEnd`` of its conversation.

    ``touch()`` tells the room link that the room is needed now. ``on_restart()`` tells the front end that
    Restart bot ran and its answer is sent.
    """

    def __init__(self, user: str, client: VoiceClient, *, history_load: int, report_timeout_s: float,
                 touch: Callable[[], None], on_restart: Callable[[], None], hello_wait_s: float = HELLO_WAIT_S):
        self.user = user
        self.administrator = False
        self._client = client
        self._history_load = history_load
        self._report_timeout_s = report_timeout_s
        self._touch = touch
        self._on_restart = on_restart
        self._hello_wait_s = hello_wait_s
        self.session: RoomSession | None = None
        self.conversation: Conversation | None = None
        self._opening: asyncio.Task[None] | None = None
        self._sid: str | None = None               # the presence of the app in the room
        self._sid_at = 0.0                         # the time of the join event of the presence
        self._hello_at = float("-inf")             # the time of the last Hello
        self._seen_wait_s = JOIN_EVENT_WAIT_S
        self._hello = False
        self._side = SpeechSide.SERVICE
        self.is_muted = False
        self._seq = 0
        self._load = 0                             # the number of the last Hello
        self._send_lock = asyncio.Lock()
        self._seen = asyncio.Event()               # the room told the join of the app
        self._ready = asyncio.Event()              # the catalog and the first state are sent
        self._loaded = asyncio.Event()             # the history entries are sent
        self._history_max = 0                      # the last entry ID of the history at the connect
        self._generation = 0                       # changes at each end of a connection
        self._waiting: _WaitingOutput | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._timer: asyncio.Task[None] | None = None
        self._hello_timer: asyncio.Task[None] | None = None
        self._channel = ContentChannel(send=self._send_entry)

    @property
    def present(self) -> bool:
        """The app of the user is in the room."""
        return self._sid is not None

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("Connection of %s: a task failed", self.user, exc_info=task.exception())

    # --- the room ----------------------------------------------------------------------------------

    def attach(self, session: RoomSession) -> None:
        """livekit_bot joined the room of the user."""
        self.session = session

    def participant_joined(self, identity: str, sid: str) -> None:
        if identity != self.user or sid == self._sid:
            return
        now = time.monotonic()
        if self._hello and sid != CALL_SID and now - self._hello_at <= JOIN_EVENT_WAIT_S:
            # The room tells a join some time after it: this is the presence of the app that sent the Hello.
            self._sid, self._sid_at = sid, now
            if not self._seen.is_set():
                self._seen.set()                # the start items waited for this event
            else:
                # The start items went before the room knew this presence: the app can have no items.
                log.warning("The join event of %s came after the start items of its Hello", self.user)
            return
        if self._sid is not None:
            log_capture.info("Connection of %s: a new connection replaces the earlier one", self.user)
            self._end(reason="replaced")
        self._sid, self._sid_at = sid, now
        self._touch()
        log_capture.info("The app of %s joined its room", self.user)
        if self.conversation is None:
            self.conversation = self._client.open_conversation(
                front_end=FRONT_END, user=self.user, front=self, history=True, administrator=self.administrator)
            self._opening = asyncio.get_running_loop().create_task(self.conversation.start())
        self.conversation.administrator = self.administrator
        self._hello_timer = asyncio.get_running_loop().create_task(self._hello_wait())

    def participant_left(self, identity: str, sid: str) -> None:
        if identity != self.user or sid != self._sid:
            return                              # the earlier presence of a replaced connection
        log_capture.info("The app of %s left its room", self.user)
        self._end(reason="the app left")
        self._sid = None
        self._touch()

    def disconnected(self) -> None:
        """livekit_bot lost the room: the connection of the user ends. The conversation stays."""
        self._end(reason="the room is lost")
        self._sid = None
        self.session = None
        self._touch()

    async def _hello_wait(self) -> None:
        await asyncio.sleep(self._hello_wait_s)
        if self._sid is not None and not self._hello:
            log.warning("The app of %s sent no Hello in %.0f s", self.user, self._hello_wait_s)

    def _end(self, reason: str, keep_track: bool = False) -> None:
        """End the connection of the conversation: a waiting output ends, the playback stops.

        ``keep_track``: the audio track stays, for a new Hello of the same connection.
        """
        if self._hello_timer is not None:
            self._hello_timer.cancel()
            self._hello_timer = None
        self._generation += 1
        waiting, self._waiting = self._waiting, None
        if waiting is not None and not waiting.ended.done():
            waiting.ended.set_result(None)
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._hello:
            return
        self._hello = False
        self._ready.clear()
        self._loaded.clear()
        session = self.session
        if session is not None:
            session.clear_playback()
            if self._side is SpeechSide.SERVICE and not keep_track:
                self._spawn(session.stop_speech())
        if self.conversation is not None:
            self.conversation.end_connection()
        log_capture.info("Connection of %s ended: %s", self.user, reason)

    def close(self) -> None:
        self._end(reason="livekit_bot stops")
        for task in list(self._tasks):
            task.cancel()

    # --- RPC calls of the app --------------------------------------------------------------------------

    async def rpc(self, method: str, caller: str, payload: str) -> str:
        if caller != self.user:
            raise RpcRefused(messages.BAD_REQUEST, "only the user of the room can call")
        if self._sid is None:
            # The room tells the join of a participant some time after the join: a call can come first.
            self.participant_joined(identity=caller, sid=CALL_SID)
        try:
            body = messages.parse(text=payload)
            if method == messages.HELLO:
                return messages.encode(self._hello_call(hello=messages.Hello.of(body=body)))
            conversation = self.conversation
            if not self._hello or conversation is None:
                raise RpcRefused(messages.NO_HELLO, "send Hello first")
            if method == messages.TYPED:
                typed = messages.TypedCommand.of(body=body)
                self._spawn(self._typed(conversation=conversation, typed=typed, load=self._load))
                return messages.encode(messages.accepted(request=typed.request))
            if method == messages.RUN:
                run = messages.CommandRun.of(body=body)
                self._check(conversation=conversation, run=run)
                self._spawn(self._run(conversation=conversation, run=run, load=self._load))
                return messages.encode(messages.accepted(request=run.request))
            if method == messages.PLAYBACK:
                self._playback(report=messages.PlaybackReport.of(body=body))
                return messages.encode(messages.accepted(request=None))
        except messages.MessageError as exc:
            raise RpcRefused(messages.BAD_REQUEST, str(exc)) from None
        raise RpcRefused(messages.BAD_REQUEST, f"no method {method}")

    def _hello_call(self, hello: messages.Hello) -> JsonObject:
        if hello.protocol != messages.PROTOCOL:
            raise RpcRefused(messages.UNSUPPORTED_PROTOCOL,
                             f"the protocol {hello.protocol} is not supported; use {messages.PROTOCOL}")
        conversation = self.conversation
        if conversation is None or self._sid is None:
            raise RpcRefused(messages.BAD_REQUEST, "the app is not in the room")
        side = SpeechSide(hello.speech_side)
        if self._hello:
            # Each Hello starts the connection again: the first load comes again, with seq from 1.
            self._end(reason="a new Hello", keep_track=side is SpeechSide.SERVICE)
        self._side = side
        self._seq = 0
        self._load = next(LOADS)
        self._hello = True
        now = time.monotonic()
        self._hello_at = now
        # The room sends a text only to a presence that it knows. A fresh join event is the join of this app.
        # Else the Hello can come from a new presence: its join event comes later.
        self._seen.clear()
        if self._sid != CALL_SID and now - self._sid_at <= FRESH_PRESENCE_S:
            self._seen.set()
        self._seen_wait_s = JOIN_EVENT_WAIT_S if self._sid == CALL_SID else PRESENCE_GRACE_S
        conversation.start_connection(speech_side=self._side)
        log_capture.info("Hello of %s: speech side %s, app version %s", self.user, self._side.value,
                         hello.app_version or "unknown")
        self._timer = asyncio.get_running_loop().create_task(self._segment_timer(conversation=conversation))
        self._spawn(self._start_items(conversation=conversation, load=self._load))
        return messages.welcome(conversation=conversation.key, user=self.user,
                                administrator=conversation.administrator, speech_side=self._side.value,
                                load=self._load)

    async def _start_items(self, conversation: Conversation, load: int) -> None:
        """The items after each Hello: the catalog, the state, the history, then the sounds or the track."""
        if self._opening is not None:
            with contextlib.suppress(Exception):
                await self._opening
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._seen.wait(), self._seen_wait_s)
        if load != self._load or not self._hello:
            return
        self._seen.set()
        await self._send_content(item=messages.catalog_item(commands=conversation.commands.catalog()), load=load)
        await self._send_content(item=self._state_item(conversation=conversation), load=load)
        if load != self._load or not self._hello:
            return
        self._ready.set()
        entries = await conversation.last_entries(count=self._history_load)
        if load != self._load or not self._hello:
            return
        self._history_max = entries[-1].id if entries else 0
        for entry in entries:
            await self._send_content(item=messages.entry_item(entry=entry, entry_id=entry.id, history=True),
                                     load=load, at=entry.time)
        await self._send_content(item=messages.history_end_item(count=len(entries)), load=load)
        session = self.session
        if load != self._load or not self._hello or session is None:
            return
        self._loaded.set()
        if self._side is SpeechSide.APP:
            await self._send(topic=messages.SPEECH_TOPIC, load=load, item=messages.sounds_item(
                sounds=[(number, self._client.sound(number=number)) for number in (1, 2, 3)]))
        else:
            await session.start_speech()
        if load == self._load and self._hello:
            await conversation.listen_sound()

    def _check(self, conversation: Conversation, run: messages.CommandRun) -> None:
        try:
            conversation.commands.check(command=run.command, choice=run.choice)
        except NotAllowed as exc:
            raise RpcRefused(messages.NOT_ALLOWED, str(exc)) from None
        except (UnknownCommand, UnknownChoice) as exc:
            raise RpcRefused(messages.UNKNOWN_COMMAND, str(exc)) from None

    async def _run(self, conversation: Conversation, run: messages.CommandRun, load: int) -> None:
        try:
            output = await conversation.commands.run(command=run.command, choice=run.choice, value=run.value)
        except CommandError as exc:
            log.warning("Command %s of %s: %s", run.command, self.user, exc)
            return
        await self._send_content(item=messages.command_output_item(request=run.request, output=output), load=load)
        if self._client.restart_requested:
            self._on_restart()

    async def _typed(self, conversation: Conversation, typed: messages.TypedCommand, load: int) -> None:
        reasons: list[str] = []

        def queued(waits: bool) -> None:
            if waits:
                self._spawn(self._send_content(item=messages.delivery_item(request=typed.request, result="waiting",
                                                                           reason="busy"), load=load))

        accepted = await conversation.typed(self.user, typed.text, TEXT_MODE, queued, reasons.append)
        if accepted:
            await self._send_content(item=messages.delivery_item(request=typed.request, result="accepted"),
                                     load=load)
        else:
            await self._send_content(item=messages.delivery_item(request=typed.request, result="failed",
                                                                 reason=reasons[-1] if reasons else None), load=load)

    def _playback(self, report: messages.PlaybackReport) -> None:
        waiting = self._waiting
        if waiting is None or report.output != waiting.output:
            log_feedback.debug("Playback report of %s for an output that does not wait: %s", self.user, report.output)
            return
        if report.event == "started":
            if report.index == 0:
                waiting.on_start()
            return
        if report.event == "failed":
            log_feedback.warning("The app of %s did not play the speech item %d of the output %s", self.user,
                                 report.index, report.output)
        if report.index >= waiting.last and not waiting.ended.done():
            waiting.ended.set_result(None)

    # --- audio of the app ----------------------------------------------------------------------------------

    def audio(self, identity: str, pcm16k: bytes) -> None:
        conversation = self.conversation
        if identity != self.user or conversation is None or not self._hello or self.is_muted:
            return
        if conversation.state == LISTENING:
            utterance = conversation.segmenter(self.user).feed(pcm16k, time.monotonic())
            if utterance is not None:
                self._spawn(conversation.end_sound())
                conversation.utterance(self.user, utterance)
        else:
            conversation.speech_while_working(self.user, pcm16k)

    async def _segment_timer(self, conversation: Conversation) -> None:
        """End an utterance when no audio frame comes: silence, a mute and a lost path all give no frames."""
        while True:
            await asyncio.sleep(SEGMENT_CHECK_S)
            if conversation.state != LISTENING:
                continue
            utterance = conversation.segmenter(self.user).check(time.monotonic())
            if utterance is not None and conversation.state == LISTENING:
                self._spawn(conversation.end_sound())
                conversation.utterance(self.user, utterance)

    def muted(self, identity: str, muted: bool) -> None:
        if identity != self.user or muted == self.is_muted:
            return
        self.is_muted = muted
        log_capture.info("The microphone of %s is %s", self.user, "muted" if muted else "not muted")
        self.on_agent()

    # --- the front end of the conversation --------------------------------------------------------------------

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        session, generation = self.session, self._generation
        if session is None or not self._hello or self._side is not SpeechSide.SERVICE:
            return
        async for pcm in parts:
            if generation != self._generation:
                return
            await session.play(pcm)
        if generation == self._generation:
            await session.wait_playout()

    async def speak_items(self, items: Sequence[SpeechItem], on_start: Callable[[], None]) -> None:
        if self.session is None or not self._hello or not items:
            return
        ended: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        load = self._load
        self._waiting = _WaitingOutput(output=items[0].output, last=items[-1].index, ended=ended, on_start=on_start)
        for item in items:
            await self._send(topic=messages.SPEECH_TOPIC, item=messages.speech_item(item=item), load=load)
        try:
            await asyncio.wait_for(ended, self._report_timeout_s)
        except asyncio.TimeoutError:
            log_feedback.warning("No playback report of %s for the output %s in %.0f s: the output ended", self.user,
                                 items[0].output, self._report_timeout_s)
        finally:
            if self._waiting is not None and self._waiting.ended is ended:
                self._waiting = None

    def output_channels(self) -> Sequence[OutputChannel]:
        return [self._channel]

    def on_state(self, state: str) -> None:
        self.on_agent()

    def on_agent(self) -> None:
        conversation = self.conversation
        if conversation is not None and self._hello and self._ready.is_set():
            self._spawn(self._send_content(item=self._state_item(conversation=conversation), load=self._load))

    def _state_item(self, conversation: Conversation) -> JsonObject:
        agent_state = conversation.agent_state
        return messages.state_item(state=conversation.state, muted=self.is_muted, agent=conversation.agent,
                                   agent_state=agent_state.value if agent_state is not None else None,
                                   chat=conversation.agent_chat, status=conversation.latest_status)

    # --- content items ---------------------------------------------------------------------------------------------

    async def _send_entry(self, output: Output, at: float) -> None:
        """A new conversation entry. It comes after the history entries, and not a second time."""
        if not self._hello or self.conversation is None:
            return                              # no connection: nothing is sent and nothing is kept
        load = self._load
        entry_id = await output.entry if output.entry is not None else None
        while load == self._load and self._hello and not self._loaded.is_set():
            await asyncio.sleep(0.02)           # the history entries of this load come first
        if load != self._load or (entry_id is not None and entry_id <= self._history_max):
            return
        entry = HistoryEntry(conversation=self.conversation.key, kind=entry_kind(output=output), text=output.text,
                             agent=output.agent, original=output.original, language=output.language,
                             notice_kind=output.notice_kind)
        await self._send_content(item=messages.entry_item(entry=entry, entry_id=entry_id, history=False),
                                 load=load, at=iso_time(seconds=at))

    async def _send_content(self, item: JsonObject, load: int, at: str | None = None) -> None:
        await self._send(topic=messages.CONTENT_TOPIC, item=item, load=load, at=at)

    async def _send(self, topic: str, item: JsonObject, load: int, at: str | None = None) -> None:
        """Send one item as one text stream, with the number of its Hello. An item of an earlier Hello is not
        sent. The content items of one Hello get an increasing ``seq``."""
        async with self._send_lock:
            session = self.session
            if session is None or not self._hello or load != self._load:
                return
            body = dict(item)
            body["load"] = load
            if topic == messages.CONTENT_TOPIC:
                body["seq"] = self._seq + 1
                body["time"] = at or iso_time(seconds=time.time())
            text = messages.encode(item=body)
            if len(text.encode()) > messages.ITEM_MAX:
                log.warning("An item %s for %s is larger than 1 MiB: it is not sent", item.get("type"), self.user)
                return
            log.debug("Item %s for %s", item.get("type"), self.user)
            try:
                await session.send_text(topic, text, self.user)
            except Exception as exc:  # noqa: BLE001 - the room can end at each time; the history keeps the entries
                log.warning("An item %s was not sent to %s: %s", item.get("type"), self.user, exc)
                return
            if topic == messages.CONTENT_TOPIC:
                self._seq += 1                  # only a sent item takes a number: the numbers have no gap


__all__ = ["Connection", "ContentChannel", "FRONT_END", "HELLO_WAIT_S"]
