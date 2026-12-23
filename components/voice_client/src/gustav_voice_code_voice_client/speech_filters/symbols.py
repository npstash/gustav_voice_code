"""The filter ``symbols``: the last safety net. It removes the characters that the speech engine reads aloud but
that have no place in speech, and cleans up the white space and the dangling punctuation that the filters left."""
from __future__ import annotations

import re

from . import FilterContext

NAME = "symbols"

_SYMBOLS = re.compile(r"[`~|<>{}\[\]#*_\\^]+")
_SPACES = re.compile(r"[ \t]+")
_SPACE_BEFORE_PUNCTUATION = re.compile(r" +([.,;:!?])")
_PUNCTUATION_RUN = re.compile(r"[.,;:!?](?:[ \t]*[.,;:!?])+")
_SENTENCE_END = ".!?"
_LINE_START = re.compile(r"^[ \t]*[.,;:!?]+[ \t]*", re.MULTILINE)
_ONLY_PUNCTUATION = re.compile(r"^[ \t]*[-.,;:!?'\"]*[ \t]*$", re.MULTILINE)
_BLANK_LINES = re.compile(r"\n{3,}")


def _one_mark(match: re.Match[str]) -> str:
    """One mark for a run of punctuation: the last end of a sentence in it, else its first mark. Three or more
    full stops stay as one ellipsis."""
    run = match.group()
    marks = [mark for mark in run if not mark.isspace()]
    if marks.count(".") == len(marks) and len(marks) >= 3:
        return "..."
    ends = [mark for mark in marks if mark in _SENTENCE_END]
    return ends[-1] if ends else marks[0]


def apply(text: str, context: FilterContext) -> str:
    text = _SYMBOLS.sub(" ", text)
    text = _SPACES.sub(" ", text)
    text = _SPACE_BEFORE_PUNCTUATION.sub(r"\1", text)
    text = _PUNCTUATION_RUN.sub(_one_mark, text)
    text = _LINE_START.sub("", text)
    text = _ONLY_PUNCTUATION.sub("", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


class _Filter:
    name = NAME

    def apply(self, text: str, context: FilterContext) -> str:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
