"""The filter ``parentheses``: it removes the text inside ``( )`` and the brackets. A bracket without its pair
on the same line is removed too."""
from __future__ import annotations

import re

from . import FilterContext

NAME = "parentheses"

_GROUP = re.compile(r"\([^()\n]*\)")
_STRAY = re.compile(r"[()]")


def apply(text: str, context: FilterContext) -> str:
    while True:
        changed = _GROUP.sub("", text)
        if changed == text:
            break
        text = changed
    return _STRAY.sub("", text)


class _Filter:
    name = NAME

    def apply(self, text: str, context: FilterContext) -> str:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
