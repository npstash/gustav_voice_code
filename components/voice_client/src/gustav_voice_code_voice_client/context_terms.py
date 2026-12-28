"""The context terms of the prompt: the rare terms of the last reply of the agent (REQ-022).

Each word of the reply gets a score: its rarity in the word frequencies of the supported languages, plus
points for the shape of code and of a name. The terms with the highest scores follow VOCABULARY_PROMPT in the
prompt of the next utterance, so that the audio service writes them correctly.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from gustav_voice_code_voice_client.multilingual import WordFrequency

RARE_ZIPF = 4.0            # a word with this Zipf frequency or more gets no rarity points
CODE_SHAPE_POINTS = 2.0    # for each of the two code shapes
NAME_SHAPE_POINTS = 1.0    # for an acronym or a capital letter in the middle of a sentence
TERM_LENGTH_MIN = 3        # a shorter word is no term

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"\w[\w./\-]*\w|\w")
_SNAKE_OR_CAMEL = re.compile(r"_|[a-z][A-Z]")
_PATH = re.compile(r"[./]")
_DIGIT = re.compile(r"\d")
_LETTER = re.compile(r"[^\W\d_]")


@dataclass(frozen=True)
class TermRules:
    """The values of the selection, from the configuration."""

    score_min: float           # CONTEXT_SCORE_MIN
    terms_max: int             # CONTEXT_TERMS_MAX


def score(word: str, sentence_start: bool, languages: Sequence[str], words: WordFrequency) -> float:
    """The score of one word. ``sentence_start``: the word is the first word of its sentence."""
    zipf = max((words.zipf(word=word, language=language) for language in languages), default=0.0)
    value = max(0.0, RARE_ZIPF - zipf)
    if _SNAKE_OR_CAMEL.search(word):
        value += CODE_SHAPE_POINTS
    if _PATH.search(word) or (_DIGIT.search(word) and _LETTER.search(word)):
        value += CODE_SHAPE_POINTS
    if len(word) >= 2 and word.isupper():
        value += NAME_SHAPE_POINTS
    elif word[0].isupper() and not sentence_start:
        value += NAME_SHAPE_POINTS
    return value


def context_terms(reply: str, vocabulary: Sequence[str], languages: Sequence[str], words: WordFrequency,
                  rules: TermRules) -> list[str]:
    """The context terms of a reply, the term with the highest score last.

    ``vocabulary`` holds the terms of VOCABULARY_PROMPT: their words are no context terms.
    """
    known = {word.lower() for term in vocabulary for word in term.split()}
    scores: dict[str, float] = {}         # by the term in lowercase
    forms: dict[str, str] = {}            # the first form of each term in the reply
    for sentence in _SENTENCE.split(reply):
        for index, match in enumerate(_WORD.finditer(sentence)):
            word = match.group()
            key = word.lower()
            if len(word) < TERM_LENGTH_MIN or word.isdigit() or key in known:
                continue
            value = score(word=word, sentence_start=index == 0, languages=languages, words=words)
            forms.setdefault(key, word)
            scores[key] = max(scores.get(key, 0.0), value)
    # A stable sort: of two terms with the same score, the earlier term of the reply comes first.
    ranked = sorted((key for key, value in scores.items() if value >= rules.score_min),
                    key=lambda key: scores[key], reverse=True)
    return [forms[key] for key in reversed(ranked[:rules.terms_max])]
