"""A fake of the module livekit.rtc, for the tests of the module that uses the LiveKit SDK.

The audio source refuses what the source of the SDK refuses: a frame whose sample rate or number of channels is
not the one of the source, and a frame whose data is shorter than its samples.
"""
from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager


class AudioFrame:
    def __init__(self, data: bytes, sample_rate: int, num_channels: int, samples_per_channel: int):
        if len(data) < num_channels * samples_per_channel * 2:
            raise ValueError("data length must be >= num_channels * samples_per_channel * sizeof(int16)")
        self.data, self.sample_rate, self.num_channels = data, sample_rate, num_channels
        self.samples_per_channel = samples_per_channel


class AudioSource:
    made: list[AudioSource] = []

    def __init__(self, sample_rate: int, num_channels: int, queue_size_ms: int = 1000):
        self.sample_rate, self.num_channels = sample_rate, num_channels
        self.data = b""
        self.waits = 0
        AudioSource.made.append(self)

    async def capture_frame(self, frame: AudioFrame) -> None:
        if (frame.sample_rate, frame.num_channels) != (self.sample_rate, self.num_channels):
            raise RuntimeError("an RtcError occurred: InvalidState - sample_rate and num_channels don't match")
        self.data += frame.data

    async def wait_for_playout(self) -> None:
        self.waits += 1

    def clear_queue(self) -> None:
        pass

    async def aclose(self) -> None:
        pass


class Publication:
    sid = "TR_1"

    async def wait_for_subscription(self) -> None:
        pass


class Participant:
    publish_never_ends = False

    def register_rpc_method(self, method: str, handler: object) -> None:
        raise RuntimeError("no registration")

    async def publish_track(self, track: object, options: object) -> Publication:
        if Participant.publish_never_ends:
            await asyncio.Event().wait()
        return Publication()

    async def unpublish_track(self, sid: str) -> None:
        pass


class Room:
    name = "room"
    left = 0

    def __init__(self) -> None:
        self.local_participant = Participant()

    def on(self, event: str, handler: object) -> None:
        pass

    async def connect(self, url: str, token: str, options: object) -> None:
        pass

    async def disconnect(self) -> None:
        Room.left += 1


class LocalAudioTrack:
    @staticmethod
    def create_audio_track(name: str, source: AudioSource) -> object:
        return source


@contextmanager
def fake_sdk() -> Iterator[None]:
    """The module of livekit_bot that uses the SDK loads this fake in the block."""
    rtc = types.ModuleType("livekit.rtc")
    for name, value in {"Room": Room, "AudioSource": AudioSource, "AudioFrame": AudioFrame,
                        "LocalAudioTrack": LocalAudioTrack, "RoomOptions": lambda auto_subscribe: None,
                        "TrackPublishOptions": lambda source: None,
                        "TrackSource": types.SimpleNamespace(SOURCE_MICROPHONE=2)}.items():
        setattr(rtc, name, value)
    names = ("livekit.rtc", "gustaw_voice_code_livekit_bot.livekit_sdk")
    earlier = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    sys.modules["livekit.rtc"] = rtc
    AudioSource.made, Room.left, Participant.publish_never_ends = [], 0, False
    try:
        yield
    finally:
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(earlier)
