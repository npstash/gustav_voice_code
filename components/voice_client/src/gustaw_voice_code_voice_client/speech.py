"""The speech interfaces of the voice client. This module loads no audio library and no model.

``VoiceSynthesizer`` makes speech; ``VoiceActivity`` finds speech in audio. ``Engines`` holds the engines and
the sounds of a process: the service gives Piper and Silero, a test gives fakes.
``sentence_parts`` gives the parts of the speech of one sentence. ``speech_item`` gives the same sentence as
text parts for a front end that makes the speech itself.
"""
from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from gustaw_voice_code_voice_client import logs

from .multilingual import Span, WordFrequency, spans
from .pcm import Pcm

feedback_log = logs.get("feedback")

LISTEN_SOUND, WORK_SOUND, SENT_SOUND = 1, 2, 3     # the numbers of sounds 1, 2 and 3


class VoiceSynthesizer(Protocol):
    """Text to speech. Each sentence language has one voice for each part language.

    PiperVoices implements it; tests give a fake.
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

    def speak(self, text: str, language: str) -> Pcm:
        """The speech of one sentence with the voice of the language."""
        ...

    def speak_phonemes(self, spans: Sequence[Span], language: str) -> Pcm:
        """The method phonemes (REQ-154): the voice of ``language`` speaks the sentence, each span of another
        language with the pronunciation rules of the voice that the sentence language has for that language."""
        ...

    def speak_span(self, span: Span, language: str) -> Pcm:
        """The method split (REQ-154): one span with the voice that the sentence language ``language`` has for
        the language of the span, at the sample rate of the voice of ``language``, without long silence at
        its ends."""
        ...


Part = Callable[[], Pcm]          # makes the speech of one part


def sentence_parts(voices: VoiceSynthesizer, words: WordFrequency, text: str, language: str,
                   method: str) -> list[Part]:
    """The parts of the speech of one sentence, in order (REQ-034, REQ-154).

    A sentence without a span in another language, and the methods phonemes and none, give one part.
    The method split gives one part for each span with a word.
    """
    if method != "none":
        found = spans(text, language, voices.part_languages(language), words)
        if any(span.language != language for span in found):
            feedback_log.debug("Mixed languages (%s, %s): %s", language, method,
                               " | ".join(f"{s.language}:{s.text.strip()}" for s in found if s.text.strip()))
            if method == "phonemes":
                return [functools.partial(voices.speak_phonemes, found, language)]
            if method == "split":
                return [functools.partial(voices.speak_span, span, language)
                        for span in found if _WORD_CHAR.search(span.text)]
    return [functools.partial(voices.speak, text, language)]


_WORD_CHAR = re.compile(r"\w")


class SpeechDetector(Protocol):
    """The voice activity detection of one speaker, with its own state."""

    def is_speech(self, frame_pcm16: bytes) -> bool:
        """True if a frame of VAD_FRAME of 16 kHz mono PCM holds speech."""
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
    """The engines and the sounds of a process. ``sounds``: the PCM of sounds 1, 2 and 3 by their numbers."""
    voices: VoiceSynthesizer
    words: WordFrequency
    vad: VoiceActivity
    sounds: Mapping[int, Pcm]


@dataclass(frozen=True)
class SpeechPart:
    """A part of a sentence and its language."""
    text: str
    language: str


@dataclass(frozen=True)
class SpeechItem:
    """One sentence, or one sound, of a spoken output for a front end that makes the speech itself.

    ``output`` is the ID of the output. ``index`` counts the items of the output from 0. ``kind`` is the kind
    of the output. ``sound`` is the number of the sound of an item with the kind sound, else None.
    ``replay`` is the ID of the history entry that the output speaks again, else None.
    """
    output: str
    index: int
    last: bool
    kind: str
    text: str
    language: str
    parts: tuple[SpeechPart, ...]
    sound: int | None = None
    replay: int | None = None


def speech_parts(voices: VoiceSynthesizer, words: WordFrequency, text: str, language: str,
                 method: str) -> tuple[SpeechPart, ...]:
    """The parts of one sentence with their languages. A sentence in one language gives one part."""
    if method != "none":
        found = spans(text, language, voices.part_languages(language), words)
        if any(span.language != language for span in found):
            return tuple(SpeechPart(text=span.text, language=span.language) for span in found)
    return (SpeechPart(text=text, language=language),)


__all__ = ["Engines", "LISTEN_SOUND", "Part", "SENT_SOUND", "SpeechDetector", "SpeechItem", "SpeechPart",
           "VoiceActivity", "VoiceSynthesizer", "WORK_SOUND", "sentence_parts", "speech_parts"]
