"""Voice capture with Pycord.

Pycord calls the sink from its own thread. The sink gives each chunk of
48 kHz stereo PCM to the event loop of the bot.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from typing import cast

import discord
from discord.sinks import Sink

from gustav_voice_code_voice_client import logs

log = logs.get("voice_capture")


class ForwardSink(Sink):
    """Give each packet to ``on_audio(user_id, pcm, time)`` in the event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop, on_audio: Callable[[int, bytes, float], None]):
        super().__init__()
        self.loop = loop
        self.on_audio = on_audio
        self.packets = 0

    def write(self, data: object, user: object) -> None:  # noqa: D401 - Pycord interface
        if user is None:
            return
        pcm = cast(bytes, getattr(data, "pcm", data))
        if not pcm:
            return
        self.packets += 1
        user_id = cast(int, getattr(user, "id", user))
        now = time.monotonic()
        try:
            self.loop.call_soon_threadsafe(self.on_audio, int(user_id), bytes(pcm), now)
        except RuntimeError:
            pass

    def cleanup(self) -> None:
        self.finished = True


class StreamSource(discord.AudioSource):
    """Play a stream of 48 kHz stereo PCM. The bot writes it while Pycord reads it from its own thread.

    Pycord reads one frame of 20 ms each 20 ms. Without a full frame, an open stream gives silence (an
    underrun) and a closed stream gives its rest, padded to a frame, and then its end.
    """

    FRAME = 3840

    def __init__(self) -> None:
        self._data = bytearray()
        self._closed = False
        self._lock = threading.Lock()
        self.underruns = 0           # frames of silence while the stream waited for audio

    def write(self, pcm: bytes) -> None:
        with self._lock:
            self._data += pcm

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def read(self) -> bytes:
        with self._lock:
            if len(self._data) >= self.FRAME:
                frame = bytes(self._data[:self.FRAME])
                del self._data[:self.FRAME]
                return frame
            if self._closed:
                if not self._data:
                    return b""
                frame = bytes(self._data) + b"\x00" * (self.FRAME - len(self._data))
                self._data.clear()
                return frame
            self.underruns += 1
            return b"\x00" * self.FRAME

    def is_opus(self) -> bool:
        return False
