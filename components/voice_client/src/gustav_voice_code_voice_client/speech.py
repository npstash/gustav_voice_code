"""The speech interfaces of the voice client. This module loads no audio library and no model.

``VoiceSynthesizer`` makes speech; ``VoiceActivity`` finds speech in audio. ``Engines`` holds the engines and
the sounds of a process: the service gives Piper and Silero, a test gives fakes.
``sentence_parts`` gives the parts of the speech of one sentence. Each part is a ``Speech``: the audio and the
times of its words.
"""
from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from gustav_voice_code_voice_client import logs

from .languages import VoicePair
from .multilingual import Span, SplitRules, WordFrequency, spans
from .pcm import Pcm
from .timing import SpokenWord

feedback_log = logs.get("feedback")

LISTEN_SOUND, WORK_SOUND = 1, 2     # the numbers of sounds 1 and 2


@dataclass(frozen=True)
class Speech:
    """The speech of one text: its audio and its words. The positions of the words are in that text; the times
    are from the start of ``pcm``."""
    pcm: Pcm
    words: tuple[SpokenWord, ...] = ()

    def shifted(self, *, characters: int, ms: int) -> Speech:
        """The same speech as a part of a longer text and of a longer speech."""
        return Speech(pcm=self.pcm, words=tuple(word.shifted(characters=characters, ms=ms) for word in self.words))


class VoiceSynthesizer(Protocol):
    """Text to speech with the voices of a voice pair.

    PiperVoices implements it; tests give a fake. Each speech has the times of its words: measured
    when the voice gives them, else estimated.
    """

    def load(self, models: Mapping[str, Path]) -> None:
        """Load the voices. ``models``: the file of each voice name."""
        ...

    def speak(self, text: str, pair: VoicePair) -> Speech:
        """The speech of one sentence with the voice of the sentence."""
        ...

    def speak_phonemes(self, spans: Sequence[Span], pair: VoicePair) -> Speech:
        """The method phonemes: the voice of the sentence speaks all, each span of another language with the
        pronunciation rules of the voice that the pair has for that language. The word positions are in the text
        of the spans together."""
        ...

    def speak_span(self, span: Span, pair: VoicePair) -> Speech:
        """The method split: one span with the voice that the pair has for the language of the span, at the sample
        rate of the voice of the sentence, without long silence at its ends. The word positions are in the text of
        the span."""
        ...


Part = Callable[[], Speech]          # makes the speech of one part


def _span_part(voices: VoiceSynthesizer, span: Span, pair: VoicePair, offset: int) -> Speech:
    """The speech of one span, with its word positions in the sentence."""
    return voices.speak_span(span, pair).shifted(characters=offset, ms=0)


def sentence_parts(voices: VoiceSynthesizer, words: WordFrequency, text: str, pair: VoicePair,
                   rules: SplitRules) -> list[Part]:
    """The parts of the speech of one sentence, in order.

    A sentence without a span in another language, and the methods phonemes and none, give one part.
    The method split gives one part for each span with a word. The word positions of each part are in ``text``.
    """
    language, method = pair.language, pair.method
    if method != "none":
        found = spans(text=text, language=language, languages=set(pair.voices), words=words, rules=rules)
        if any(span.language != language for span in found):
            feedback_log.debug("Mixed languages (%s, %s): %s", language, method,
                               " | ".join(f"{s.language}:{s.text.strip()}" for s in found if s.text.strip()))
            if method == "phonemes":
                return [functools.partial(voices.speak_phonemes, found, pair)]
            if method == "split":
                parts: list[Part] = []
                offset = 0
                for span in found:
                    if _WORD_CHAR.search(span.text):
                        parts.append(functools.partial(_span_part, voices, span, pair, offset))
                    offset += len(span.text)
                return parts
    return [functools.partial(voices.speak, text, pair)]


_WORD_CHAR = re.compile(r"\w")


class SpeechDetector(Protocol):
    """The voice activity detection of one speaker, with its own state."""

    def is_speech(self, frame_pcm16: bytes) -> bool:
        """True if a frame of VAD_FRAME of 16 kHz mono PCM holds speech."""
        ...

    @property
    def last_probability(self) -> float:
        """The speech probability of the last frame, from 0 to 1."""
        ...

    def reset(self) -> None:
        """Forget the audio before."""
        ...


class VoiceActivity(Protocol):
    """Voice activity detection. SileroVad implements it; tests give a fake."""

    def load(self) -> None:
        """Load the model."""
        ...

    def stream(self) -> SpeechDetector:
        """A new detector for one speaker."""
        ...


@dataclass
class Engines:
    """The engines and the sounds of a process. ``sounds``: the PCM of sounds 1 and 2 by their numbers."""
    voices: VoiceSynthesizer
    words: WordFrequency
    vad: VoiceActivity
    sounds: Mapping[int, Pcm]


__all__ = ["Engines", "LISTEN_SOUND", "Part", "Speech", "SpeechDetector", "VoiceActivity", "VoiceSynthesizer",
           "WORK_SOUND", "sentence_parts"]
