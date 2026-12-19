"""The filters of a transcript: they find texts that the models made up, e.g. "Thank you." from noise.

``reject_reason()`` gives the reason to drop an utterance, or None. The voice client drops such an
utterance with no message and no conversation entry. Letter case and punctuation do not count.
"""
from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from gustav_voice_code_voice_client.transcriber import Transcript

REPEAT_MAX = 4          # REPEAT_MAX: a word group that comes this many times in a row is made up
REPEAT_GROUP_MAX = 4    # the longest word group that the repetition check looks for
PROMPT_ECHO_TERMS = 3   # PROMPT_ECHO_TERMS: this many terms of VOCABULARY_PROMPT in a row are made up

_WORD = re.compile(r"\w+")
# Words that one model writes and the other does not: they do not count in the comparison.
_FILLERS = frozenset({"uh", "um", "mm", "hmm", "eh", "ah"})
# Numbers: one model writes digits, the other words. They do not count in the comparison.
_NUMBER_WORDS = frozenset({
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
    "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand",
    "jeden", "jedna", "jedno", "dwa", "dwie", "trzy", "cztery", "pięć", "sześć", "siedem", "osiem", "dziewięć",
    "dziesięć", "jedenaście", "dwanaście", "trzynaście", "czternaście", "piętnaście", "szesnaście",
    "siedemnaście", "osiemnaście", "dziewiętnaście", "dwadzieścia", "trzydzieści", "czterdzieści",
    "pięćdziesiąt", "sto", "tysiąc",
})


@dataclass(frozen=True)
class FilterValues:
    """The values of the filters, from the configuration."""

    agree_below_ms: int                     # AGREE_BELOW
    agree_min_ratio: float                  # AGREE_MIN_RATIO
    hallucinations: Sequence[str]           # HALLUCINATION_PHRASES
    languages: Sequence[str]                # SUPPORTED_LANGUAGES
    vocabulary_prompt: str                  # VOCABULARY_PROMPT


def words(text: str) -> list[str]:
    """The words of a text in lowercase, without punctuation."""
    return _WORD.findall(text.lower())


def _compared(text: str) -> list[str]:
    return [word for word in words(text=text) if word not in _FILLERS and word not in _NUMBER_WORDS
            and not word.isdigit()]


def word_ratio(first: str, second: str) -> float:
    """The share of the words that two texts have in common, from 0 to 1. Fillers and numbers do not count."""
    a, b = _compared(text=first), _compared(text=second)
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(isjunk=None, a=a, b=b, autojunk=False).ratio()


def repeated(text: str) -> bool:
    """True if a group of up to REPEAT_GROUP_MAX words comes REPEAT_MAX times in a row."""
    found = words(text=text)
    for size in range(1, REPEAT_GROUP_MAX + 1):
        for start in range(len(found) - size * REPEAT_MAX + 1):
            group = found[start:start + size]
            if all(found[start + size * n:start + size * (n + 1)] == group for n in range(1, REPEAT_MAX)):
                return True
    return False


def prompt_echo(text: str, prompt: str) -> bool:
    """True if the text holds PROMPT_ECHO_TERMS terms of the prompt in a row, in the order of the prompt."""
    terms = [words(text=term) for term in prompt.split(",")]
    terms = [term for term in terms if term]
    found = words(text=text)
    for start in range(len(terms) - PROMPT_ECHO_TERMS + 1):
        run = [word for term in terms[start:start + PROMPT_ECHO_TERMS] for word in term]
        if any(found[i:i + len(run)] == run for i in range(len(found) - len(run) + 1)):
            return True
    return False


def reject_reason(transcript: Transcript, speech_ms: int, values: FilterValues) -> str | None:
    """The reason to drop the utterance, or None if it goes on to the agent."""
    if not words(text=transcript.text):
        return "no text"
    texts = [item.text for item in transcript.models]
    if len(texts) > 1 and any(not words(text=text) for text in texts):
        return "a model gives no text"
    if transcript.language is not None and transcript.language not in values.languages:
        return f"the language {transcript.language} is not supported"
    if repeated(text=transcript.text):
        return "repeated words"
    if prompt_echo(text=transcript.text, prompt=values.vocabulary_prompt):
        return "terms of the vocabulary prompt"
    if len(texts) < 2:
        return None
    if speech_ms < values.agree_below_ms and not transcript.models_agree():
        return f"{speech_ms} ms of speech and the models do not agree"
    if not transcript.models_agree():
        phrases = {tuple(words(text=phrase)) for phrase in values.hallucinations}
        if tuple(words(text=transcript.text)) in phrases:
            return "a known made-up phrase and the models do not agree"
    ratio = min(word_ratio(first=texts[0], second=other) for other in texts[1:])
    if ratio < values.agree_min_ratio:
        return f"the models agree in {ratio:.2f} of the words"
    return None
