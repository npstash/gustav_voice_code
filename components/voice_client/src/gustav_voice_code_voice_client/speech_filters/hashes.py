"""The filter ``hashes``: it removes hashes and fingerprints.

A hash is a run of 7 to 40 hexadecimal characters with at least one digit and at least one letter. A fingerprint
is ``SHA256:…`` or ``MD5:…``, or hexadecimal pairs with colons between them.
"""
from __future__ import annotations

import re

from gustav_voice_code_voice_client.spoken_text import SpokenText

from . import FilterContext

NAME = "hashes"

_HASH = re.compile(r"(?<![\w.])(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{7,40}(?![\w.]\w)")
_FINGERPRINT = re.compile(r"\b(?:SHA(?:1|256|512)|MD5):[A-Za-z0-9+/=]+", re.IGNORECASE)
_COLON_PAIRS = re.compile(r"\b(?:[0-9a-fA-F]{2}:){3,}[0-9a-fA-F]{2}\b")


def apply(text: SpokenText, context: FilterContext) -> SpokenText:
    text = text.remove(pattern=_FINGERPRINT)
    text = text.remove(pattern=_COLON_PAIRS)
    return text.remove(pattern=_HASH)


class _Filter:
    name = NAME

    def apply(self, text: SpokenText, context: FilterContext) -> SpokenText:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
