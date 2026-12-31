"""The filter ``urls``: a URL becomes its host name, without ``www.``. The host name comes from the whole URL."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from gustav_voice_code_voice_client.spoken_text import Part, SpokenText

from . import FilterContext

NAME = "urls"

_URL = re.compile(r"(?<![\w/])(?:[a-zA-Z][a-zA-Z0-9+.-]*://|www\.)[^\s<>()\[\]{}\"'`]+")
_TRAILING = ".,;:!?"


def _host(match: re.Match[str]) -> list[Part]:
    url = match.group()
    while url and url[-1] in _TRAILING:
        url = url[:-1]
    parts = urlsplit(url if "://" in url else f"//{url}")
    host = parts.hostname or ""
    host = host.removeprefix("www.")
    end = match.start() + len(url)
    return [Part(start=match.start(), end=end, text=host or url), Part(start=end, end=match.end())]


def apply(text: SpokenText, context: FilterContext) -> SpokenText:
    return text.sub(pattern=_URL, replace=_host)


class _Filter:
    name = NAME

    def apply(self, text: SpokenText, context: FilterContext) -> SpokenText:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
