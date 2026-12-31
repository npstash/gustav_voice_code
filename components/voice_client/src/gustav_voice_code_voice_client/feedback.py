"""Spoken output and status cues.

``play(stream)`` plays a stream of mono PCM parts (``Pcm``) without pauses and returns when it ends.
``parts(sentence, language)`` makes the parts of one sentence, each with the times of its words.
The output channel ``voice`` makes the parts of a text in order and starts the playback after PREBUFFER
of speech: the next parts are made while the stream plays. It tells the times of the words of each sentence
when the sentence is made, and the times of all spoken words when the speech ends.
Without a voice connection, the channel delivers nothing.
During a hold, the channel plays nothing: it drops each output.
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.outputs import Delivery, Output, OutputKind, Outputs
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.speech import Speech
from gustav_voice_code_voice_client.timing import SpokenWord, WordTime

log = logs.get("feedback")

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")


@dataclass(frozen=True)
class Sentence:
    """One sentence of a text and the position of its first character in the text."""
    start: int
    text: str


def sentence_positions(text: str) -> list[Sentence]:
    """Cut a text into sentences: after . ! ? or … and a space, and at each line break."""
    found: list[Sentence] = []
    position = 0
    for part in _SENTENCE_END.split(text):
        if part and part.strip():
            lead = len(part) - len(part.lstrip())
            found.append(Sentence(start=position + lead, text=part.strip()))
        position += len(part)
        match = _SENTENCE_END.match(text, position)
        if match is not None:
            position = match.end()
    return found


def sentences(text: str) -> list[str]:
    """The texts of the sentences of a text."""
    return [sentence.text for sentence in sentence_positions(text)]


# The words of one sentence of an output, when the sentence is made.
SentenceListener = Callable[[Output, Sequence[SpokenWord]], None]
# The words of an output when its speech ends. False: a hold or a stop cut the speech, or it failed.
SpokenListener = Callable[[Output, Sequence[SpokenWord], bool], None]


def _spoken_word(output: Output, word: WordTime) -> SpokenWord:
    """A word of the speech of an output, with the range of the text of the output that it comes from."""
    text_start, text_end = output.text_source(start=word.start, end=word.end)
    return SpokenWord(start=word.start, end=word.end, text_start=text_start, text_end=text_end,
                      start_ms=word.start_ms, end_ms=word.end_ms)


def _no_sentence(output: Output, words: Sequence[SpokenWord]) -> None:
    pass


def _no_spoken(output: Output, words: Sequence[SpokenWord], complete: bool) -> None:
    pass


PREBUFFER_S = 1.0       # PREBUFFER: the speech that is made before the playback starts


def duration_s(pcm: Pcm) -> float:
    return len(pcm.data) / 2 / pcm.rate if pcm.rate else 0.0


async def single(pcm: Pcm) -> AsyncIterator[Pcm]:
    """A stream of one part, e.g. a sound."""
    yield pcm


async def _nothing() -> None:
    """The delivery of an output that the channel does not deliver."""


class SpeechChannel:
    """The output channel ``voice``: each output is played as one stream of parts.

    ``parts(sentence, language)`` makes the parts of one sentence, in order. A part enters the buffer only
    when it is complete. The playback starts when the buffer holds at least PREBUFFER of speech, or when all
    parts are made. The next parts are made while the stream plays. ``play(stream)`` plays the parts of one
    output without pauses between them and returns when the playback ends.

    ``hold(active=True)`` starts a hold: the channel cuts the output that plays, and drops each output that comes
    before the end of the hold or waits at its start. A dropped output is not spoken later.
    """

    id = "voice"
    default_gap_s = 0.0

    def __init__(self, play: Callable[[AsyncIterator[Pcm]], Awaitable[None]],
                 parts: Callable[[str, str], AsyncIterator[Speech]], prebuffer_s: float = PREBUFFER_S, *,
                 connected: Callable[[], bool] = lambda: True, on_sentence: SentenceListener = _no_sentence,
                 on_spoken: SpokenListener = _no_spoken):
        """``connected()``: the conversation has a voice connection. ``on_sentence`` gets the words of each
        sentence when it is made, before it plays. ``on_spoken`` gets the words of all parts that were made when
        the speech of an output ends."""
        self._play = play
        self._parts = parts
        self._prebuffer_s = prebuffer_s
        self._connected = connected
        self._on_sentence = on_sentence
        self._on_spoken = on_spoken
        self._hold = False
        self._holds = 0                    # the number of the holds: an output from before a hold is dropped
        self._active: asyncio.Future[None] | None = None    # the playback of the output that plays now
        self._cut = False                  # a hold stopped the playback of the output that plays now
        self._producers: dict[asyncio.Future[None], Output] = {}    # they make the speech of the outputs

    # --- hold ---------------------------------------------------------------------------

    @property
    def held(self) -> bool:
        """A hold is active."""
        return self._hold

    def hold(self, active: bool) -> None:
        """Start or end a hold. The start cuts the output that plays, and drops each output that waits."""
        if active == self._hold:
            return
        self._hold = active
        if not active:
            return
        self._holds += 1
        for producer in tuple(self._producers):
            producer.cancel()                  # the speech worker makes no more parts of a dropped output
        if self._active is not None and not self._active.done():
            self._cut = True
            self._active.cancel()

    def drop(self, output: Output) -> None:
        """The caller cancelled the send of this output: make no more speech for it."""
        for producer, of in tuple(self._producers.items()):
            if of is output:
                producer.cancel()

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

    # --- delivery -----------------------------------------------------------------------

    def accepts(self, output: Output) -> bool:
        if output.kind in (OutputKind.INPUT, OutputKind.KIT_REPLY):
            # The words of the user are not spoken back. The reply to the kit command is text only.
            return False
        return output.pcm is not None if output.kind is OutputKind.SOUND else bool(output.speech_text.strip())

    async def prepare(self, output: Output) -> Delivery:
        if not self._connected() or self._hold:
            return _nothing
        holds = self._holds
        delivery, producer = await self._prepare(output)

        async def deliver() -> None:
            try:
                if holds != self._holds:
                    log.debug("Dropped by a hold (%s): %s", output.kind, output.text)
                else:
                    await delivery()
            finally:
                if producer is not None:
                    producer.cancel()
        return deliver

    async def _prepare(self, output: Output) -> tuple[Delivery, asyncio.Future[None] | None]:
        """The delivery of an output, and the producer of its speech."""
        if output.pcm is not None:
            pcm = output.pcm

            async def play_sound() -> None:
                await self._uncut(playback=lambda: self._play(single(pcm)))
            return play_sound, None
        language = output.language
        spoken_text = output.speech_text
        texts = sentence_positions(spoken_text) or [Sentence(start=0, text=spoken_text)]
        buffer: asyncio.Queue[Pcm | None] = asyncio.Queue()
        ready = asyncio.Event()
        words: list[SpokenWord] = []             # the words of the parts that are made, in order

        async def produce() -> None:
            buffered = 0.0
            elapsed_ms = 0

            def queue(pcm: Pcm) -> None:
                nonlocal buffered
                buffer.put_nowait(pcm)
                buffered += duration_s(pcm)
                if buffered >= self._prebuffer_s:
                    ready.set()

            try:
                for sentence in texts:
                    made: list[SpokenWord] = []
                    held: Pcm | None = None      # the last part of a sentence enters the buffer after its words
                    async for speech in self._parts(sentence.text, language):
                        if held is not None:
                            queue(held)
                        made.extend(_spoken_word(output=output, word=word.shifted(characters=sentence.start,
                                                                                  ms=elapsed_ms))
                                    for word in speech.words)
                        elapsed_ms += round(duration_s(speech.pcm) * 1000)
                        held = speech.pcm
                    words.extend(made)
                    self._on_sentence(output, tuple(made))
                    if held is not None:
                        queue(held)
            finally:
                buffer.put_nowait(None)          # the end of the stream
                ready.set()

        producer = asyncio.ensure_future(produce())
        self._producers[producer] = output

        def made(done: asyncio.Future[None]) -> None:
            self._producers.pop(done, None)
            ready.set()                          # also for a producer that a hold cancelled before its first step
            if not done.cancelled():
                done.exception()                 # of a dropped output: nobody else reads it

        producer.add_done_callback(made)
        try:
            await ready.wait()
        except BaseException:
            producer.cancel()
            raise

        async def stream() -> AsyncIterator[Pcm]:
            while (pcm := await buffer.get()) is not None:
                yield pcm

        async def speak() -> None:
            log.debug("Spoken (%s, %s): %s", output.kind, language, spoken_text)
            complete = False
            try:
                if await self._uncut(playback=lambda: self._play(stream())):
                    await producer               # an error of the speech
                    complete = True
            finally:
                self._on_spoken(output, tuple(words), complete)
        return speak, producer


class Feedback:
    """Give the outputs of the voice client to the output channels. Speak status cues while the agent works."""

    def __init__(self, outputs: Outputs, *, first_s: Callable[[], float], interval_s: Callable[[], float],
                 cooldown_s: Callable[[], float], language: Callable[[], str] = lambda: "en",
                 clock: Callable[[], float] = time.monotonic):
        self.outputs = outputs
        self._language = language          # the current language of the conversation
        self._first_s = first_s
        self._interval_s = interval_s
        self._cooldown_s = cooldown_s
        self._clock = clock
        self.latest_status: JsonObject | None = None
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
        await self.outputs.send(Output(kind, text, language or self._language()))

    async def send(self, output: Output) -> None:
        """Give an output to each channel that accepts it. Return when each channel delivered it."""
        await self.outputs.send(output)

    async def sound(self, pcm: Pcm) -> None:
        """Play a sound."""
        await self.outputs.send(Output(kind=OutputKind.SOUND, pcm=pcm))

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
            output = Output(OutputKind.CUE, cue, language if isinstance(language, str) else self._language())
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
