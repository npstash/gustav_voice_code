"""The output channels of the voice client.

An ``Output`` is one item for the user: a reply, a notice, a message of the voice client, a status cue, a
sound or a command of the user as text. Each ``OutputChannel`` delivers the kinds that it can carry, e.g. speech or text. ``Outputs`` sends each
output to each channel that accepts it. Each channel delivers one output at a time, in the order of the
calls: an output takes its turn in each channel before the channel prepares it. Between the end of one delivery and the start of the next, a channel waits for its gap.
The gap of a channel is the key ``outputs.<channel ID>.gap_s`` of voice_client, or the gap that the channel gives, e.g.
from the configuration of its front end.
"""
from __future__ import annotations

import asyncio
import enum
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.spoken_text import Source, SpokenText

log = logs.get("feedback")

# A delivery that a channel prepared. Outputs calls it when the channel is free and the gap is over.
Delivery = Callable[[], Awaitable[None]]


class OutputKind(enum.StrEnum):
    REPLY = "reply"          # the reply of an agent to a command
    NOTICE = "notice"        # a notice of an agent, e.g. a background result or a failure
    MESSAGE = "message"      # a message of the voice client, e.g. "The agent is busy."
    CUE = "cue"              # a status cue while the agent works
    SOUND = "sound"          # a sound of the voice client
    INPUT = "input"          # a command of the user as text, for a channel that shows the conversation
    KIT_REPLY = "kit_reply"  # the reply of an agent to the kit command of a new chat; it is not spoken


VOICE_MODE, TEXT_MODE = "voice", "text"      # the mode of an input: spoken or typed


@dataclass(frozen=True)
class Output:
    """One item for the user.

    ``mode``: the mode of an INPUT. ``original``: for a spoken input, the transcription before the guard.
    ``notice_kind``: the kind of a NOTICE of an agent.
    ``entry`` gives the ID of the history entry of the output, or None when the history store failed; it is
    None for an output without a history entry.
    ``spoken``: the text that the speech filters made for the speech of a reply or a notice, with its map to
    ``text``; None: the channel ``voice`` speaks ``text``.
    """
    kind: OutputKind
    text: str = ""
    language: str = "en"
    pcm: Pcm | None = None   # only for SOUND
    mode: str = ""
    original: str | None = None
    notice_kind: str | None = None
    command_id: str | None = None
    agent: str = ""
    entry: asyncio.Future[int | None] | None = None
    spoken: SpokenText | None = None

    @property
    def spoken_text(self) -> str | None:
        """The text of the speech filters, or None."""
        return None if self.spoken is None else self.spoken.text

    @property
    def speech_text(self) -> str:
        """The text that the channel ``voice`` speaks."""
        return self.text if self.spoken is None else self.spoken.text

    def text_source(self, start: int, end: int) -> Source:
        """The range of ``text`` that the characters ``start`` to ``end`` of ``speech_text`` come from."""
        return (start, end) if self.spoken is None else self.spoken.source(start=start, end=end)


class OutputChannel(Protocol):
    """A way to give outputs to the user."""

    @property
    def id(self) -> str:
        """The ID in the configuration keys ``outputs.<id>.*``."""

    @property
    def default_gap_s(self) -> float:
        """The gap when the configuration of voice_client has no key ``outputs.<id>.gap_s``."""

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
    turn: asyncio.Future[None] | None = None     # it ends when the last output of the channel ended


class Outputs:
    """The output channels. ``gap_s(channel ID, default)`` gives the gap of a channel.

    ``speech_channel``: the ID of the channel that speaks. A text output that this channel gets is speech from the
    call of ``send`` until its end, also while it waits. ``on_speech()`` comes at each start and end of speech.
    """

    def __init__(self, gap_s: Callable[[str, float], float], clock: Callable[[], float] = time.monotonic, *,
                 speech_channel: str | None = None, on_speech: Callable[[], None] = lambda: None):
        self._gap_s = gap_s
        self._clock = clock
        self._lanes: list[_Lane] = []
        self._speech_channel = speech_channel
        self._on_speech = on_speech
        self._speech = 0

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

    @property
    def speaking(self) -> bool:
        """The speech channel has a text output that plays or waits."""
        return self._speech > 0

    async def send(self, output: Output, wanted: Callable[[], bool] = lambda: True, *,
                   only: str | None = None) -> None:
        """Give the output to each channel that accepts it. Return when each of them delivered it.

        ``wanted()``: False drops the output in each channel whose delivery did not start. A delivery that
        started ends normally. ``only``: the ID of the one channel that gets the output.
        """
        lanes = [lane for lane in self._lanes
                 if (only is None or lane.channel.id == only) and lane.channel.accepts(output)]
        speech = output.kind is not OutputKind.SOUND and any(lane.channel.id == self._speech_channel
                                                             for lane in lanes)
        if speech:
            self._speech += 1
            self._on_speech()
        try:
            results = await asyncio.gather(*(self._deliver(lane, output, wanted) for lane in lanes),
                                           return_exceptions=True)
        finally:
            if speech:
                self._speech -= 1
                self._on_speech()
        for lane, result in zip(lanes, results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                log.warning("The output channel %s did not deliver a %s: %s", lane.channel.id, output.kind, result)

    async def _deliver(self, lane: _Lane, output: Output, wanted: Callable[[], bool]) -> None:
        # The turn is taken before the work of the channel: an output whose work ends first does not go first.
        before, turn = lane.turn, asyncio.get_running_loop().create_future()
        lane.turn = turn
        try:
            delivery = await lane.channel.prepare(output)
            if before is not None:
                await asyncio.shield(before)         # a cancel of this output must not end the turn before it
            async with lane.lock:
                wait = lane.last_end + self._gap_s(lane.channel.id, lane.channel.default_gap_s) - self._clock()
                if wait > 0 and wanted():
                    log.debug("The %s of the channel %s waits %.1f s for the gap", output.kind, lane.channel.id, wait)
                    await asyncio.sleep(wait)
                if not wanted():
                    # The output waited for its speech, for the channel or for the gap: it is not delivered.
                    log.debug("The %s of the channel %s is dropped: %s", output.kind, lane.channel.id, output.text)
                    return
                try:
                    await delivery()
                finally:
                    lane.last_end = self._clock()
        finally:
            # Also for an output that failed, was dropped or was cancelled: the next one must not wait for ever.
            # Such an output can end before the output before it: its turn ends only after that one.
            if before is None or before.done():
                turn.set_result(None)
            else:
                before.add_done_callback(lambda ended: turn.set_result(None))
            if lane.turn is turn and turn.done():
                lane.turn = None
