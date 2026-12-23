"""The speech filters: they make the spoken text of a reply or a notice from its text (REQ-197).

Each filter is one module of this package with one object ``FILTER`` of the interface ``SpeechFilter``. The
configuration key ``speech.filters`` names the filters that run, in order. The text that the filters give goes to
the speech engine; the text of the entry stays as the agent gave it.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.jsontypes import JsonValue


@dataclass(frozen=True)
class FilterContext:
    """What a filter knows about the text. ``language``: the language of the reply. ``code_omitted``: the phrase
    that takes the place of a code block, in that language."""
    language: str
    code_omitted: str


class SpeechFilter(Protocol):
    """One step of the filter pipeline."""

    @property
    def name(self) -> str:
        """The name in the configuration key ``speech.filters``."""

    def apply(self, text: str, context: FilterContext) -> str:
        """The text with the change of this filter."""


def _registry() -> dict[str, SpeechFilter]:
    from . import hashes, markdown, parentheses, paths, symbols, urls

    filters: list[SpeechFilter] = [markdown.FILTER, urls.FILTER, paths.FILTER, hashes.FILTER, parentheses.FILTER,
                                   symbols.FILTER]
    return {item.name: item for item in filters}


FILTERS: Mapping[str, SpeechFilter] = _registry()
DEFAULT_NAMES: tuple[str, ...] = tuple(FILTERS)     # SPEECH_FILTERS: the default list, in order


class SpeechFilters:
    """The filter pipeline of a configuration: the filters of ``speech.filters``, in their order."""

    def __init__(self, filters: Sequence[SpeechFilter]):
        self._filters = tuple(filters)

    @classmethod
    def of(cls, names: Sequence[str]) -> SpeechFilters:
        """The pipeline of the filter names. Raise ConfigError for a name that is no filter."""
        unknown = [name for name in names if name not in FILTERS]
        if unknown:
            raise ConfigError(f"{', '.join(unknown)}: not a speech filter; the filters are {', '.join(FILTERS)}")
        return cls([FILTERS[name] for name in names])

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self._filters)

    def apply(self, text: str, context: FilterContext) -> str:
        """The spoken text of ``text``. When a filter would leave no text, the pipeline stops before that filter."""
        for item in self._filters:
            result = item.apply(text=text, context=context)
            if not result.strip():
                break
            text = result
        return text.strip()


def check_names(value: JsonValue) -> None:
    """The validator of the key ``speech.filters``: a list of filter names."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"give a list of speech filters: {', '.join(FILTERS)}")
    SpeechFilters.of([item for item in value if isinstance(item, str)])


__all__ = ["DEFAULT_NAMES", "FILTERS", "FilterContext", "SpeechFilter", "SpeechFilters", "check_names"]
