"""The guard phrase.

The guard phrase applies to the words of the raw text: in lowercase, without punctuation and without
fillers, with one space between two words. The match ignores case.

A phrase without a special character of a regular expression is plain words, e.g. "agent". The raw text must
start with these whole words. The words after them are the command.

Each other phrase is a regular expression. If the expression has the group "command", the words of this group are
the command. Else the words of the match and the fillers next to them are removed from the raw text.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

_WORD = re.compile(r"[\w'’]+")
_EDGE = re.compile(r"^[\s.,;:!?…\"'”“»«-]+|[\s.,;:!?…\"'”“»«-]+$")

_SPECIAL = frozenset(r".^$*+?{}[]\|()")     # a phrase with one of these characters is a regular expression

COMMAND_GROUP = "command"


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


def is_plain(phrase: str) -> bool:
    """True if the phrase is plain words and no regular expression."""
    return _SPECIAL.isdisjoint(phrase)


def has_word(phrase: str) -> bool:
    return bool(_words(text=phrase))


def compile_phrase(phrase: str) -> re.Pattern[str]:
    """Compile the guard phrase. Raise re.error if it is not a valid regular expression."""
    return re.compile(phrase, flags=re.IGNORECASE)


def apply(raw: str, phrase: str, fillers: Collection[str]) -> str | None:
    """Return the command in the raw text, or None if the phrase does not match.

    ``fillers``: the words that do not count.
    """
    if not phrase.strip():
        return raw.strip()
    raw, phrase = unicodedata.normalize("NFC", raw), unicodedata.normalize("NFC", phrase)
    ignored = frozenset(f.lower() for f in fillers)
    kept = [w for w in _words(text=raw) if w.text not in ignored]
    if is_plain(phrase=phrase):
        return _after_plain(raw=raw, kept=kept, wanted=[w.text for w in _words(text=phrase) if w.text not in ignored])
    normal = " ".join(w.text for w in kept)
    match = compile_phrase(phrase).search(normal)
    if match is None:
        return None
    if COMMAND_GROUP in match.re.groupindex:
        return _group_text(raw=raw, kept=kept, start=match.start(COMMAND_GROUP), end=match.end(COMMAND_GROUP))
    first, last = _matched_words(kept=kept, start=match.start(), end=match.end())
    if first > last:
        return _clean(raw)
    before = raw[: kept[first - 1].end] if first > 0 else ""
    after = raw[kept[last + 1].start:] if last + 1 < len(kept) else ""
    parts = [p for p in (_clean(before), _clean(after)) if p]
    return " ".join(parts)


def _after_plain(*, raw: str, kept: list[_Word], wanted: list[str]) -> str | None:
    """Return the raw text after the wanted words, or None if the text does not start with them."""
    count = len(wanted)
    if count == 0 or [w.text for w in kept[:count]] != wanted:
        return None
    return _clean(raw[kept[count].start:]) if count < len(kept) else ""


def _group_text(*, raw: str, kept: list[_Word], start: int, end: int) -> str:
    """Return the raw text of the words that the span of the group touches."""
    if start < 0:
        return ""
    first, last = _matched_words(kept=kept, start=start, end=end)
    if first > last:
        return ""
    return _clean(raw[kept[first].start: kept[last].end])


def _matched_words(*, kept: list[_Word], start: int, end: int) -> tuple[int, int]:
    """Return the indexes of the first and the last word that the span of the normal text touches."""
    first, last, pos = len(kept), -1, 0
    for index, word in enumerate(kept):
        word_end = pos + len(word.text)
        if pos < end and word_end > start:
            first, last = min(first, index), index
        pos = word_end + 1
    return first, last


def _clean(text: str) -> str:
    return _EDGE.sub("", text.strip())
