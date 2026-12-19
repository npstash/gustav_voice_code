"""The guard phrase.

The guard phrase is a regular expression. It applies to the words of the raw text: in lowercase,
without punctuation and without fillers, with one space between two words. The match ignores
case. The words of the match and the fillers next to them are removed from the raw text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_WORD = re.compile(r"[\w']+")
_EDGE = re.compile(r"^[\s.,;:!?…\"'”“»«-]+|[\s.,;:!?…\"'”“»«-]+$")

# Words without content that speakers put between other words, in English and German.
FILLERS: frozenset[str] = frozenset({
    "um", "umm", "uh", "uhm", "uhh", "erm", "hm", "hmm", "mhm", "mm",
    "äh", "ähm", "öh", "öhm", "ehm",
})


@dataclass(frozen=True)
class _Word:
    text: str
    start: int
    end: int


def compile_phrase(phrase: str) -> re.Pattern[str]:
    """Compile the guard phrase. Raise re.error if it is not a valid regular expression."""
    return re.compile(phrase, flags=re.IGNORECASE)


def apply(raw: str, phrase: str) -> str | None:
    """Return the text without the match of the phrase, or None if the phrase does not match."""
    if not phrase.strip():
        return raw.strip()
    words = [_Word(m.group(0).lower(), m.start(), m.end()) for m in _WORD.finditer(raw)]
    kept = [w for w in words if w.text not in FILLERS]
    normal = " ".join(w.text for w in kept)
    match = compile_phrase(phrase).search(normal)
    if match is None:
        return None
    first, last = _matched_words(kept=kept, start=match.start(), end=match.end())
    if first > last:
        return _clean(raw)
    before = raw[: kept[first - 1].end] if first > 0 else ""
    after = raw[kept[last + 1].start:] if last + 1 < len(kept) else ""
    parts = [p for p in (_clean(before), _clean(after)) if p]
    return " ".join(parts)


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
