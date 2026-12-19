"""Find the parts of a sentence that are in another supported language (REQ-154).

Each word gets a language. A word is in another language when its Zipf frequency in that
language is at least FOREIGN_MARGIN higher than in the language of the sentence, and its frequency in
the language of the sentence is below OWN_COMMON_MIN. An identifier has IDENTIFIER_LANGUAGE. A word
that no language knows, a number and a word of one letter keep the language of the sentence.
Neighbouring words of one other language make one span.

The word frequencies come from ``wordfreq`` behind the interface ``WordFrequency``; tests give a fake.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

METHODS = ("split", "phonemes", "none")    # the values of MULTILINGUAL_METHOD

_WORD = re.compile(r"\w(?:[\w./'’-]*\w)?")
_CAMEL = re.compile(r"[a-z][A-Z]")
_INNER_MARK = re.compile(r"\w[_/.]\w|_")


class WordFrequency(Protocol):
    """The frequency of a word in a language, on the Zipf scale (0: unknown)."""

    def load(self) -> None: ...

    def zipf(self, word: str, language: str) -> float: ...


class WordfreqFrequency:
    """The word frequencies of the package wordfreq. The data loads at start."""

    def __init__(self, languages: Sequence[str]):
        self.languages = tuple(languages)

    def load(self) -> None:
        import wordfreq

        for language in self.languages:            # the first call of a language loads its word list
            wordfreq.zipf_frequency("start", language)

    def zipf(self, word: str, language: str) -> float:
        import wordfreq

        return float(wordfreq.zipf_frequency(word, language))


@dataclass(frozen=True)
class SplitRules:
    """The values of the language of a word, from the language settings."""

    identifier_language: str        # IDENTIFIER_LANGUAGE
    foreign_margin: float           # FOREIGN_MARGIN
    own_common_min: float           # OWN_COMMON_MIN


@dataclass(frozen=True)
class Span:
    """A part of a sentence and its language."""
    language: str
    text: str


def is_identifier(word: str) -> bool:
    """A name of code, e.g. snake_case, CamelCase, a.py, a/b, v2."""
    if _CAMEL.search(word) or _INNER_MARK.search(word):
        return True
    return any(c.isdigit() for c in word) and any(c.isalpha() for c in word)


def word_language(word: str, language: str, languages: set[str], words: WordFrequency, rules: SplitRules) -> str:
    """The language of one word in a sentence of the language ``language``."""
    others = sorted(languages - {language})
    if not others or len(word) < 2 or not any(c.isalpha() for c in word):
        return language
    if is_identifier(word):
        return rules.identifier_language if rules.identifier_language in languages else language
    own = words.zipf(word, language)
    if own >= rules.own_common_min:
        return language
    best, best_zipf = language, own + rules.foreign_margin
    for other in others:
        value = words.zipf(word, other)
        if value >= best_zipf:
            best, best_zipf = other, value
    return best


def spans(text: str, language: str, languages: set[str], words: WordFrequency, rules: SplitRules) -> list[Span]:
    """Cut a sentence into spans. The texts of the spans together give the sentence.

    A span of another language holds only words and the spaces between them. The text between
    such spans, also the punctuation, is in the language of the sentence.
    """
    foreign: list[tuple[int, int, str]] = []      # start, end, language
    for match in _WORD.finditer(text):
        found = word_language(word=match.group(), language=language, languages=languages, words=words,
                              rules=rules)
        if found == language:
            continue
        if foreign and foreign[-1][2] == found and not text[foreign[-1][1]:match.start()].strip():
            foreign[-1] = (foreign[-1][0], match.end(), found)
        else:
            foreign.append((match.start(), match.end(), found))
    result: list[Span] = []
    position = 0
    for start, end, found in foreign:
        if start > position:
            result.append(Span(language, text[position:start]))
        result.append(Span(found, text[start:end]))
        position = end
    if position < len(text):
        result.append(Span(language, text[position:]))
    return result
