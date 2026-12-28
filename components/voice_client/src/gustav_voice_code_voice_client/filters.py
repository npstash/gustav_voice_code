"""The filters of a transcript: they find texts that the models made up, e.g. "Thank you." from noise.

``reject_reason()`` gives the reason to drop an utterance, or None. The voice client drops such an
utterance with no message and no conversation entry. Letter case and punctuation do not count.
"""
from __future__ import annotations

import difflib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from gustav_voice_code_voice_client.transcriber import Transcript

_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class FilterValues:
    """The values of the filters, from the configuration."""

    agree_below_ms: int                     # AGREE_BELOW
    agree_min_ratio: float                  # AGREE_MIN_RATIO
    short_speech_min: float                 # SHORT_SPEECH_MIN
    repeat_max: int                         # REPEAT_MAX
    repeat_group_max: int                   # REPEAT_GROUP_MAX
    prompt_echo_terms: int                  # PROMPT_ECHO_TERMS
    hallucinations: Mapping[str, Sequence[str]]     # HALLUCINATION_PHRASES of each language
    fillers: Mapping[str, Sequence[str]]            # FILLER_WORDS of each language
    numbers: Mapping[str, Sequence[str]]            # NUMBER_WORDS of each language
    languages: Sequence[str]                        # SUPPORTED_LANGUAGES
    prompt_terms: Sequence[str]                     # the terms of the prompt: VOCABULARY_PROMPT, then the context terms
    fallback_language: str                          # the language of the lists when the transcript has none


def words(text: str) -> list[str]:
    """The words of a text in lowercase, without punctuation."""
    return _WORD.findall(text.lower())


def _compared(text: str, ignored: frozenset[str]) -> list[str]:
    return [word for word in words(text=text) if word not in ignored and not word.isdigit()]


def word_ratio(first: str, second: str, ignored: frozenset[str]) -> float:
    """The share of the words that two texts have in common, from 0 to 1. Digits and ``ignored`` do not count."""
    a, b = _compared(text=first, ignored=ignored), _compared(text=second, ignored=ignored)
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(isjunk=None, a=a, b=b, autojunk=False).ratio()


def repeated(text: str, count: int, group_max: int) -> bool:
    """True if a group of up to ``group_max`` words comes ``count`` times in a row."""
    found = words(text=text)
    for size in range(1, group_max + 1):
        for start in range(len(found) - size * count + 1):
            group = found[start:start + size]
            if all(found[start + size * n:start + size * (n + 1)] == group for n in range(1, count)):
                return True
    return False


def prompt_echo(text: str, terms: Sequence[str], terms_min: int) -> bool:
    """True if the text holds ``terms_min`` of the prompt terms in a row, in their order."""
    term_words = [words(text=term) for term in terms]
    term_words = [term for term in term_words if term]
    found = words(text=text)
    for start in range(len(term_words) - terms_min + 1):
        run = [word for term in term_words[start:start + terms_min] for word in term]
        if any(found[i:i + len(run)] == run for i in range(len(found) - len(run) + 1)):
            return True
    return False


def reject_reason(transcript: Transcript, speech_ms: int, speech_score: float, values: FilterValues) -> str | None:
    """The reason to drop the utterance, or None if it goes on to the agent.

    ``speech_score`` is the mean speech probability of the speech frames of the utterance.
    """
    if not words(text=transcript.text):
        return "no text"
    if speech_ms < values.agree_below_ms and speech_score < values.short_speech_min:
        return f"{speech_ms} ms of speech with the speech score {speech_score:.2f}"
    texts = [item.text for item in transcript.models]
    if len(texts) > 1 and any(not words(text=text) for text in texts):
        return "a model gives no text"
    if transcript.language is not None and transcript.language not in values.languages:
        return f"the language {transcript.language} is not supported"
    if repeated(text=transcript.text, count=values.repeat_max, group_max=values.repeat_group_max):
        return "repeated words"
    if len(texts) < 2:
        return None
    # Only one model gets the prompt: an echo shows as a difference of the models.
    if not transcript.models_agree() and prompt_echo(text=transcript.text, terms=values.prompt_terms,
                                                     terms_min=values.prompt_echo_terms):
        return "terms of the vocabulary prompt"
    if speech_ms < values.agree_below_ms and not transcript.models_agree():
        return f"{speech_ms} ms of speech and the models do not agree"
    # The lists of the language that the audio service detected apply to the text of each model.
    language = values.fallback_language
    if transcript.language is not None and transcript.language in values.languages:
        language = transcript.language
    if not transcript.models_agree():
        phrases = {tuple(words(text=phrase)) for phrase in values.hallucinations[language]}
        if any(tuple(words(text=text)) in phrases for text in texts):
            return "a known made-up phrase and the models do not agree"
    ignored = frozenset(word.lower() for word in [*values.fillers[language], *values.numbers[language]])
    ratio = min(word_ratio(first=texts[0], second=other, ignored=ignored) for other in texts[1:])
    if ratio < values.agree_min_ratio:
        return f"the models agree in {ratio:.2f} of the words"
    return None
