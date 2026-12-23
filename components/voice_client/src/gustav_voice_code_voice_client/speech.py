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
    """Text to speech. Each sentence language has one voice for each part language.

    PiperVoices implements it; tests give a fake. Each speech has the times of its words (REQ-198): measured
    when the voice gives them, else estimated.
    """

    def load(self, models: Mapping[str, Path], roles: Mapping[str, Mapping[str, str]]) -> None:
        """Load the voices. ``models``: the file of each voice name. ``roles``: for each sentence language,
        the voice name of each part language."""
        ...

    def languages(self) -> set[str]:
        """The sentence languages."""
        ...

    def part_languages(self, language: str) -> set[str]:
        """The part languages that a sentence of ``language`` has a voice for, with ``language`` itself."""
        ...

    def speak(self, text: str, language: str) -> Speech:
        """The speech of one sentence with the voice of the language."""
        ...

    def speak_phonemes(self, spans: Sequence[Span], language: str) -> Speech:
        """The method phonemes (REQ-154): the voice of ``language`` speaks the sentence, each span of another
        language with the pronunciation rules of the voice that the sentence language has for that language.
        The word positions are in the text of the spans together."""
        ...

    def speak_span(self, span: Span, language: str) -> Speech:
        """The method split (REQ-154): one span with the voice that the sentence language ``language`` has for
        the language of the span, at the sample rate of the voice of ``language``, without long silence at
        its ends. The word positions are in the text of the span."""
        ...


Part = Callable[[], Speech]          # makes the speech of one part


def _span_part(voices: VoiceSynthesizer, span: Span, language: str, offset: int) -> Speech:
    """The speech of one span, with its word positions in the sentence."""
    return voices.speak_span(span, language).shifted(characters=offset, ms=0)


def sentence_parts(voices: VoiceSynthesizer, words: WordFrequency, text: str, language: str,
                   method: str, rules: SplitRules) -> list[Part]:
    """The parts of the speech of one sentence, in order (REQ-034, REQ-154).

    A sentence without a span in another language, and the methods phonemes and none, give one part.
    The method split gives one part for each span with a word. The word positions of each part are in ``text``.
    """
    if method != "none":
        found = spans(text=text, language=language, languages=voices.part_languages(language), words=words,
                      rules=rules)
        if any(span.language != language for span in found):
            feedback_log.debug("Mixed languages (%s, %s): %s", language, method,
                               " | ".join(f"{s.language}:{s.text.strip()}" for s in found if s.text.strip()))
            if method == "phonemes":
                return [functools.partial(voices.speak_phonemes, found, language)]
            if method == "split":
                parts: list[Part] = []
                offset = 0
                for span in found:
                    if _WORD_CHAR.search(span.text):
                        parts.append(functools.partial(_span_part, voices, span, language, offset))
                    offset += len(span.text)
                return parts
    return [functools.partial(voices.speak, text, language)]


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
