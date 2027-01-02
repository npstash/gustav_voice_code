"""The guard phrase: one word that a spoken command must start with, e.g. "agent".

Case, punctuation and fillers do not count. The words after the guard phrase are the command.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

_WORD = re.compile(r"[\w'’]+")
_EDGE = re.compile(r"^[\s.,;:!?…\"'”“»«-]+|[\s.,;:!?…\"'”“»«-]+$")


@dataclass(frozen=True)
class _Word:
    text: str
    start: int
    end: int


def _words(text: str) -> list[_Word]:
    """The words of a text in lowercase, each one without apostrophes at its edges."""
    found = (_Word(text=m.group(0).lower().replace("’", "'").strip("'"), start=m.start(), end=m.end())
             for m in _WORD.finditer(text))
    return [word for word in found if word.text]


def _only_word(phrase: str) -> str | None:
    """The word of a guard phrase in lowercase, or None if the phrase is not exactly one word."""
    phrase = unicodedata.normalize("NFC", phrase)
    words = _words(text=phrase)
    return words[0].text if len(words) == 1 and _WORD.fullmatch(phrase) else None


def is_valid(phrase: str) -> bool:
    """True if the phrase is exactly one word, with no other character."""
    return _only_word(phrase=phrase) is not None


def apply(raw: str, phrase: str, fillers: Collection[str]) -> str | None:
    """Return the command in the raw text, or None if the text does not start with the phrase.

    ``fillers``: the words that do not count. The word of the phrase counts always.
    """
    raw, wanted = unicodedata.normalize("NFC", raw), _only_word(phrase=phrase)
    ignored = frozenset(f.lower() for f in fillers) - {wanted}
    kept = [w for w in _words(text=raw) if w.text not in ignored]
    if wanted is None or not kept or kept[0].text != wanted:
        return None
    return _EDGE.sub("", raw[kept[1].start:]) if len(kept) > 1 else ""
