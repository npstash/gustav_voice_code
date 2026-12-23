"""The filter ``urls``: a URL becomes its host name, without ``www.``."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from . import FilterContext

NAME = "urls"

_URL = re.compile(r"(?<![\w/])(?:[a-zA-Z][a-zA-Z0-9+.-]*://|www\.)[^\s<>()\[\]{}\"'`]+")
_TRAILING = ".,;:!?"


def _host(match: re.Match[str]) -> str:
    url = match.group()
    rest = ""
    while url and url[-1] in _TRAILING:
        rest = url[-1] + rest
        url = url[:-1]
    parts = urlsplit(url if "://" in url else f"//{url}")
    host = parts.hostname or ""
    host = host.removeprefix("www.")
    return (host or url) + rest


def apply(text: str, context: FilterContext) -> str:
    return _URL.sub(_host, text)


class _Filter:
    name = NAME

    def apply(self, text: str, context: FilterContext) -> str:
        return apply(text=text, context=context)


FILTER = _Filter()

__all__ = ["FILTER", "NAME", "apply"]
