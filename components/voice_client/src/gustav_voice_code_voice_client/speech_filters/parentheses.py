"""The filter ``parentheses``: it removes the text inside ``( )`` and the brackets. A bracket without its pair
on the same line is removed too."""
from __future__ import annotations

import re

from gustav_voice_code_voice_client.spoken_text import SpokenText

from . import FilterContext

NAME = "parentheses"

_GROUP = re.compile(r"\([^()\n]*\)")
_STRAY = re.compile(r"[()]")


def apply(text: SpokenText, context: FilterContext) -> SpokenText:
    while True:
        changed = text.remove(pattern=_GROUP)
        if changed.text == text.text:
            break
        text = changed
    return text.remove(pattern=_STRAY)


class _Filter:
    name = NAME

    def apply(self, text: SpokenText, context: FilterContext) -> SpokenText:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
