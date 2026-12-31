"""What livekit_bot uses of a room server. The LiveKit SDK implements it; tests give a fake.

``RoomServer.join`` makes livekit_bot a participant of one room. The room gives its events to a ``RoomEvents``.
A text goes to one participant as one text stream. An RPC call of a participant gets its answer from
``RoomEvents.rpc``.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from gustav_voice_code_voice_client.pcm import Pcm


class RoomError(Exception):
    """The room server refused a join, or the connection to the room failed."""


class RoomEvents(Protocol):
    """The events of one room, for livekit_bot."""

    def participant_joined(self, identity: str, sid: str) -> None:
        """A participant is in the room. ``sid`` is the ID of this presence: a new join has a new one."""
        ...

    def participant_left(self, identity: str, sid: str) -> None:
        ...

    def audio(self, identity: str, pcm16k: bytes) -> None:
        """Audio of the track of a participant: 16 kHz mono 16-bit PCM."""
        ...

    def muted(self, identity: str, muted: bool) -> None:
        """The audio track of a participant is muted or not muted."""
        ...

    def attributes(self, identity: str, attributes: Mapping[str, str]) -> None:
        """All participant attributes of a participant: at its join and after each change."""
        ...

    def disconnected(self) -> None:
        """The connection to the room ended or broke, without a request of livekit_bot."""
        ...

    async def rpc(self, method: str, caller: str, payload: str) -> str:
        """An RPC call of a participant. Return the answer. Raise RpcRefused to refuse it."""
        ...


class RoomSession(Protocol):
    """livekit_bot as a participant of one room."""

    async def send_text(self, topic: str, text: str, identity: str) -> None:
        """Send one text stream to a participant. The text streams of a topic keep their order."""
        ...

    async def start_speech(self) -> None:
        """Publish the audio track ``speech``. Return when a participant gets it, or after a short wait. Raise
        RoomError when the room does not take the track in time."""
        ...

    async def stop_speech(self) -> None:
        """Take the audio track ``speech`` away."""
        ...

    async def play(self, pcm: Pcm) -> None:
        """Put one part of an output into the audio track: mono PCM of any sample rate. Only one task calls it at
        a time."""
        ...

    async def wait_playout(self) -> None:
        """The output has no more parts. Return when the audio track played each part: an estimate of the sender."""
        ...

    def clear_playback(self) -> None:
        """Cut the output: drop its audio that waits in the audio track."""
        ...

    async def server_addresses(self) -> frozenset[str]:
        """The IP addresses that the room server announces for the media, also the ones of its local network."""
        ...

    async def leave(self) -> None:
        ...


class RoomServer(Protocol):
    async def join(self, url: str, token: str, events: RoomEvents) -> RoomSession:
        """Join a room with a token. Raise RoomError when the join fails."""
        ...


__all__ = ["RoomError", "RoomEvents", "RoomServer", "RoomSession"]
