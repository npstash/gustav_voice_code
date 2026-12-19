"""The guard phrase.

The raw text must end with the guard phrase. The check ignores case, spaces and
the punctuation that Whisper puts at the end. There is no other tolerance.
"""
from __future__ import annotations

import re

_END = re.compile(r"[\s.,;:!?…\"'”“»«-]+$")


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def apply(raw: str, phrase: str) -> str | None:
    """Return the text without the phrase, or None if the phrase is not at the end."""
    want = _words(phrase)
    if not want:
        return raw.strip()
    stripped = _END.sub("", raw.strip())
    words = list(re.finditer(r"[\w']+", stripped))
    if len(words) < len(want) or [m.group(0).lower() for m in words[-len(want):]] != want:
        return None
    text = stripped[: words[-len(want)].start()]
    return _END.sub("", text).strip()
