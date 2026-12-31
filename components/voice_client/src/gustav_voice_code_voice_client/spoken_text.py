"""A text that the speech filters changed, with the map from each of its characters to the original text.

The original text is the text of the entry: the text that the agent gave. Each character of a ``SpokenText`` has
the start and the end of the original characters that it comes from. A kept character comes from its own original
character. A character of a replacement comes from all the original characters that the replacement replaced.
A removed text has no character. Positions are Python string indices.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

Source = tuple[int, int]        # the start and the end of a range of the original text


@dataclass(frozen=True)
class Part:
    """One part of the result of a change. ``start`` and ``end``: the characters of the text before the change that
    the part comes from. ``text`` None: the part keeps these characters; else ``text`` replaces them."""
    start: int
    end: int
    text: str | None = None


Replace = Callable[[re.Match[str]], Sequence[Part]]


def kept(match: re.Match[str], group: int | str = 0) -> Part:
    """The part that keeps a group of a match. A group that did not match keeps nothing."""
    start, end = match.span(group)
    if start < 0:
        return Part(start=match.start(), end=match.start(), text="")
    return Part(start=start, end=end)


def replaced(match: re.Match[str], text: str) -> Part:
    """The part that replaces the whole match with a text."""
    return Part(start=match.start(), end=match.end(), text=text)


@dataclass(frozen=True)
class SpokenText:
    """A text and the original range of each of its characters: ``sources[i]`` is the range of ``text[i]``."""
    text: str
    sources: tuple[Source, ...]

    @classmethod
    def of(cls, text: str) -> SpokenText:
        """A text that no filter changed yet: each character comes from itself."""
        return cls(text=text, sources=tuple((index, index + 1) for index in range(len(text))))

    def source(self, start: int, end: int) -> Source:
        """The range of the original text that the characters ``start`` to ``end`` come from. For no characters:
        an empty range at the original position."""
        if start >= end:
            return self._point(position=start)
        sources = self.sources[start:end]
        return min(first for first, _ in sources), max(last for _, last in sources)

    def _point(self, position: int) -> Source:
        if position < len(self.sources):
            first = self.sources[position][0]
            return first, first
        last = self.sources[-1][1] if self.sources else 0
        return last, last

    def sub(self, pattern: re.Pattern[str], replace: Replace) -> SpokenText:
        """The text with each match of ``pattern`` replaced by the parts that ``replace`` gives, as ``re.sub``."""
        texts: list[str] = []
        sources: list[Source] = []
        done = 0
        for match in pattern.finditer(self.text):
            texts.append(self.text[done:match.start()])
            sources.extend(self.sources[done:match.start()])
            for part in replace(match):
                if part.text is None:
                    texts.append(self.text[part.start:part.end])
                    sources.extend(self.sources[part.start:part.end])
                elif part.text:
                    texts.append(part.text)
                    sources.extend([self.source(start=part.start, end=part.end)] * len(part.text))
            done = match.end()
        if done == 0 and not texts:
            return self
        texts.append(self.text[done:])
        sources.extend(self.sources[done:])
        return SpokenText(text="".join(texts), sources=tuple(sources))

    def remove(self, pattern: re.Pattern[str]) -> SpokenText:
        """The text without the matches of ``pattern``."""
        return self.sub(pattern=pattern, replace=lambda match: ())

    def replace_with(self, pattern: re.Pattern[str], text: str) -> SpokenText:
        """The text with each match of ``pattern`` replaced by ``text``."""
        return self.sub(pattern=pattern, replace=lambda match: (replaced(match=match, text=text),))

    def keep_group(self, pattern: re.Pattern[str], group: int | str) -> SpokenText:
        """The text with each match of ``pattern`` replaced by one of its groups."""
        return self.sub(pattern=pattern, replace=lambda match: (kept(match=match, group=group),))

    def strip(self) -> SpokenText:
        """The text without the white space at its start and at its end."""
        start = len(self.text) - len(self.text.lstrip())
        end = len(self.text.rstrip())
        if start >= end:
            return SpokenText(text="", sources=())
        return SpokenText(text=self.text[start:end], sources=self.sources[start:end])


__all__ = ["Part", "Source", "SpokenText", "kept", "replaced"]
