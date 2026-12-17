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
from gustaw_voice_code_voice_client.client import (LISTENING, SPEAKING, Conversation, SpeechOff, SpeechSide,
                                                   UnknownEntry, VoiceClient)
from gustaw_voice_code_voice_client.commands import (CommandError, CommandOutput, NotAllowed, UnknownChoice,
                                                     UnknownCommand)
from gustaw_voice_code_voice_client.history import HistoryEntry, entry_kind, iso_time
from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.outputs import TEXT_MODE, Delivery, EntryKey, Output, OutputChannel, OutputKind
from gustaw_voice_code_voice_client.pcm import Pcm
from gustaw_voice_code_voice_client.speech import SpeechItem

from . import messages
from .messages import RpcRefused
from .sdk import RoomError, RoomSession
from .users import User, UserStoreError

log = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_feedback = logs.get("feedback")

FRONT_END = "livekit"            # the front end ID of the conversations of the app
LOAD_WAIT_S = 20.0               # LOAD_WAIT: the longest wait of an output for the end of the first load
USER_CHECK_S = 5.0               # USER_CHECK: the interval of the check that the user exists
USER_MISSES = 2                  # USER_MISSES: the checks in a row without the user that end its connection
SEND_TIMEOUT_S = 10.0            # SEND_TIMEOUT: the longest time to send one item
PLAY_MARGIN_S = 10.0             # PLAY_MARGIN: the longest time to play audio is its length and this time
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
    Restart bot ran and its answer is sent. ``find_user()`` reads the user from the user store: the
    administrator flag of the conversation is always the present one. ``on_removed()`` tells the front end that
    the user does not exist any more: the connection ends.
    """

    def __init__(self, user: str, client: VoiceClient, *, history_load: int, report_timeout_s: float,
                 touch: Callable[[], None], on_restart: Callable[[], None],
                 find_user: Callable[[], User | None], on_removed: Callable[[], None],
                 hello_wait_s: float = HELLO_WAIT_S, load_wait_s: float = LOAD_WAIT_S,
                 user_check_s: float = USER_CHECK_S, send_timeout_s: float = SEND_TIMEOUT_S,
                 play_margin_s: float = PLAY_MARGIN_S):
        self.user = user
        self._find_user = find_user
        self._on_removed = on_removed
        self._load_wait_s = load_wait_s
        self._user_check_s = user_check_s
        self._send_timeout_s = send_timeout_s
        self._play_margin_s = play_margin_s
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
        self._hello = False
        self._replacing = False                    # the last Hello can be of another app than the known presence
        self._greeted = False                      # the known presence sent a Hello already
        self._seen_until = 0.0                     # the end of the wait of the start items for a join event
        self._side = SpeechSide.SERVICE
        self.is_muted = False
        self._seq = 0
        self._load = 0                             # the number of the last Hello
        self._send_lock = asyncio.Lock()
        self._seen = asyncio.Event()               # the room told the join of the app
        self._ready = asyncio.Event()              # the catalog and the first state are sent
        self._loaded = asyncio.Event()             # the history entries are sent
        self._speech_ready = asyncio.Event()       # the sounds are sent, or the audio track is there
        self._history_last: EntryKey | None = None       # the last entry of the history at the connect
        self._generation = 0                       # changes at each end of a connection
        self._waiting: _WaitingOutput | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._timer: asyncio.Task[None] | None = None
        self._user_timer: asyncio.Task[None] | None = None
        self._rejoin_timer: asyncio.Task[None] | None = None    # runs while the app of the Hello is not known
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
            self._stop_rejoin_timer()
            self._replacing = False             # the app of the Hello is known now
            self._greeted = not self._seen.is_set()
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
        self._greeted = False
        self._touch()
        log_capture.info("The app of %s joined its room", self.user)
        if self.conversation is None:
            self.conversation = self._client.open_conversation(
                front_end=FRONT_END, user=self.user, front=self, history=True, administrator=False,
                read_administrator=self._administrator_now)
        self._start_conversation(conversation=self.conversation)
        self._read_user(conversation=self.conversation)
        self._hello_timer = asyncio.get_running_loop().create_task(self._hello_wait())
        self._user_timer = asyncio.get_running_loop().create_task(self._watch_user(conversation=self.conversation))

    def participant_left(self, identity: str, sid: str) -> None:
        if identity != self.user or sid != self._sid:
            return                              # the earlier presence of a replaced connection
        left_s = self._hello_at + JOIN_EVENT_WAIT_S - time.monotonic()
        if self._hello and self._replacing and left_s > 0:
            # The presence had a connection before this Hello: the Hello is of the app that replaces it. Its join
            # event comes later than the leave.
            log_capture.info("The earlier app of %s left its room; the app of the last Hello stays", self.user)
            self._sid = CALL_SID
            self._seen_until = time.monotonic() + left_s
            self._rejoin_timer = asyncio.get_running_loop().create_task(self._rejoin_wait(wait_s=left_s))
            return
        log_capture.info("The app of %s left its room", self.user)
        self._end(reason="the app left")
        self._sid = None
        self._touch()

    async def _rejoin_wait(self, wait_s: float) -> None:
        """No join event came for the app of a call: the call was one of an app that left."""
        await asyncio.sleep(wait_s)
        self._rejoin_timer = None
        log_capture.info("The app of %s left its room", self.user)
        self._end(reason="the app left")
        self._sid = None
        self._touch()

    def _wait_join_event(self) -> None:
        """The app is known only from a call: its presence ends when no join event comes in time. No leave
        event comes for such a presence."""
        self._stop_rejoin_timer()
        self._rejoin_timer = asyncio.get_running_loop().create_task(self._rejoin_wait(wait_s=JOIN_EVENT_WAIT_S))

    def _stop_rejoin_timer(self) -> None:
        if self._rejoin_timer is not None:
            self._rejoin_timer.cancel()
            self._rejoin_timer = None

    def disconnected(self) -> None:
        """livekit_bot lost the room: the connection of the user ends. The conversation stays."""
        self._end(reason="the room is lost")
        self._sid = None
        self.session = None
        self._touch()

    def _start_conversation(self, conversation: Conversation) -> None:
        """Start the conversation. After a failed start, start it again."""
        opening = self._opening
        if opening is not None and (not opening.done() or (not opening.cancelled() and opening.exception() is None)):
            return
        self._opening = asyncio.get_running_loop().create_task(conversation.start())
        self._opening.add_done_callback(self._started)

    def _started(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and task.exception() is not None:
            log.error("The conversation of %s did not start; the next Hello or typed command starts it again",
                      self.user, exc_info=task.exception())

    def _read_user(self, conversation: Conversation) -> bool:
        """Give the conversation the present administrator flag of the user. False: the user does not exist.

        With a user store that is not readable, the user has no global command.
        """
        try:
            found = self._find_user()
        except Exception as exc:  # noqa: BLE001 - an error of a provider must not end a connection or its check
            if not isinstance(exc, UserStoreError):
                log.error("User store: the check of %s failed: %s", self.user, type(exc).__name__)
            conversation.administrator = False
            return True
        conversation.administrator = found is not None and found.administrator
        return found is not None

    def _administrator_now(self) -> bool:
        """Read the user store: the present administrator flag of the user."""
        conversation = self.conversation
        if conversation is None:
            return False
        self._read_user(conversation=conversation)
        return conversation.administrator

    def _remove(self) -> None:
        log.warning("The user %s does not exist any more: its connection ends", self.user)
        self._on_removed()

    async def _watch_user(self, conversation: Conversation) -> None:
        """End the connection of a user that does not exist any more. One miss is not enough: the file can be
        half-written while someone edits it."""
        misses = 0
        while misses < USER_MISSES:
            await asyncio.sleep(self._user_check_s)
            misses = 0 if self._read_user(conversation=conversation) else misses + 1
        self._remove()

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
        self._stop_rejoin_timer()
        self._generation += 1
        waiting, self._waiting = self._waiting, None
        if waiting is not None and not waiting.ended.done():
            waiting.ended.set_result(None)
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._user_timer is not None:
            self._user_timer.cancel()
            self._user_timer = None
        if not self._hello:
            return
        self._hello = False
        self._ready.clear()
        self._loaded.clear()
        self._speech_ready.clear()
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
        if self.session is None:
            # livekit_bot leaves the room or lost it: no item can go to the app. A call can still come.
            raise RpcRefused(messages.BAD_REQUEST, "the service is not in the room")
        if self._sid is None:
            # The room tells the join of a participant some time after the join: a call can come first. A call
            # can also come after the leave event of its app.
            self.participant_joined(identity=caller, sid=CALL_SID)
            self._wait_join_event()
        if self.conversation is not None and not self._read_user(conversation=self.conversation):
            # Only the check in an interval ends the connection: the file can be half-written now.
            raise RpcRefused(messages.NOT_ALLOWED, "the user does not exist")
        try:
            body = messages.parse(text=payload)
            if method == messages.HELLO:
                return messages.encode(self._hello_call(hello=messages.Hello.of(body=body)))
            conversation = self.conversation
            if not self._hello or conversation is None:
                raise RpcRefused(messages.NO_HELLO, "send Hello first")
            if method == messages.TYPED:
                typed = messages.TypedCommand.of(body=body)
                self._start_conversation(conversation=conversation)      # again, after a failed start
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
            if method == messages.REPLAY:
                await self._replay(conversation=conversation, replay=messages.Replay.of(body=body))
                return messages.encode(messages.accepted(request=None))
            if method == messages.HOLD:
                hold = messages.Hold.of(body=body)
                waiting = self._waiting
                if hold.active and waiting is not None and not waiting.ended.done():
                    self._waiting = None        # a report of a speech item that the app stopped does not count
                conversation.hold(active=hold.active)
                return messages.encode(messages.accepted(request=None))
        except messages.MessageError as exc:
            raise RpcRefused(messages.BAD_REQUEST, str(exc)) from None
        raise RpcRefused(messages.BAD_REQUEST, f"no method {method}")

    async def _replay(self, conversation: Conversation, replay: messages.Replay) -> None:
        if not replay.active:
            conversation.stop_replay(entry_id=replay.entry)
            return
        try:
            await conversation.start_replay(entry_id=replay.entry)
        except UnknownEntry as exc:
            raise RpcRefused(messages.UNKNOWN_ENTRY, str(exc)) from None
        except SpeechOff as exc:
            raise RpcRefused(messages.SPEECH_OFF, str(exc)) from None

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
        # A second Hello can come from an app that replaces the known presence.
        self._replacing = self._greeted and self._sid != CALL_SID
        if self._sid != CALL_SID and not self._greeted and now - self._sid_at <= FRESH_PRESENCE_S:
            self._seen.set()
        self._greeted = True
        self._seen_until = now + (JOIN_EVENT_WAIT_S if self._sid == CALL_SID else PRESENCE_GRACE_S)
        if self._sid == CALL_SID:
            self._wait_join_event()             # the time for the join event starts again at each Hello
        self._start_conversation(conversation=conversation)
        conversation.start_connection(speech_side=self._side)
        log_capture.info("Hello of %s: speech side %s, app version %s", self.user, self._side.value,
                         hello.app_version or "unknown")
        self._timer = asyncio.get_running_loop().create_task(self._segment_timer(conversation=conversation))
        if self._user_timer is None:            # the check of the presence, or a new one after an earlier Hello
            self._user_timer = asyncio.get_running_loop().create_task(self._watch_user(conversation=conversation))
        self._spawn(self._start_items(conversation=conversation, load=self._load))
        return messages.welcome(conversation=conversation.key, user=self.user,
                                administrator=conversation.administrator, speech_side=self._side.value,
                                load=self._load)

    async def _start_items(self, conversation: Conversation, load: int) -> None:
        """The items after each Hello: the catalog, the state, the history, then the sounds or the track."""
        if self._opening is not None:
            with contextlib.suppress(Exception):
                await self._opening
        while load == self._load and self._hello and not self._seen.is_set() \
                and (self._rejoin_timer is not None or time.monotonic() < self._seen_until):
            await asyncio.sleep(0.02)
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
        self._history_last = entries[-1].key if entries else None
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
            try:
                await session.start_speech()
            except RoomError:
                self._lost(session=session, what="the track speech")
                return
        if load == self._load and self._hello:
            self._speech_ready.set()
            if conversation.state != SPEAKING:  # else sound 1 comes after the output, when the state changes
                await conversation.listen_sound()

    def _check(self, conversation: Conversation, run: messages.CommandRun) -> None:
        try:
            conversation.commands.check(command=run.command, choice=run.choice)
        except NotAllowed as exc:
            raise RpcRefused(messages.NOT_ALLOWED, str(exc)) from None
        except (UnknownCommand, UnknownChoice) as exc:
            raise RpcRefused(messages.UNKNOWN_COMMAND, str(exc)) from None

    async def _run(self, conversation: Conversation, run: messages.CommandRun, load: int) -> None:
        # The flag can change between the answer to the call and the run.
        if not self._read_user(conversation=conversation):
            output = CommandOutput(command=run.command, lines=["The user does not exist."], choices=[])
            await self._send_content(item=messages.command_output_item(request=run.request, output=output), load=load)
            return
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
        if session is None or not self._hello or self._side is not SpeechSide.SERVICE \
                or not await self._wait_load(event=self._speech_ready, load=self._load):
            return
        length_s = 0.0
        try:
            async for pcm in parts:
                if generation != self._generation:
                    return
                part_s = len(pcm.data) / 2 / pcm.rate
                length_s += part_s
                if not await self._bounded(work=session.play(pcm), limit_s=part_s + self._play_margin_s):
                    self._lost(session=session, what="the audio")
                    return
            if generation == self._generation \
                    and not await self._bounded(work=session.wait_playout(), limit_s=length_s + self._play_margin_s):
                self._lost(session=session, what="the end of the audio")
        except asyncio.CancelledError:
            session.clear_playback()            # a hold or the stop of a replay: the audio that waits is not played
            raise

    async def _bounded(self, work: Coroutine[object, object, None], limit_s: float) -> bool:
        """Wait for a call of the room server, at most ``limit_s``. False: it did not end. The wait does not
        depend on the call: the SDK does not end each call on a cancel."""
        task = asyncio.get_running_loop().create_task(work)
        try:
            done, _ = await asyncio.wait({task}, timeout=limit_s)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if not done:
            task.add_done_callback(lambda late: late.cancelled() or late.exception())      # nobody reads it
            task.cancel()
            return False
        task.result()
        return True

    def _lost(self, session: RoomSession, what: str) -> None:
        """The room does not take a call any more: leave it. The room link joins again."""
        if self.session is not session:
            return
        log.warning("The room of %s did not take %s in time: the connection is lost", self.user, what)
        self.disconnected()
        self._spawn(session.leave())

    async def speak_items(self, items: Sequence[SpeechItem], on_start: Callable[[], None]) -> None:
        if self.session is None or not self._hello or not items or self._side is not SpeechSide.APP:
            return
        load = self._load
        if not await self._wait_load(event=self._speech_ready, load=load):
            return                              # as a replaced connection: the output ended
        ended: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting = _WaitingOutput(output=items[0].output, last=items[-1].index, ended=ended, on_start=on_start)
        for item in items:
            if not await self._send(topic=messages.SPEECH_TOPIC, item=messages.speech_item(item=item), load=load) \
                    and not ended.done():
                ended.set_result(None)          # no report comes for an item that was not sent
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
        return messages.state_item(state=conversation.state, muted=self.is_muted, hold=conversation.held,
                                   replay=conversation.replayed_entry, agent=conversation.agent,
                                   agent_state=agent_state.value if agent_state is not None else None,
                                   chat=conversation.agent_chat, status=conversation.latest_status)

    # --- content items ---------------------------------------------------------------------------------------------

    async def _send_entry(self, output: Output, at: float) -> None:
        """A new conversation entry. It comes after the history entries, and not a second time."""
        # The history has the entry first: then an entry that is in no history of a Hello goes out as a new one.
        key = await output.entry if output.entry is not None else None
        if not self._hello or self.conversation is None:
            return                              # no connection: nothing is sent and nothing is kept
        load = self._load
        entry_id = key.id if key is not None else None
        # The history entries of this load come first.
        if not await self._wait_load(event=self._loaded, load=load) \
                or (key is not None and self._history_last is not None and key.is_in_load(last=self._history_last)):
            return
        entry = HistoryEntry(conversation=self.conversation.key, kind=entry_kind(output=output), text=output.text,
                             agent=output.agent, original=output.original, language=output.language,
                             notice_kind=output.notice_kind)
        await self._send_content(item=messages.entry_item(entry=entry, entry_id=entry_id, history=False),
                                 load=load, at=iso_time(seconds=at))

    async def _wait_load(self, event: asyncio.Event, load: int) -> bool:
        """Wait for a step of the first load. False: the load ended, or the step did not come in LOAD_WAIT."""
        deadline = time.monotonic() + self._load_wait_s
        while load == self._load and self._hello and not event.is_set():
            if time.monotonic() >= deadline:
                log.warning("The first load of %s did not end in %.0f s: an output is not sent", self.user,
                            self._load_wait_s)
                return False
            await asyncio.sleep(0.02)
        return load == self._load and self._hello

    async def _send_content(self, item: JsonObject, load: int, at: str | None = None) -> None:
        await self._send(topic=messages.CONTENT_TOPIC, item=item, load=load, at=at)

    async def _send(self, topic: str, item: JsonObject, load: int, at: str | None = None) -> bool:
        """Send one item as one text stream, with the number of its Hello. An item of an earlier Hello is not
        sent. The content items of one Hello get an increasing ``seq``. Return True for a sent item."""
        async with self._send_lock:
            session = self.session
            if session is None or not self._hello or load != self._load:
                return False
            body = dict(item)
            body["load"] = load
            if topic == messages.CONTENT_TOPIC:
                body["seq"] = self._seq + 1
                body["time"] = at or iso_time(seconds=time.time())
            text = messages.encode(item=body)
            if len(text.encode()) > messages.ITEM_MAX:
                log.warning("An item %s for %s is larger than 1 MiB: it is not sent", item.get("type"), self.user)
                return False
            log.debug("Item %s for %s", item.get("type"), self.user)
            try:
                sent = await self._bounded(work=session.send_text(topic, text, self.user), limit_s=self._send_timeout_s)
            except Exception as exc:  # noqa: BLE001 - the room can end at each time; the history keeps the entries
                log.warning("An item %s was not sent to %s: %s", item.get("type"), self.user, exc)
                return False
            if not sent:
                self._lost(session=session, what=f"an item {item.get('type')}")
                return False
            if load != self._load:
                return False                    # a new Hello came during the send: its numbers start at 1
            if topic == messages.CONTENT_TOPIC:
                self._seq += 1                  # only a sent item takes a number: the numbers have no gap
            return True


__all__ = ["Connection", "ContentChannel", "FRONT_END", "HELLO_WAIT_S"]
