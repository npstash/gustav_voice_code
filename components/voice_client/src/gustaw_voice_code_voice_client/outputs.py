"""The output channels of the voice client.

An ``Output`` is one item for the user: a reply, a notice, a message of the voice client, a status cue or a
sound. Each ``OutputChannel`` delivers the kinds that it can carry, e.g. speech or text. ``Outputs`` sends each
output to each channel that accepts it. Each channel delivers one output at a time, in the order of the
calls. Between the end of one delivery and the start of the next, a channel waits for its gap.
The gap of a channel is the key ``outputs.<channel ID>.gap_s``, or the default gap of the channel.
"""
from __future__ import annotations

import asyncio
import enum
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.pcm import Pcm

log = logs.get("feedback")

# A delivery that a channel prepared. Outputs calls it when the channel is free and the gap is over.
Delivery = Callable[[], Awaitable[None]]


class OutputKind(enum.StrEnum):
    REPLY = "reply"          # the reply of an agent to a command
    NOTICE = "notice"        # a notice of an agent, e.g. a background result or a failure
    MESSAGE = "message"      # a message of the voice client, e.g. "The agent is busy."
    CUE = "cue"              # a status cue while the agent works
    SOUND = "sound"          # a sound of the voice client
    INPUT = "input"          # a spoken command of the user as text, for a channel that shows the conversation
    KIT_REPLY = "kit_reply"  # the reply of an agent to the kit command of a new chat; it is not spoken


@dataclass(frozen=True)
class Output:
    kind: OutputKind
    text: str = ""
    language: str = "en"
    pcm: Pcm | None = None   # only for SOUND


class OutputChannel(Protocol):
    """A way to give outputs to the user."""

    @property
    def id(self) -> str:
        """The ID in the configuration keys ``outputs.<id>.*``."""

    @property
    def default_gap_s(self) -> float:
        """The gap when the configuration has no key ``outputs.<id>.gap_s``."""

    def accepts(self, output: Output) -> bool:
        """True if the channel can carry this output."""

    async def prepare(self, output: Output) -> Delivery:
        """Do the work that need not wait for the channel, e.g. the speech of the first sentence.

        Give the delivery. The delivery returns when the output ended, e.g. when the speech played.
        """


@dataclass(eq=False)
class _Lane:
    channel: OutputChannel
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_end: float = float("-inf")


class Outputs:
    """The output channels. ``gap_s(channel ID, default)`` gives the gap of a channel."""

    def __init__(self, gap_s: Callable[[str, float], float], clock: Callable[[], float] = time.monotonic):
        self._gap_s = gap_s
        self._clock = clock
        self._lanes: list[_Lane] = []

    def add(self, channel: OutputChannel) -> None:
        if any(lane.channel.id == channel.id for lane in self._lanes):
            raise ValueError(f"two output channels have the ID {channel.id}")
        self._lanes.append(_Lane(channel))

    @property
    def ids(self) -> list[str]:
        return [lane.channel.id for lane in self._lanes]

    @property
    def busy(self) -> bool:
        """A channel delivers an output now."""
        return any(lane.lock.locked() for lane in self._lanes)

    async def send(self, output: Output) -> None:
        """Give the output to each channel that accepts it. Return when each of them delivered it."""
        lanes = [lane for lane in self._lanes if lane.channel.accepts(output)]
        results = await asyncio.gather(*(self._deliver(lane, output) for lane in lanes), return_exceptions=True)
        for lane, result in zip(lanes, results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                log.warning("The output channel %s did not deliver a %s: %s", lane.channel.id, output.kind, result)

    async def _deliver(self, lane: _Lane, output: Output) -> None:
        delivery = await lane.channel.prepare(output)
        async with lane.lock:
            wait = lane.last_end + self._gap_s(lane.channel.id, lane.channel.default_gap_s) - self._clock()
            if wait > 0:
                log.debug("The %s of the channel %s waits %.1f s for the gap", output.kind, lane.channel.id, wait)
                await asyncio.sleep(wait)
            try:
                await delivery()
            finally:
                lane.last_end = self._clock()
