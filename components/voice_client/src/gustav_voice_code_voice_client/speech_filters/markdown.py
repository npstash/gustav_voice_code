"""The filter ``markdown``: it removes the Markdown markup and keeps the text.

A fenced code block becomes the phrase ``code_omitted`` of the language. A link keeps its text. Inline code
keeps its content. A table keeps the text of its cells. Headings, emphasis, list bullets, block quotes and
horizontal rules lose their marks.
"""
from __future__ import annotations

import re

from . import FilterContext

NAME = "markdown"

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$", re.MULTILINE | re.DOTALL)
_OPEN_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*\Z", re.MULTILINE | re.DOTALL)
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.*?)[ \t]*#*[ \t]*$", re.MULTILINE)
_SETEXT = re.compile(r"^[ \t]*(=+|-+)[ \t]*$", re.MULTILINE)
_RULE = re.compile(r"^[ \t]*([-*_])([ \t]*\1){2,}[ \t]*$", re.MULTILINE)
_QUOTE = re.compile(r"^[ \t]*(>[ \t]?)+", re.MULTILINE)
_BULLET = re.compile(r"^([ \t]*)[-*+][ \t]+", re.MULTILINE)
_TASK = re.compile(r"^([ \t]*)\[[ xX]\][ \t]+", re.MULTILINE)
_TABLE_SEPARATOR = re.compile(r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$", re.MULTILINE)
_TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*$", re.MULTILINE)
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_REFERENCE_LINK = re.compile(r"\[([^\]]+)\]\[[^\]]*\]")
_REFERENCE = re.compile(r"^[ \t]*\[[^\]]+\]:[ \t]+\S+.*$", re.MULTILINE)
_CODE = re.compile(r"(`+)(.+?)\1")
_STRONG_EMPHASIS = re.compile(r"(\*{1,3})(?=\S)(.+?)(?<=\S)\1")
_UNDERSCORE_EMPHASIS = re.compile(r"(?<![\w\\])(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)")
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_TAG = re.compile(r"</?[A-Za-z][^<>\n]*>")
_ESCAPABLE = "\\`*_{}[]()#+-.!>|~"
_ESCAPE = re.compile(r"\\([" + re.escape(_ESCAPABLE) + "])")
# A character that a backslash kept has a private-use character in its place until the end of the filter.
_KEPT = {character: chr(0xE000 + index) for index, character in enumerate(_ESCAPABLE)}
_RESTORED = {kept: character for character, kept in _KEPT.items()}
_KEPT_CHARACTER = re.compile("[" + "".join(_KEPT.values()) + "]")


def _table_row(match: re.Match[str]) -> str:
    cells = [cell.strip() for cell in match.group().strip().strip("|").split("|")]
    return ", ".join(cell for cell in cells if cell)


def apply(text: str, context: FilterContext) -> str:
    phrase = context.code_omitted
    text = _ESCAPE.sub(lambda match: _KEPT[match.group(1)], text)
    text = _FENCE.sub(lambda match: f"\n{phrase}\n", text)
    text = _OPEN_FENCE.sub(lambda match: f"\n{phrase}\n", text)
    text = _REFERENCE.sub("", text)
    text = _TABLE_SEPARATOR.sub("", text)
    text = _TABLE_ROW.sub(_table_row, text)
    text = _HEADING.sub(r"\1", text)
    text = _RULE.sub("", text)
    text = _SETEXT.sub("", text)
    text = _QUOTE.sub("", text)
    text = _BULLET.sub(r"\1", text)
    text = _TASK.sub(r"\1", text)
    text = _IMAGE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _REFERENCE_LINK.sub(r"\1", text)
    text = _CODE.sub(r"\2", text)
    text = _TAG.sub("", text)
    for _ in range(3):                      # nested emphasis, e.g. ***bold and italic***
        text = _STRONG_EMPHASIS.sub(r"\2", text)
        text = _UNDERSCORE_EMPHASIS.sub(r"\2", text)
    text = _STRIKE.sub(r"\1", text)
    return _KEPT_CHARACTER.sub(lambda match: _RESTORED[match.group()], text)


class _Filter:
    name = NAME

    def apply(self, text: str, context: FilterContext) -> str:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
