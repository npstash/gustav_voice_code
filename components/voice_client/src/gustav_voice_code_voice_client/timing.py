"""The times of the spoken words of a text.

A word is a run of characters without white space. Its character positions exclude the punctuation at its start
and at its end; a run without a letter or a digit is no spoken word. ``WordTime`` gives its character positions in
the text of the speech engine and its times in milliseconds from the start of the speech. ``SpokenWord`` adds the
positions of the word in the original text of the entry. This module loads no audio library.
"""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue

_WORD = re.compile(r"\S+")


@dataclass(frozen=True)
class WordTime:
    """One word of the speech of a text: ``start`` and ``end`` are character positions in that text, ``start_ms``
    and ``end_ms`` the times from the start of the speech of that text."""
    start: int
    end: int
    start_ms: int
    end_ms: int

    def shifted(self, *, characters: int, ms: int) -> WordTime:
        """The same word later in a text and later in the speech."""
        return WordTime(start=self.start + characters, end=self.end + characters, start_ms=self.start_ms + ms,
                        end_ms=self.end_ms + ms)


@dataclass(frozen=True)
class SpokenWord:
    """One spoken word of an entry: ``start`` and ``end`` are character positions in the spoken text,
    ``text_start`` and ``text_end`` the positions of the original characters of the word in the text of the entry,
    ``start_ms`` and ``end_ms`` the times from the start of the speech of the entry."""
    start: int
    end: int
    text_start: int
    text_end: int
    start_ms: int
    end_ms: int

    def to_json(self) -> JsonObject:
        return {"start": self.start, "end": self.end, "text_start": self.text_start, "text_end": self.text_end,
                "start_ms": self.start_ms, "end_ms": self.end_ms}

    @classmethod
    def of_json(cls, value: JsonValue) -> SpokenWord | None:
        """The word of a JSON object. None for a value that is no word."""
        if not isinstance(value, dict):
            return None
        fields = [value.get(key) for key in ("start", "end", "text_start", "text_end", "start_ms", "end_ms")]
        numbers = [field for field in fields if isinstance(field, int) and not isinstance(field, bool)]
        if len(numbers) != len(fields):
            return None
        start, end, text_start, text_end, start_ms, end_ms = numbers
        return cls(start=start, end=end, text_start=text_start, text_end=text_end, start_ms=start_ms, end_ms=end_ms)


def word_spans(text: str) -> list[tuple[int, int]]:
    """The character positions (start, end) of each word of a text."""
    return [(match.start(), match.end()) for match in _WORD.finditer(text)]


def _without_punctuation(text: str, words: Sequence[WordTime]) -> list[WordTime]:
    """The words with the punctuation at their start and at their end removed from their character positions.
    The times stay. A word without a letter or a digit goes."""
    result: list[WordTime] = []
    for word in words:
        start, end = word.start, word.end
        while start < end and not text[start].isalnum():
            start += 1
        while end > start and not text[end - 1].isalnum():
            end -= 1
        if start < end:
            result.append(WordTime(start=start, end=end, start_ms=word.start_ms, end_ms=word.end_ms))
    return result


def estimate(text: str, start_ms: int, end_ms: int) -> list[WordTime]:
    """The words of a text with estimated times: the time from ``start_ms`` to ``end_ms`` is split over the
    words by their character counts."""
    spans = word_spans(text)
    total = sum(end - start for start, end in spans)
    if not spans or total == 0:
        return []
    length = max(0, end_ms - start_ms)
    words: list[WordTime] = []
    done = 0
    for start, end in spans:
        word_start = start_ms + round(length * done / total)
        done += end - start
        word_end = start_ms + round(length * done / total)
        words.append(WordTime(start=start, end=end, start_ms=word_start, end_ms=word_end))
    return _without_punctuation(text=text, words=words)


def timed(text: str, times_ms: Sequence[tuple[int, int]]) -> list[WordTime]:
    """The words of a text with the measured time (start, end) of each one, in order. The count of the times
    must be the count of the words; else the times are estimated from the first start to the last end."""
    spans = word_spans(text)
    if not times_ms:
        return estimate(text=text, start_ms=0, end_ms=0)
    if len(times_ms) != len(spans):
        return estimate(text=text, start_ms=times_ms[0][0], end_ms=times_ms[-1][1])
    return _without_punctuation(text=text, words=[WordTime(start=start, end=end, start_ms=start_ms, end_ms=end_ms)
                                                  for (start, end), (start_ms, end_ms)
                                                  in zip(spans, times_ms, strict=True)])


def words_json(words: Sequence[SpokenWord]) -> str:
    """The JSON text of a list of words."""
    return json.dumps([word.to_json() for word in words], separators=(",", ":"))


def words_of_json(text: str | None) -> tuple[SpokenWord, ...] | None:
    """The words of a JSON text. None for no text and for a text that is no list of words, e.g. a word without
    ``text_start``."""
    if text is None:
        return None
    try:
        data: JsonValue = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, list):
        return None
    words = [SpokenWord.of_json(value=item) for item in data]
    if any(word is None for word in words):
        return None
    return tuple(word for word in words if word is not None)


__all__ = ["SpokenWord", "WordTime", "estimate", "timed", "word_spans", "words_json", "words_of_json"]
