"""The room server of the LiveKit Python SDK. Only this module loads the SDK."""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

import livekit.rtc as rtc
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.pcm import MODEL_RATE, Pcm
from gustav_voice_code_voice_client.resample import OutputResampler

from . import messages
from .sdk import RoomError, RoomEvents

log = logs.get("watchdog")

SPEECH_TRACK = "speech"
SOURCE_RATE = 48000          # the one rate of the audio source: it refuses a frame with another rate
QUEUE_MS = 1000              # the audio that the source holds: capture_frame waits when it is full
FRAME_MS = 20
JOIN_TIMEOUT_S = 15.0       # the longest wait for the answer of the server to a join
SUBSCRIBE_WAIT_S = 5.0      # the longest wait for the app to subscribe to the track speech
PUBLISH_TIMEOUT_S = 10.0    # the longest wait for the room to take the track speech


class LivekitSession:
    """livekit_bot in one room of the LiveKit server."""

    def __init__(self, room: rtc.Room, events: RoomEvents):
        self._room = room
        self._events = events
        self._leaving = False
        self._readers: dict[str, asyncio.Task[None]] = {}      # the reader of each subscribed audio track
        self._source: rtc.AudioSource | None = None
        self._output = OutputResampler(rate=SOURCE_RATE)       # a new one for each output
        self._publication: rtc.LocalTrackPublication | None = None
        room.on("participant_connected", self._logged(self._joined))
        room.on("participant_disconnected", self._logged(self._left))
        room.on("track_subscribed", self._logged(self._subscribed))
        room.on("track_unsubscribed", self._logged(self._unsubscribed))
        room.on("track_muted", self._logged(self._muted))
        room.on("track_unmuted", self._logged(self._unmuted))
        room.on("participant_attributes_changed", self._logged(self._attributes_changed))
        room.on("disconnected", self._logged(self._disconnected))
        room.on("reconnecting", self._logged(self._broken))

    @staticmethod
    def _logged[**P](handler: Callable[P, None]) -> Callable[P, None]:
        """A handler of a room event that writes its failure to the log: the SDK does not."""
        def handle(*args: P.args, **kwargs: P.kwargs) -> None:
            try:
                handler(*args, **kwargs)
            except Exception:  # noqa: BLE001
                log.exception("LiveKit: the handler of a room event failed")
        return handle

    def register(self) -> None:
        """Register the RPC methods. Give the participants that are in the room already."""
        for method in messages.METHODS:
            self._room.local_participant.register_rpc_method(method, self._handler(method=method))
        for participant in self._room.remote_participants.values():
            self._joined(participant)
            for publication in participant.track_publications.values():
                track = publication.track
                if track is not None and track.kind == rtc.TrackKind.KIND_AUDIO:
                    self._read(track=track, identity=participant.identity, sid=publication.sid)
                    self._events.muted(participant.identity, publication.muted)

    def _handler(self, method: str) -> Callable[[rtc.RpcInvocationData], Awaitable[str]]:
        async def handle(data: rtc.RpcInvocationData) -> str:
            try:
                return await self._events.rpc(method, data.caller_identity, data.payload)
            except messages.RpcRefused as refused:
                raise rtc.RpcError(refused.code, refused.message) from None
        return handle

    # --- events of the room ----------------------------------------------------------------------

    def _joined(self, participant: rtc.RemoteParticipant) -> None:
        self._events.participant_joined(participant.identity, participant.sid)
        self._events.attributes(participant.identity, participant.attributes)

    def _attributes_changed(self, changed_attributes: dict[str, str], participant: rtc.Participant) -> None:
        if participant.identity != self._room.local_participant.identity:
            self._events.attributes(participant.identity, participant.attributes)

    def _left(self, participant: rtc.RemoteParticipant) -> None:
        self._events.participant_left(participant.identity, participant.sid)

    def _subscribed(self, track: rtc.Track, publication: rtc.RemoteTrackPublication,
                    participant: rtc.RemoteParticipant) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            self._read(track=track, identity=participant.identity, sid=publication.sid)
            self._events.muted(participant.identity, publication.muted)

    def _unsubscribed(self, track: rtc.Track, publication: rtc.RemoteTrackPublication,
                      participant: rtc.RemoteParticipant) -> None:
        reader = self._readers.pop(publication.sid, None)
        if reader is not None:
            reader.cancel()

    def _muted(self, participant: rtc.Participant, publication: rtc.TrackPublication) -> None:
        if participant.identity != self._room.local_participant.identity:
            self._events.muted(participant.identity, True)

    def _unmuted(self, participant: rtc.Participant, publication: rtc.TrackPublication) -> None:
        if participant.identity != self._room.local_participant.identity:
            self._events.muted(participant.identity, False)

    def _disconnected(self, reason: object) -> None:
        for reader in self._readers.values():
            reader.cancel()
        self._readers.clear()
        if not self._leaving:
            log.warning("LiveKit: the connection to the room %s ended: %s", self._room.name, reason)
            self._events.disconnected()

    def _broken(self) -> None:
        """The connection broke and the SDK starts its own reconnect. livekit_bot does not use it: the SDK
        gives up after a time, and a room that it got back did not always carry the texts. The room is left;
        the room link joins again."""
        if self._leaving:
            return
        log.warning("LiveKit: the connection to the room %s broke", self._room.name)
        self._leaving = True
        for reader in self._readers.values():
            reader.cancel()
        self._readers.clear()
        asyncio.get_running_loop().create_task(self._room.disconnect())
        self._events.disconnected()

    def _read(self, track: rtc.Track, identity: str, sid: str) -> None:
        """Read an audio track as 16 kHz mono. A new track gets a new reader."""
        async def read() -> None:
            stream = rtc.AudioStream(track, sample_rate=MODEL_RATE, num_channels=1)
            try:
                async for event in stream:
                    self._events.audio(identity, bytes(event.frame.data))
            finally:
                await stream.aclose()

        old = self._readers.pop(sid, None)
        if old is not None:
            old.cancel()
        self._readers[sid] = asyncio.get_running_loop().create_task(read())

    # --- the session -------------------------------------------------------------------------------

    async def send_text(self, topic: str, text: str, identity: str) -> None:
        await self._room.local_participant.send_text(text, topic=topic, destination_identities=[identity])

    async def start_speech(self) -> None:
        if self._publication is not None:
            return
        self._output = OutputResampler(rate=SOURCE_RATE)
        self._source = rtc.AudioSource(SOURCE_RATE, 1, queue_size_ms=QUEUE_MS)
        track = rtc.LocalAudioTrack.create_audio_track(SPEECH_TRACK, self._source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        # The wait does not depend on the call: the SDK does not end each call on a cancel.
        publish = asyncio.ensure_future(self._room.local_participant.publish_track(track, options))
        try:
            done, _ = await asyncio.wait({publish}, timeout=PUBLISH_TIMEOUT_S)
        except asyncio.CancelledError:
            publish.cancel()
            raise
        if not done:
            publish.add_done_callback(lambda late: late.cancelled() or late.exception())      # nobody reads it
            publish.cancel()
            raise RoomError(f"the room did not take the track {SPEECH_TRACK} in {PUBLISH_TIMEOUT_S:.0f} s")
        self._publication = publish.result()
        # The first audio must not play before the app gets the track.
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._publication.wait_for_subscription(), SUBSCRIBE_WAIT_S)

    async def stop_speech(self) -> None:
        publication, self._publication = self._publication, None
        source, self._source = self._source, None
        if publication is not None:
            with contextlib.suppress(Exception):
                await self._room.local_participant.unpublish_track(publication.sid)
        if source is not None:
            with contextlib.suppress(Exception):
                await source.aclose()

    async def play(self, pcm: Pcm) -> None:
        await self._capture(output=self._output, data=self._output.feed(pcm))

    async def _capture(self, output: OutputResampler, data: bytes) -> None:
        source = self._source
        if source is None:
            return
        step = SOURCE_RATE * FRAME_MS // 1000 * 2
        for start in range(0, len(data), step):
            chunk = data[start:start + step]
            if not self._plays(source=source, output=output):
                return
            await source.capture_frame(rtc.AudioFrame(data=chunk, sample_rate=SOURCE_RATE, num_channels=1,
                                                      samples_per_channel=len(chunk) // 2))

    def _plays(self, source: rtc.AudioSource, output: OutputResampler) -> bool:
        """The audio track still has this source, and the output was not cut."""
        return self._source is source and self._output is output

    async def wait_playout(self) -> None:
        output = self._output
        await self._capture(output=output, data=output.flush())
        source = self._source
        if source is not None and self._plays(source=source, output=output):
            self._output = OutputResampler(rate=SOURCE_RATE)
            await source.wait_for_playout()

    def clear_playback(self) -> None:
        self._output = OutputResampler(rate=SOURCE_RATE)
        if self._source is not None:
            self._source.clear_queue()

    async def server_addresses(self) -> frozenset[str]:
        stats = await self._room.get_rtc_stats()
        return frozenset(entry.remote_candidate.candidate.address
                         for entry in (*stats.publisher_stats, *stats.subscriber_stats)
                         if entry.WhichOneof("stats") == "remote_candidate")

    async def leave(self) -> None:
        self._leaving = True
        for reader in self._readers.values():
            reader.cancel()
        self._readers.clear()
        with contextlib.suppress(Exception):
            await self._room.disconnect()


class LivekitServer:
    """The LiveKit server through the SDK."""

    async def join(self, url: str, token: str, events: RoomEvents) -> LivekitSession:
        room = rtc.Room()
        session = LivekitSession(room=room, events=events)
        # A join at the start of the server can stay without an answer, and the SDK does not end it on a
        # cancel. Thus the wait has a limit, and a join that is too late is left again.
        connect = asyncio.get_running_loop().create_task(
            room.connect(url, token, rtc.RoomOptions(auto_subscribe=True)))
        try:
            done, _ = await asyncio.wait({connect}, timeout=JOIN_TIMEOUT_S)
        except asyncio.CancelledError:          # livekit_bot stops during the join
            connect.add_done_callback(lambda late: self._leave_late(late=late, room=room))
            connect.cancel()
            raise
        if not done:
            connect.add_done_callback(lambda late: self._leave_late(late=late, room=room))
            connect.cancel()
            raise RoomError(f"no answer to the join in {JOIN_TIMEOUT_S:.0f} s")
        try:
            connect.result()
        except Exception as exc:  # noqa: BLE001 - the SDK raises its own errors for each failed join
            raise RoomError(str(exc)) from exc
        try:
            session.register()
        except Exception as exc:  # noqa: BLE001 - livekit_bot is in the room, but cannot serve it: leave it
            await session.leave()
            events.disconnected()
            raise RoomError(str(exc)) from exc
        return session

    @staticmethod
    def _leave_late(late: asyncio.Task[None], room: rtc.Room) -> None:
        """A join that got its answer after the limit: leave the room, the room link joined again already."""
        if not late.cancelled() and late.exception() is None:
            asyncio.get_running_loop().create_task(room.disconnect())


__all__ = ["LivekitServer", "LivekitSession"]
