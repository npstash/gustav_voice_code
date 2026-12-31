"""The filter ``paths``: a file path becomes the name of its file without the extension, or the name of its last
folder when it has no file.

A word is a path when it starts with ``/``, ``~/``, ``./`` or ``../``, when it has two or more ``/``, or when it has
one ``/`` and ends with a file extension or with that ``/``, e.g. ``tests/``. A Windows path with ``\\`` counts in
the same way. ``and/or`` and ``read/write`` stay. The filter removes a line number and a column number after a path.
The spoken name comes from the whole path, with its line number and its column number.
"""
from __future__ import annotations

import re

from gustav_voice_code_voice_client.spoken_text import Part, SpokenText

from . import FilterContext

NAME = "paths"

_WORD = re.compile(r"\S+")
_LEADING = "(\"'`[{<"
_TRAILING = ".,;:!?\"'`]}>)"
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_STARTS = ("/", "~/", "./", "../", "\\", "~\\", ".\\", "..\\")
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_LOCATION = re.compile(r":\d+(?::\d+)?$")           # a line and a column after a path, e.g. main.py:105:7


def is_path(word: str) -> bool:
    """True if a word is a file or folder path."""
    if "://" in word or "@" in word:
        return False
    if word.startswith(_STARTS) or _DRIVE.match(word):
        return True
    separators = word.count("/") + word.count("\\")
    if separators >= 2:
        return True
    if separators != 1:
        return False
    if word.endswith(("/", "\\")):
        return len(word) > 1                    # a folder, e.g. tests/
    return _EXTENSION.search(word) is not None and not word.endswith(".")


def spoken_name(word: str) -> str:
    """The spoken form of a path: the file name without the extension, or the last folder name."""
    parts = [part for part in re.split(r"[\\/]+", word) if part and part not in (".", "..", "~")]
    if not parts:
        return ""
    name = parts[-1]
    if _DRIVE.match(name + "/"):
        return name[:-1]                        # a drive alone, e.g. C:
    if name.startswith(".") and name.count(".") == 1:
        return name[1:]                         # a hidden file has no extension, e.g. .bashrc
    return _EXTENSION.sub("", name) if name.count(".") == 1 or _EXTENSION.search(name) else name


def _replace(match: re.Match[str]) -> list[Part]:
    word = match.group()
    start = 0
    while start < len(word) and word[start] in _LEADING:
        start += 1
    end = len(word)
    while end > start and word[end - 1] in _TRAILING and not word[start:end].endswith(("./", "../")):
        end -= 1
    core = _LOCATION.sub("", word[start:end])
    if not core or not is_path(word=core):
        return [Part(start=match.start(), end=match.end())]
    at = match.start()
    return [Part(start=at, end=at + start), Part(start=at + start, end=at + end, text=spoken_name(word=core)),
            Part(start=at + end, end=match.end())]


def apply(text: SpokenText, context: FilterContext) -> SpokenText:
    return text.sub(pattern=_WORD, replace=_replace)


class _Filter:
    name = NAME

    def apply(self, text: SpokenText, context: FilterContext) -> SpokenText:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply", "is_path", "spoken_name"]
