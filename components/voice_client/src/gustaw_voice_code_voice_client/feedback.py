"""Spoken output and status cues.

``play(stream)`` plays a stream of mono PCM parts (``Pcm``) without pauses and returns when it ends.
``parts(sentence, language)`` makes the PCM parts of one sentence.
The output channel ``voice`` makes the parts of a text in order and starts the playback after PREBUFFER
of speech: the next parts are made while the stream plays.
With the speech side ``app``, the channel makes no speech: it gives the speech items of each output.
Without a voice connection, the channel delivers nothing.
During a hold, the channel plays nothing: it keeps each reply, notice and message for the time after the hold.
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass

from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.outputs import Delivery, Output, OutputKind, Outputs
from gustaw_voice_code_voice_client.pcm import Pcm
from gustaw_voice_code_voice_client.speech import SpeechItem

log = logs.get("feedback")

MESSAGES = {
    "en": {
        "incomplete": "The input was incomplete. Say it again.",
        "no_command": "I did not get a command.",
        "unreachable": "Server not reachable.",
        "stopped": "The agent is stopped.",
        "busy": "The agent is busy.",
        "refused": "The server refused the command.",
        "retrying": "Please wait, retrying.",
        "delivery_failed": "Command delivery failed.",
        "session_gone": "The session was gone. Say the command again.",
        "empty_reply": "The agent gave no answer.",
        "error": "Error.",
        "too_short": "Cannot understand, utterance too short.",
        "held_skipped": "{count} messages were not spoken. They are in the chat.",
    },
    "pl": {
        "incomplete": "Polecenie było niepełne. Powtórz je.",
        "no_command": "Nie rozpoznałem polecenia.",
        "unreachable": "Serwer jest niedostępny.",
        "stopped": "Agent jest zatrzymany.",
        "busy": "Agent jest zajęty.",
        "refused": "Serwer odrzucił polecenie.",
        "retrying": "Proszę czekać, ponawiam.",
        "delivery_failed": "Nie udało się dostarczyć polecenia.",
        "session_gone": "Sesji już nie było. Powtórz polecenie.",
        "empty_reply": "Agent nie dał odpowiedzi.",
        "error": "Błąd.",
        "too_short": "Nie rozumiem, wypowiedź za krótka.",
        "held_skipped": "Nie odczytano wiadomości: {count}. Są na czacie.",
    },
}


def message(key: str, language: str) -> str:
    return MESSAGES.get(language, MESSAGES["en"])[key]


_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")


def sentences(text: str) -> list[str]:
    """Cut a text into sentences: after . ! ? or … and a space, and at each line break."""
    return [part.strip() for part in _SENTENCE_END.split(text) if part and part.strip()]


PREBUFFER_S = 1.0       # PREBUFFER: the speech that is made before the playback starts
HOLD_SPOKEN_MAX = 3     # HOLD_SPOKEN_MAX: with more held outputs, only their number and the latest reply are spoken
HOLD_KEEP_S = 900.0     # HOLD_KEEP: the held outputs of an ended connection wait this long for the next one


def duration_s(pcm: Pcm) -> float:
    return len(pcm.data) / 2 / pcm.rate if pcm.rate else 0.0


async def single(pcm: Pcm) -> AsyncIterator[Pcm]:
    """A stream of one part, e.g. a sound."""
    yield pcm


async def _nothing() -> None:
    """The delivery of an output that the channel does not deliver."""


@dataclass(frozen=True)
class HeldOutputs:
    """The held outputs after a hold. ``outputs``: the outputs to speak, in their order. ``skipped``: the number
    of the held outputs that are not spoken."""
    outputs: tuple[Output, ...] = ()
    skipped: int = 0


class SpeechChannel:
    """The output channel ``voice``: each output is played as one stream of parts (REQ-034).

    ``parts(sentence, language)`` makes the parts of one sentence, in order. A part enters the buffer only
    when it is complete. The playback starts when the buffer holds at least PREBUFFER of speech, or when all
    parts are made. The next parts are made while the stream plays. ``play(stream)`` plays the parts of one
    output without pauses between them and returns when the playback ends.

    ``hold(active=True)`` starts a hold: the channel cuts the output that plays, and plays nothing. It drops each
    status cue and each sound, and keeps each other output in the order of the deliveries. A held output makes
    no speech. ``take_held()`` gives the held outputs after the hold. ``released(outputs)`` names the outputs
    that are spoken after it; ``connection_ended()`` keeps those of them again that were not spoken.
    """

    id = "voice"
    default_gap_s = 0.0

    def __init__(self, play: Callable[[AsyncIterator[Pcm]], Awaitable[None]],
                 parts: Callable[[str, str], AsyncIterator[Pcm]], prebuffer_s: float = PREBUFFER_S, *,
                 connected: Callable[[], bool] = lambda: True,
                 items: Callable[[Output], Sequence[SpeechItem]] | None = None,
                 speak_items: Callable[[Sequence[SpeechItem]], Awaitable[None]] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        """``connected()``: the conversation has a voice connection. ``items(output)`` gives the speech items
        of an output when the front end makes the speech, else no items; ``speak_items`` gives them to it."""
        self._play = play
        self._parts = parts
        self._prebuffer_s = prebuffer_s
        self._connected = connected
        self._items = items
        self._speak_items = speak_items
        self._clock = clock
        self._hold = False
        self._held: list[Output] = []
        self._skipped = 0                  # the held outputs that are not kept: only their number is spoken
        self._hold_ended = 0.0             # the time of the end of the last hold
        self._released: list[Output] = []  # the held outputs that are sent after a hold and did not end
        self._active: asyncio.Future[None] | None = None    # the playback of the output that plays now
        self._cut = False                  # a hold stopped the playback of the output that plays now

    # --- hold ---------------------------------------------------------------------------

    @property
    def held(self) -> bool:
        """A hold is active."""
        return self._hold

    def hold(self, active: bool) -> None:
        """Start or end a hold. The start cuts the output that plays: it is held from its start."""
        if active == self._hold:
            return
        self._hold = active
        if not active:
            self._hold_ended = self._clock()
        elif self._active is not None and not self._active.done():
            self._cut = True
            self._active.cancel()

    def take_held(self) -> HeldOutputs:
        """The held outputs, to speak them now. The channel keeps none of them.

        More than HOLD_SPOKEN_MAX held outputs give only the latest reply, and the number of the others. Held
        outputs whose hold ended more than HOLD_KEEP ago are dropped.
        """
        self._trim(limit=HOLD_SPOKEN_MAX)
        held, skipped = self._held, self._skipped
        self._held, self._skipped = [], 0
        if (held or skipped) and self._clock() - self._hold_ended > HOLD_KEEP_S:
            log.info("%d held outputs are too old: they are not spoken", len(held) + skipped)
            return HeldOutputs()
        return HeldOutputs(outputs=tuple(held), skipped=skipped)

    def released(self, outputs: Sequence[Output]) -> None:
        """These outputs are sent now, after a hold. The channel knows each one until its delivery ends."""
        self._released.extend(outputs)

    def connection_ended(self) -> None:
        """The voice connection ended: a hold ends. Each output that was sent after a hold and did not end is
        kept again, also the one that plays: the next connection speaks it from its start. The caller cancels
        the sends of these outputs."""
        self.hold(active=False)
        if self._released:
            self._held[:0] = self._released
            self._released = []
            self._hold_ended = self._clock()

    def _ended(self, output: Output) -> None:
        self._released = [other for other in self._released if other is not output]

    def _trim(self, limit: int) -> None:
        """With more than ``limit`` held outputs, or after an earlier trim, keep only the latest reply."""
        if not self._skipped and len(self._held) <= limit:
            return
        replies = [output for output in self._held if output.kind is OutputKind.REPLY][-1:]
        self._skipped += len(self._held) - len(replies)
        self._held = replies

    def _keeps(self, output: Output) -> bool:
        """True during a hold: the output is not delivered now. A status cue and a sound are dropped. Each
        other output is kept."""
        if not self._hold:
            return False
        if output.kind not in (OutputKind.CUE, OutputKind.SOUND):
            log.debug("Held (%s): %s", output.kind, output.text)
            self._ended(output)
            self._held.append(output)
            self._trim(limit=2 * HOLD_SPOKEN_MAX)      # a long hold keeps a small number of outputs
        return True

    async def _uncut(self, playback: Callable[[], Awaitable[None]]) -> bool:
        """Run the playback of one output. False: a hold cut it."""
        async def run() -> None:
            await playback()

        active = asyncio.ensure_future(run())
        self._active = active
        try:
            await active
        except asyncio.CancelledError:
            if not self._cut:
                raise
            return False
        finally:
            self._active = None
            self._cut = False
        return True

    async def _after_cut(self, output: Output) -> None:
        """A hold cut the output: it is held. After a hold that ended already, it is spoken again now."""
        if not self._keeps(output) and output.kind not in (OutputKind.CUE, OutputKind.SOUND):
            await self._again(output=output)

    # --- delivery -----------------------------------------------------------------------

    def accepts(self, output: Output) -> bool:
        if output.kind is OutputKind.INPUT:
            return False                         # the words of the user are not spoken back
        return output.pcm is not None if output.kind is OutputKind.SOUND else bool(output.text.strip())

    async def prepare(self, output: Output) -> Delivery:
        delivery = await self._prepare(output)

        async def deliver() -> None:
            try:
                await delivery()
            finally:
                self._ended(output)
        return deliver

    async def _prepare(self, output: Output) -> Delivery:
        if not self._connected():
            return _nothing
        if self._hold:
            async def after_hold() -> None:
                if not self._keeps(output):
                    await self._again(output=output)
            return after_hold
        if self._items is not None and self._speak_items is not None:
            items, speak_items = self._items(output), self._speak_items
            if items:
                async def give_items() -> None:
                    if self._keeps(output):
                        return
                    if not self._gives_items(output=output):
                        await self._again(output=output)
                    elif not await self._uncut(playback=lambda: speak_items(items)):
                        await self._after_cut(output=output)
                return give_items
        if output.pcm is not None:
            pcm = output.pcm

            async def play_sound() -> None:
                if self._keeps(output):
                    return
                if self._gives_items(output=output):
                    await self._again(output=output)
                else:
                    await self._uncut(playback=lambda: self._play(single(pcm)))
            return play_sound
        language = output.language
        texts = sentences(output.text) or [output.text]
        buffer: asyncio.Queue[Pcm | None] = asyncio.Queue()
        ready = asyncio.Event()

        async def produce() -> None:
            buffered = 0.0
            try:
                for text in texts:
                    async for pcm in self._parts(text, language):
                        buffer.put_nowait(pcm)
                        buffered += duration_s(pcm)
                        if buffered >= self._prebuffer_s:
                            ready.set()
            finally:
                buffer.put_nowait(None)          # the end of the stream
                ready.set()

        producer = asyncio.ensure_future(produce())
        producer.add_done_callback(lambda made: made.cancelled() or made.exception())   # of a dropped output
        try:
            await ready.wait()
        except BaseException:
            producer.cancel()
            raise

        async def stream() -> AsyncIterator[Pcm]:
            while (pcm := await buffer.get()) is not None:
                yield pcm

        async def deliver() -> None:
            if self._keeps(output):
                producer.cancel()
                return
            if self._gives_items(output=output):
                producer.cancel()
                await self._again(output=output)
                return
            log.debug("Spoken (%s, %s): %s", output.kind, language, output.text)
            try:
                if not await self._uncut(playback=lambda: self._play(stream())):
                    producer.cancel()            # the speech worker makes no more parts of a held output
                    await self._after_cut(output=output)
                    return
                await producer                   # an error of the speech
            finally:
                if not producer.done():
                    producer.cancel()
        return deliver

    def _gives_items(self, output: Output) -> bool:
        return self._items is not None and bool(self._items(output))

    async def _again(self, output: Output) -> None:
        """The speech side changed while the output waited for the channel: make it for the present one."""
        await (await self._prepare(output))()


class Feedback:
    """Give the outputs of the voice client to the output channels. Speak status cues while the agent works."""

    def __init__(self, outputs: Outputs, *, first_s: Callable[[], float], interval_s: Callable[[], float],
                 cooldown_s: Callable[[], float], clock: Callable[[], float] = time.monotonic):
        self.outputs = outputs
        self._first_s = first_s
        self._interval_s = interval_s
        self._cooldown_s = cooldown_s
        self._clock = clock
        self.latest_status: JsonObject | None = None
        self.language = "en"
        self._working = False
        self._timer: asyncio.Task[None] | None = None
        self._last_on_demand = -1e9
        self._cueing = False
        self._cues = 0                 # the number of drop_cues calls: a cue of an earlier number is not wanted
        self._has_status = asyncio.Event()

    @property
    def busy(self) -> bool:
        return self.outputs.busy

    async def say(self, text: str, language: str | None = None, *, kind: OutputKind = OutputKind.MESSAGE) -> None:
        """Give a text to each channel that accepts its kind. Return when each channel delivered it."""
        await self.outputs.send(Output(kind, text, language or self.language))

    async def send(self, output: Output) -> None:
        """Give an output to each channel that accepts it. Return when each channel delivered it."""
        await self.outputs.send(output)

    async def sound(self, pcm: Pcm, number: int = 0) -> None:
        """Play a sound. ``number``: 1, 2 or 3 for a sound of the voice client."""
        await self.outputs.send(Output(OutputKind.SOUND, pcm=pcm, sound=number))

    async def say_key(self, key: str) -> None:
        await self.say(message(key, self.language))

    # --- status cues ------------------------------------------------------------------

    def on_status(self, body: JsonObject) -> None:
        """Keep only the latest status. Older statuses are not spoken."""
        self.latest_status = body
        self._has_status.set()

    def working(self, value: bool) -> None:
        """The server state changes to working, or from working."""
        if value == self._working:
            return
        self._working = value
        if value:
            self.latest_status = None
            self._has_status.clear()
            self._restart_timer(first=True)
        elif self._timer is not None and not self._cueing:
            # A cue that plays now ends normally; the reply waits for it.
            self._timer.cancel()
            self._timer = None

    def drop_cues(self) -> None:
        """The reply came, or the notice that ends the work: each cue that did not start to play is dropped, and
        the status of the ended work is not spoken any more. A cue that plays ends normally."""
        self._cues += 1
        self.latest_status = None
        self._has_status.clear()

    def _restart_timer(self, first: bool = False) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().create_task(self._narrate(first))

    async def _narrate(self, first: bool) -> None:
        """Speak the latest status after the first delay of a command, then after each interval.

        A first status that comes later than the first delay is spoken when it comes.
        """
        delay = self._first_s() if first else self._interval_s()
        try:
            while self._working:
                await asyncio.sleep(delay)
                if self._working and self.latest_status is None:
                    await self._has_status.wait()
                if not self._working:
                    return
                await self._cue("automatic")
                delay = self._interval_s()
        except asyncio.CancelledError:
            pass

    async def _cue(self, why: str) -> None:
        status = self.latest_status
        if status is None:
            return
        cue = status["text"]
        if not isinstance(cue, str):
            return
        language = status.get("language")
        log.debug("Status cue (%s): %s", why, cue)
        self._cueing = True
        number = self._cues
        try:
            output = Output(OutputKind.CUE, cue, language if isinstance(language, str) else self.language)
            await self.outputs.send(output, wanted=lambda: number == self._cues)
        finally:
            self._cueing = False

    async def on_demand(self) -> bool:
        """You spoke while the agent works: speak the latest status at once, with a cooldown.

        The cue resets the automatic timer. Return True if a cue played.
        """
        if not self._working or self.latest_status is None or self._cueing:
            return False
        now = self._clock()
        if now - self._last_on_demand < self._cooldown_s():
            return False
        self._last_on_demand = now
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        await self._cue("on demand")
        if self._working:
            self._restart_timer()
        return True
