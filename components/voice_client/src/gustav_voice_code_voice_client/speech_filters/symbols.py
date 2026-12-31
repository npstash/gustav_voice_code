"""The filter ``symbols``: the last safety net. It removes the characters that the speech engine reads aloud but
that have no place in speech, and cleans up the white space and the dangling punctuation that the filters left."""
from __future__ import annotations

import re

from gustav_voice_code_voice_client.spoken_text import Part, SpokenText, kept, replaced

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
_LINE_SPACE = re.compile(r"^[^\S\n]+|[^\S\n]+$", re.MULTILINE)   # the white space at the ends of each line


def _one_mark(match: re.Match[str]) -> list[Part]:
    """One mark for a run of punctuation: the last end of a sentence in it, else its first mark. Three or more
    full stops stay as one ellipsis."""
    run = match.group()
    marks = [mark for mark in run if not mark.isspace()]
    if marks.count(".") == len(marks) and len(marks) >= 3:
        return [replaced(match=match, text="...")]
    ends = [mark for mark in marks if mark in _SENTENCE_END]
    return [replaced(match=match, text=ends[-1] if ends else marks[0])]


def apply(text: SpokenText, context: FilterContext) -> SpokenText:
    text = text.replace_with(pattern=_SYMBOLS, text=" ")
    text = text.replace_with(pattern=_SPACES, text=" ")
    text = text.sub(pattern=_SPACE_BEFORE_PUNCTUATION, replace=lambda match: [kept(match=match, group=1)])
    text = text.sub(pattern=_PUNCTUATION_RUN, replace=_one_mark)
    text = text.remove(pattern=_LINE_START)
    text = text.remove(pattern=_ONLY_PUNCTUATION)
    text = text.remove(pattern=_LINE_SPACE)
    return text.replace_with(pattern=_BLANK_LINES, text="\n\n").strip()


class _Filter:
    name = NAME

    def apply(self, text: SpokenText, context: FilterContext) -> SpokenText:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
