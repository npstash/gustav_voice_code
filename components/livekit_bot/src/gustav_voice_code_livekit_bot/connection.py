"""The connection of one user: the app of the user in its room, and the front end of its conversation.

One object exists for each user of the app. A Hello with the session ID of the login opens the conversation
``livekit/<user ID>`` with the history store. It gives the audio of the app to the segmenter of the user, plays the speech of the conversation,
sends the content items, answers the RPC calls of the app and applies its participant attributes. A new participant
with the identity of the user replaces the earlier one.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping, Sequence

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.client import (RECORDING_STATES, SPEAKING, Conversation, SpeechOff, UnknownEntry,
                                                   VoiceClient)
from gustav_voice_code_voice_client.commands import CommandError, UnknownChoice, UnknownCommand
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.history import HistoryEntry, entry_kind, iso_time
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.outputs import TEXT_MODE, Delivery, Output, OutputChannel, OutputKind
from gustav_voice_code_voice_client.passwords import PasswordRefusedError
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.timing import SpokenWord
from gustav_voice_code_voice_client.user_settings import SettingRefusedError
from gustav_voice_code_voice_client.users import (LoginBlockedError, LoginRefusedError, SessionEndedError,
                                                  UserSession)

from . import messages
from .messages import RpcRefused
from .sdk import RoomError, RoomSession

log = logs.get("watchdog")
log_capture = logs.get("voice_capture")
log_feedback = logs.get("feedback")

FRONT_END = "livekit"            # the front end ID of the conversations of the app
LOAD_WAIT_S = 20.0               # LOAD_WAIT: the longest wait of an output for the end of the first load
SESSION_KEEP_S = 60.0            # SESSION_START_WAIT: the time of a session whose app is not in the room
SEND_TIMEOUT_S = 10.0            # SEND_TIMEOUT: the longest time to send one item
PLAY_MARGIN_S = 10.0             # PLAY_MARGIN: the longest time to play audio is its length and this time
HELLO_WAIT_S = 10.0              # the time after a join until a WARNING for a missing Hello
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


class Connection:
    """The connection of one user, and the ``FrontEnd`` of its conversation.

    ``touch()`` tells the room link that the room is needed now. ``on_session_lost()`` tells the front end that the
    session of the user ended while the app is in the room: livekit_bot leaves the room, and the app logs in again.
    """

    def __init__(self, user_id: str, client: VoiceClient, *, history_load: int, touch: Callable[[], None],
                 on_session_lost: Callable[[], None], session_keep_s: float = SESSION_KEEP_S,
                 hello_wait_s: float = HELLO_WAIT_S, load_wait_s: float = LOAD_WAIT_S,
                 send_timeout_s: float = SEND_TIMEOUT_S,
                 play_margin_s: float = PLAY_MARGIN_S):
        self.user_id = user_id
        self._on_session_lost = on_session_lost
        self._session_keep_s = session_keep_s
        self._load_wait_s = load_wait_s
        self._send_timeout_s = send_timeout_s
        self._play_margin_s = play_margin_s
        self._client = client
        self._history_load = history_load
        self._touch = touch
        self._hello_wait_s = hello_wait_s
        self.session: RoomSession | None = None
        self.conversation: Conversation | None = None
        self._user_session: UserSession | None = None      # the session of the last Hello
        self._settings_lock = asyncio.Lock()       # the changes of the settings keep their order
        self._opening: asyncio.Task[None] | None = None
        self._sid: str | None = None               # the presence of the app in the room
        self._sid_at = 0.0                         # the time of the join event of the presence
        self._hello_at = float("-inf")             # the time of the last Hello
        self._hello = False
        self._replacing = False                    # the last Hello can be of another app than the known presence
        self._greeted = False                      # the known presence sent a Hello already
        self._seen_until = 0.0                     # the end of the wait of the start items for a join event
        self.is_muted = False
        self._attributes = messages.AppAttributes.of(attributes={})    # the last participant attributes of the app
        self._seq = 0
        self._load = 0                             # the number of the last Hello
        self._send_lock = asyncio.Lock()
        self._seen = asyncio.Event()               # the room told the join of the app
        self._ready = asyncio.Event()              # the catalog and the first state are sent
        self._loaded = asyncio.Event()             # the history entries are sent
        self._speech_ready = asyncio.Event()       # the audio track is there
        self._history_last: int | None = None       # the last entry of the history at the connect
        self._generation = 0                       # changes at each end of a connection
        self._tasks: set[asyncio.Task[None]] = set()
        self._timer: asyncio.Task[None] | None = None
        self._rejoin_timer: asyncio.Task[None] | None = None    # runs while the app of the Hello is not known
        self._hello_timer: asyncio.Task[None] | None = None
        self._timing_tail: asyncio.Task[None] | None = None     # the last send of a speech_timing item
        self._channel = ContentChannel(send=self._send_entry)

    @property
    def username(self) -> str:
        """The username, for the log and for the app."""
        return self._client.users.username(user_id=self.user_id)

    @property
    def present(self) -> bool:
        """The app of the user is in the room."""
        return self._sid is not None

    def _spawn(self, work: Coroutine[object, object, None]) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("Connection of %s: a task failed", self.username, exc_info=task.exception())

    # --- the room ----------------------------------------------------------------------------------

    def attach(self, session: RoomSession) -> None:
        """livekit_bot joined the room of the user."""
        self.session = session

    def participant_joined(self, identity: str, sid: str) -> None:
        if identity != self.user_id or sid == self._sid:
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
                log.warning("The join event of %s came after the start items of its Hello", self.username)
            return
        if self._sid is not None:
            log_capture.info("Connection of %s: a new connection replaces the earlier one", self.username)
            self._end(reason="replaced")
            self._keep_session(reason="another connection replaced it")     # the same app can have joined again
        self._sid, self._sid_at = sid, now
        self._greeted = False
        self._touch()
        log_capture.info("The app of %s joined its room", self.username)
        self._hello_timer = asyncio.get_running_loop().create_task(self._hello_wait())

    def participant_left(self, identity: str, sid: str) -> None:
        if identity != self.user_id or sid != self._sid:
            return                              # the earlier presence of a replaced connection
        left_s = self._hello_at + JOIN_EVENT_WAIT_S - time.monotonic()
        if self._hello and self._replacing and left_s > 0:
            # The presence had a connection before this Hello: the Hello is of the app that replaces it. Its join
            # event comes later than the leave.
            log_capture.info("The earlier app of %s left its room; the app of the last Hello stays", self.username)
            self._sid = CALL_SID
            self._seen_until = time.monotonic() + left_s
            self._rejoin_timer = asyncio.get_running_loop().create_task(self._rejoin_wait(wait_s=left_s))
            return
        log_capture.info("The app of %s left its room", self.username)
        self._end(reason="the app left")
        self._sid = None
        self._keep_session(reason="the app left")
        self._attributes = messages.AppAttributes.of(attributes={})
        self._touch()

    async def _rejoin_wait(self, wait_s: float) -> None:
        """No join event came for the app of a call: the call was one of an app that left."""
        await asyncio.sleep(wait_s)
        self._rejoin_timer = None
        log_capture.info("The app of %s left its room", self.username)
        self._end(reason="the app left")
        self._sid = None
        self._keep_session(reason="the app left")
        self._touch()

    # --- the session of the user --------------------------------------------------------------------

    def _logout(self, reason: str) -> None:
        session, self._user_session = self._user_session, None
        if session is not None:
            self._client.users.logout(session=session, reason=reason)

    def _keep_session(self, reason: str) -> None:
        """The app is not in the room now. Its session stays for a time: the app can come back with a new Hello."""
        if self._user_session is not None:
            self._user_session.end_after(self._session_keep_s, reason)

    def _take_session(self, session_id: str) -> Conversation:
        """Open the conversation with the session of a Hello. A session of an earlier Hello ends."""
        try:
            session = self._client.users.session(session_id=session_id, front_end=FRONT_END)
        except SessionEndedError as exc:
            raise RpcRefused(messages.SESSION_ENDED, str(exc)) from None
        if session.user_id != self.user_id:
            raise RpcRefused(messages.SESSION_ENDED, "The session is not valid. Log in again.")
        session.keep()
        conversation = self._client.open_conversation(session_id=session_id, front_end=FRONT_END, front=self,
                                                      history=True)
        self.conversation = conversation
        if session is not self._user_session:
            self._logout(reason="a new login replaced it")
            self._user_session = session
        return conversation

    def on_session_end(self, reason: str) -> None:
        """The session of the conversation ended, e.g. an administrator set a new password."""
        self._end(reason=f"the session ended: {reason}")
        if self.present:
            self._on_session_lost()

    # --- the join events ------------------------------------------------------------------------------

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
        self._keep_session(reason="the room is lost")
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
                      self.username, exc_info=task.exception())

    async def _hello_wait(self) -> None:
        await asyncio.sleep(self._hello_wait_s)
        if self._sid is not None and not self._hello:
            log.warning("The app of %s sent no Hello in %.0f s", self.username, self._hello_wait_s)

    def _end(self, reason: str, keep_track: bool = False) -> None:
        """End the connection of the conversation: the playback stops.

        ``keep_track``: the audio track stays, for a new Hello of the same connection.
        """
        if self._hello_timer is not None:
            self._hello_timer.cancel()
            self._hello_timer = None
        self._stop_rejoin_timer()
        self._generation += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._hello:
            return
        self._hello = False
        self._ready.clear()
        self._loaded.clear()
        self._speech_ready.clear()
        session = self.session
        if session is not None:
            session.clear_playback()
            if not keep_track:
                self._spawn(session.stop_speech())
        if self.conversation is not None:
            self.conversation.end_connection()
        log_capture.info("Connection of %s ended: %s", self.username, reason)

    def close(self) -> None:
        self._end(reason="livekit_bot stops")
        self._sid = None
        for task in list(self._tasks):
            task.cancel()

    # --- RPC calls of the app --------------------------------------------------------------------------

    async def rpc(self, method: str, caller: str, payload: str) -> str:
        if caller != self.user_id:
            raise RpcRefused(messages.BAD_REQUEST, "only the user of the room can call")
        if self.session is None:
            # livekit_bot leaves the room or lost it: no item can go to the app. A call can still come.
            raise RpcRefused(messages.BAD_REQUEST, "the service is not in the room")
        if self._sid is None:
            # The room tells the join of a participant some time after the join: a call can come first. A call
            # can also come after the leave event of its app.
            self.participant_joined(identity=caller, sid=CALL_SID)
            self._wait_join_event()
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
            if method == messages.REPLAY:
                await self._replay(conversation=conversation, replay=messages.Replay.of(body=body))
                return messages.encode(messages.accepted(request=None))
            if method == messages.SETTINGS:
                asked = messages.SettingsRequest.of(body=body)
                self._spawn(self._settings(conversation=conversation, request=asked.request, change=None,
                                           load=self._load))
                return messages.encode(messages.accepted(request=asked.request))
            if method == messages.SET_SETTING:
                change = messages.SettingChange.of(body=body)
                self._spawn(self._settings(conversation=conversation, request=change.request, change=change,
                                           load=self._load))
                return messages.encode(messages.accepted(request=change.request))
            if method == messages.CHANGE_PASSWORD:
                password = messages.PasswordChange.of(body=body)
                self._spawn(self._password(conversation=conversation, change=password, load=self._load))
                return messages.encode(messages.accepted(request=password.request))
        except messages.MessageError as exc:
            raise RpcRefused(messages.BAD_REQUEST, str(exc)) from None
        except SessionEndedError as exc:
            raise RpcRefused(messages.SESSION_ENDED, str(exc)) from None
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

    async def _settings(self, conversation: Conversation, request: str, change: messages.SettingChange | None,
                        load: int) -> None:
        """Change a user setting, if ``change`` is one. Then send each user setting."""
        try:
            async with self._settings_lock:
                if change is not None:
                    await conversation.change_setting(name=change.name, value=change.value)
                item = messages.settings_item(request=request, settings=await conversation.list_settings())
        except SettingRefusedError as exc:
            item = messages.settings_item(request=request, settings=None, error=str(exc))
        except DatabaseUnavailableError:
            item = messages.settings_item(request=request, settings=None,
                                          error="The service cannot store the setting now. Try again later.")
        except SessionEndedError:
            return                              # the connection ended too
        await self._send_content(item=item, load=load)

    async def _password(self, conversation: Conversation, change: messages.PasswordChange, load: int) -> None:
        error: str | None = None
        try:
            await conversation.change_password(current=change.current, new=change.new)
        except LoginRefusedError:
            error = "The current password is wrong."
        except (PasswordRefusedError, LoginBlockedError) as exc:
            error = str(exc)
        except DatabaseUnavailableError:
            error = "The service cannot store the password now. Try again later."
        except SessionEndedError:
            return
        await self._send_content(item=messages.password_item(request=change.request, error=error), load=load)

    def _hello_call(self, hello: messages.Hello) -> JsonObject:
        if hello.protocol != messages.PROTOCOL:
            raise RpcRefused(messages.UNSUPPORTED_PROTOCOL,
                             f"the protocol {hello.protocol} is not supported; use {messages.PROTOCOL}")
        if self._sid is None:
            raise RpcRefused(messages.BAD_REQUEST, "the app is not in the room")
        conversation = self._take_session(session_id=hello.session)
        if self._hello:
            # Each Hello starts the connection again: the first load comes again, with seq from 1.
            self._end(reason="a new Hello", keep_track=True)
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
        conversation.start_connection()
        self._apply_attributes()
        log_capture.info("Hello of %s: app version %s", self.username, hello.app_version or "unknown")
        self._timer = asyncio.get_running_loop().create_task(self._segment_timer(conversation=conversation))
        self._spawn(self._start_items(conversation=conversation, load=self._load))
        return messages.welcome(conversation=conversation.key, username=self.username, load=self._load)

    async def _start_items(self, conversation: Conversation, load: int) -> None:
        """The items after each Hello: the catalog, the state, the history, then the track."""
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
        self._history_last = entries[-1].id if entries else None
        for entry in entries:
            await self._send_content(item=messages.entry_item(entry=entry, entry_id=entry.id, history=True),
                                     load=load, at=entry.time)
        await self._send_content(item=messages.history_end_item(count=len(entries)), load=load)
        session = self.session
        if load != self._load or not self._hello or session is None:
            return
        self._loaded.set()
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
        except (UnknownCommand, UnknownChoice) as exc:
            raise RpcRefused(messages.UNKNOWN_COMMAND, str(exc)) from None

    async def _run(self, conversation: Conversation, run: messages.CommandRun, load: int) -> None:
        try:
            output = await conversation.commands.run(command=run.command, choice=run.choice, value=run.value)
        except CommandError as exc:
            log.warning("Command %s of %s: %s", run.command, self.username, exc)
            return
        except SessionEndedError:
            return                              # the connection ended too
        await self._send_content(item=messages.command_output_item(request=run.request, output=output), load=load)

    async def _typed(self, conversation: Conversation, typed: messages.TypedCommand, load: int) -> None:
        reasons: list[str] = []

        def queued(waits: bool) -> None:
            if waits:
                self._spawn(self._send_content(item=messages.delivery_item(request=typed.request, result="waiting",
                                                                           reason="busy"), load=load))

        try:
            accepted = await conversation.typed(self.user_id, typed.text, TEXT_MODE, queued, reasons.append)
        except SessionEndedError:
            return                              # the connection ended too
        if accepted:
            await self._send_content(item=messages.delivery_item(request=typed.request, result="accepted"),
                                     load=load)
        else:
            await self._send_content(item=messages.delivery_item(request=typed.request, result="failed",
                                                                 reason=reasons[-1] if reasons else None), load=load)

    # --- audio of the app ----------------------------------------------------------------------------------

    def audio(self, identity: str, pcm16k: bytes) -> None:
        conversation = self.conversation
        if identity != self.user_id or conversation is None or not self._hello or self.is_muted:
            return
        if conversation.state in RECORDING_STATES:
            utterance = conversation.segmenter(self.user_id).feed(pcm16k, time.monotonic())
            if utterance is not None:
                conversation.utterance(self.user_id, utterance)
        else:
            conversation.speech_while_working(self.user_id, pcm16k)

    async def _segment_timer(self, conversation: Conversation) -> None:
        """End an utterance when no audio frame comes: silence, a mute and a lost path all give no frames."""
        while True:
            await asyncio.sleep(SEGMENT_CHECK_S)
            if conversation.state not in RECORDING_STATES:
                continue
            utterance = conversation.segmenter(self.user_id).check(time.monotonic())
            if utterance is not None and conversation.state in RECORDING_STATES:
                conversation.utterance(self.user_id, utterance)

    def attributes(self, identity: str, attributes: Mapping[str, str]) -> None:
        """The participant attributes of the app changed. They apply now, or at the next Hello."""
        if identity != self.user_id:
            return
        self._attributes = messages.AppAttributes.of(attributes=attributes)
        self._apply_attributes()

    def _apply_attributes(self) -> None:
        """Give the hold and the guard of the attributes to the conversation of the connection. Without a value of the
        guard, the conversation keeps the last value of the connection."""
        conversation = self.conversation
        if not self._hello or conversation is None:
            return
        if self._attributes.guard_enabled is not None:
            conversation.set_guard(enabled=self._attributes.guard_enabled)
        conversation.hold(active=self._attributes.hold)

    def muted(self, identity: str, muted: bool) -> None:
        if identity != self.user_id or muted == self.is_muted:
            return
        self.is_muted = muted
        log_capture.info("The microphone of %s is %s", self.username, "muted" if muted else "not muted")
        self.on_agent()

    # --- the front end of the conversation --------------------------------------------------------------------

    async def play(self, parts: AsyncIterator[Pcm]) -> None:
        session, generation = self.session, self._generation
        if session is None or not self._hello or not await self._wait_load(event=self._speech_ready, load=self._load):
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
        log.warning("The room of %s did not take %s in time: the connection is lost", self.username, what)
        self.disconnected()
        self._spawn(session.leave())

    def output_channels(self) -> Sequence[OutputChannel]:
        return [self._channel]

    def on_state(self, state: str) -> None:
        self.on_agent()

    def on_agent(self) -> None:
        conversation = self.conversation
        if conversation is not None and self._hello and self._ready.is_set():
            self._spawn(self._send_content(item=self._state_item(conversation=conversation), load=self._load))

    def on_speech_timing(self, entry: int, words: Sequence[SpokenWord]) -> None:
        """A sentence of the speech of an entry is made: the app gets the times of its words."""
        if self._hello and self.conversation is not None:
            self._timing_tail = self._spawn(self._send_timing(entry=entry, words=words, load=self._load,
                                                              previous=self._timing_tail))

    async def _send_timing(self, entry: int, words: Sequence[SpokenWord], load: int,
                           previous: asyncio.Task[None] | None) -> None:
        # The items of the sentences go out in the order of the sentences: each send waits for the send before it.
        if previous is not None:
            await asyncio.wait({previous})
        if await self._wait_load(event=self._loaded, load=load):
            await self._send_content(item=messages.speech_timing_item(entry=entry, words=words), load=load)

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
        entry_id = await output.entry if output.entry is not None else None
        if not self._hello or self.conversation is None:
            return                              # no connection: nothing is sent and nothing is kept
        load = self._load
        # The history entries of this load come first.
        if not await self._wait_load(event=self._loaded, load=load) \
                or (entry_id is not None and self._history_last is not None and entry_id <= self._history_last):
            return
        entry = HistoryEntry(front_end=FRONT_END, user_id=self.user_id, kind=entry_kind(output=output), text=output.text,
                             agent=output.agent, original=output.original, language=output.language,
                             notice_kind=output.notice_kind, spoken_text=output.spoken_text)
        await self._send_content(item=messages.entry_item(entry=entry, entry_id=entry_id, history=False),
                                 load=load, at=iso_time(seconds=at))

    async def _wait_load(self, event: asyncio.Event, load: int) -> bool:
        """Wait for a step of the first load. False: the load ended, or the step did not come in LOAD_WAIT."""
        deadline = time.monotonic() + self._load_wait_s
        while load == self._load and self._hello and not event.is_set():
            if time.monotonic() >= deadline:
                log.warning("The first load of %s did not end in %.0f s: an output is not sent", self.username,
                            self._load_wait_s)
                return False
            await asyncio.sleep(0.02)
        return load == self._load and self._hello

    async def _send_content(self, item: JsonObject, load: int, at: str | None = None) -> None:
        """Send one content item as one text stream, with the number of its Hello and an increasing ``seq``. An
        item of an earlier Hello is not sent."""
        async with self._send_lock:
            session = self.session
            if session is None or not self._hello or load != self._load:
                return
            body = dict(item)
            body["load"] = load
            body["seq"] = self._seq + 1
            body["time"] = at or iso_time(seconds=time.time())
            text = messages.encode(item=body)
            if len(text.encode()) > messages.ITEM_MAX:
                log.warning("An item %s for %s is larger than 1 MiB: it is not sent", item.get("type"), self.username)
                return
            log.debug("Item %s for %s", item.get("type"), self.username)
            try:
                work = session.send_text(topic=messages.CONTENT_TOPIC, text=text, identity=self.user_id)
                sent = await self._bounded(work=work, limit_s=self._send_timeout_s)
            except Exception as exc:  # noqa: BLE001 - the room can end at each time; the history keeps the entries
                log.warning("An item %s was not sent to %s: %s", item.get("type"), self.username, exc)
                return
            if not sent:
                self._lost(session=session, what=f"an item {item.get('type')}")
                return
            if load == self._load:              # else a new Hello came during the send: its numbers start at 1
                self._seq += 1                  # only a sent item takes a number: the numbers have no gap


__all__ = ["Connection", "ContentChannel", "FRONT_END", "HELLO_WAIT_S"]
