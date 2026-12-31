"""The filter ``markdown``: it removes the Markdown markup and keeps the text.

A fenced code block becomes the phrase ``code_omitted`` of the language. A link keeps its text. Inline code
keeps its content. A table keeps the text of its cells. Headings, emphasis, list bullets, block quotes and
horizontal rules lose their marks. The phrase comes from the whole code block.
"""
from __future__ import annotations

import re

from gustav_voice_code_voice_client.spoken_text import Part, SpokenText, replaced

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
_CELL = re.compile(r"[^|]+")


def _table_row(match: re.Match[str]) -> list[Part]:
    """The cells of a row with a comma between them. Each cell keeps its characters."""
    parts: list[Part] = []
    for cell in _CELL.finditer(match.group()):
        content = cell.group()
        start = match.start() + cell.start() + len(content) - len(content.lstrip())
        end = match.start() + cell.start() + len(content.rstrip())
        if start >= end:
            continue
        if parts:
            parts.append(Part(start=match.start(), end=match.end(), text=", "))
        parts.append(Part(start=start, end=end))
    return parts


def apply(text: SpokenText, context: FilterContext) -> SpokenText:
    phrase = f"\n{context.code_omitted}\n"
    text = text.sub(pattern=_ESCAPE, replace=lambda match: [replaced(match=match, text=_KEPT[match.group(1)])])
    text = text.replace_with(pattern=_FENCE, text=phrase)
    text = text.replace_with(pattern=_OPEN_FENCE, text=phrase)
    text = text.remove(pattern=_REFERENCE)
    text = text.remove(pattern=_TABLE_SEPARATOR)
    text = text.sub(pattern=_TABLE_ROW, replace=_table_row)
    text = text.keep_group(pattern=_HEADING, group=1)
    text = text.remove(pattern=_RULE)
    text = text.remove(pattern=_SETEXT)
    text = text.remove(pattern=_QUOTE)
    text = text.keep_group(pattern=_BULLET, group=1)
    text = text.keep_group(pattern=_TASK, group=1)
    text = text.keep_group(pattern=_IMAGE, group=1)
    text = text.keep_group(pattern=_LINK, group=1)
    text = text.keep_group(pattern=_REFERENCE_LINK, group=1)
    text = text.keep_group(pattern=_CODE, group=2)
    text = text.remove(pattern=_TAG)
    for _ in range(3):                      # nested emphasis, e.g. ***bold and italic***
        text = text.keep_group(pattern=_STRONG_EMPHASIS, group=2)
        text = text.keep_group(pattern=_UNDERSCORE_EMPHASIS, group=2)
    text = text.keep_group(pattern=_STRIKE, group=1)
    return text.sub(pattern=_KEPT_CHARACTER,
                    replace=lambda match: [replaced(match=match, text=_RESTORED[match.group()])])


class _Filter:
    name = NAME

    def apply(self, text: SpokenText, context: FilterContext) -> SpokenText:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
