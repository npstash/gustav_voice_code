"""Find the start and the end of an utterance.

An utterance starts at the first speech frame, with PRE_SPEECH_AUDIO before it.
It ends at the first of: no speech for ``silence_timeout_ms`` (time without audio
packets counts as time without speech), or a length of ``max_utterance_ms``. The
audio is cut ``post_speech_ms`` after the last speech. An utterance with less than
``min_utterance_ms`` of speech is noise. Each end resets the segmenter.

Input: 16 kHz mono 16-bit PCM. ``is_speech(frame)`` is the voice activity detection
of the speaker (Silero, frames of FRAME_MS). ``score()`` gives the speech probability of the last
frame; the utterance gets the mean of its speech frames.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from gustav_voice_code_voice_client import logs

log = logs.get("segmenter")
RATE = 16000
FRAME_MS = 32
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
PRE_SPEECH_MS = 300


@dataclass
class Utterance:
    audio: bytes
    speech_ms: int
    reason: str          # pause or max
    speech_score: float = 1.0   # the mean speech probability of the speech frames


class Segmenter:
    def __init__(self, is_speech: Callable[[bytes], bool], *, silence_timeout_ms: int, post_speech_ms: int,
                 min_utterance_ms: int, max_utterance_ms: int, name: str = "",
                 reset_vad: Callable[[], None] | None = None,
                 on_noise: Callable[[Utterance], None] | None = None,
                 score: Callable[[], float] | None = None):
        self.is_speech = is_speech
        self.score = score
        self.reset_vad = reset_vad
        self.on_noise = on_noise          # gets each utterance that is dropped as noise
        self.silence_timeout_ms = silence_timeout_ms
        self.post_speech_bytes = RATE * post_speech_ms // 1000 * 2
        self.min_utterance_ms = min_utterance_ms
        self.max_utterance_ms = max_utterance_ms
        self.name = name
        self.reset()

    def reset(self) -> None:
        self._pending = b""
        self._pre_roll: deque[bytes] = deque(maxlen=-(-PRE_SPEECH_MS // FRAME_MS))
        self._audio = bytearray()
        self._speech_end = 0              # bytes of audio up to the end of the last speech frame
        self._speech_ms = 0
        self._score_sum = 0.0
        self._started_at: float | None = None
        self._last_speech_at: float | None = None
        if self.reset_vad is not None:
            self.reset_vad()

    @property
    def active(self) -> bool:
        """True from the first speech frame to the end of the utterance."""
        return self._started_at is not None

    def feed(self, pcm: bytes, now: float) -> Utterance | None:
        """Add audio that came at the time ``now`` (seconds). Return an utterance that ended, or None."""
        self._pending += pcm
        while len(self._pending) >= FRAME_BYTES:
            frame = self._pending[:FRAME_BYTES]
            self._pending = self._pending[FRAME_BYTES:]
            ended = self._frame(frame, now)
            if ended is not None:
                return ended
        return None

    def _frame(self, frame: bytes, now: float) -> Utterance | None:
        speech = self.is_speech(frame)
        if not self.active:
            if not speech:
                self._pre_roll.append(frame)
                return None
            self._started_at = now
            for old in self._pre_roll:
                self._audio += old
            self._pre_roll.clear()
            log.debug("Start of utterance %s", self.name)
        self._audio += frame
        if speech:
            self._speech_ms += FRAME_MS
            self._score_sum += self.score() if self.score is not None else 1.0
            self._speech_end = len(self._audio)
            self._last_speech_at = now
        return self.check(now)

    def check(self, now: float) -> Utterance | None:
        """Call this often. End the utterance after the silence time or at the maximum length."""
        started, last = self._started_at, self._last_speech_at
        if started is None or last is None:
            return None
        if (now - last) * 1000 >= self.silence_timeout_ms:
            return self._end("pause")
        if (now - started) * 1000 >= self.max_utterance_ms:
            return self._end("max")
        return None

    def _end(self, reason: str) -> Utterance | None:
        audio = bytes(self._audio[: self._speech_end + self.post_speech_bytes])
        speech_ms = self._speech_ms
        frames = speech_ms // FRAME_MS
        speech_score = self._score_sum / frames if frames else 0.0
        self.reset()
        if speech_ms < self.min_utterance_ms:
            log.debug("Noise discarded %s: %d ms of speech (%s)", self.name, speech_ms, reason)
            if self.on_noise is not None:
                self.on_noise(Utterance(audio=audio, speech_ms=speech_ms, reason=reason, speech_score=speech_score))
            return None
        log.debug("End of utterance %s: %d ms of speech, score %.2f (%s)", self.name, speech_ms, speech_score, reason)
        return Utterance(audio=audio, speech_ms=speech_ms, reason=reason, speech_score=speech_score)
