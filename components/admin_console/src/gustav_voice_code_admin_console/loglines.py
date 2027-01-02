"""The last lines of the log file for the page Logs."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from gustav_voice_code_voice_client.logs import LEVELS

LINES_MAX = 500                  # LOG_PAGE_LINES: the most log lines of the page
DEFAULT_LEVEL = "INFO"
_START = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (CRITICAL|ERROR|WARNING|INFO|DEBUG) (\S+) (.*)")


@dataclass(frozen=True)
class LogLine:
    """A log line. ``text``: its message, with the lines of its traceback."""
    time: str
    level: str
    component: str
    text: str


@dataclass(frozen=True)
class LogView:
    """``lines``: the lines that match, the newest first. ``components``: each component of the files that were read."""
    lines: list[LogLine]
    components: list[str]


def parse(text: str) -> list[LogLine]:
    """The log lines of a file, the oldest first. The text before the first complete line is not used."""
    found: list[LogLine] = []
    more: list[str] = []

    def close() -> None:
        if found and more:
            last = found[-1]
            found[-1] = LogLine(time=last.time, level=last.level, component=last.component,
                                text="\n".join([last.text, *more]))
        more.clear()

    for line in text.split("\n"):
        match = _START.fullmatch(line)
        if match is None:
            more.append(line)
            continue
        close()
        found.append(LogLine(time=match[1], level=match[2], component=match[3], text=match[4]))
    if more and not more[-1]:
        more.pop()                                   # the end of the last line
    close()
    return found


def _files(log_file: Path) -> list[Path]:
    """The log file, then its old files from the newest to the oldest."""
    files = [log_file]
    while (old := log_file.with_name(f"{log_file.name}.{len(files)}")).is_file():
        files.append(old)
    return files


def last_lines(log_file: Path, level: str, component: str) -> LogView:
    """The last LINES_MAX lines at or above a level. ``component`` empty: of all components.

    An old file is read only when the newer files do not have enough lines. Raise OSError.
    """
    if level not in LEVELS:
        level = DEFAULT_LEVEL
    levels = logging.getLevelNamesMapping()
    lines: list[LogLine] = []
    components: set[str] = set()
    for path in _files(log_file=log_file):
        found = parse(text=path.read_text(encoding="utf-8", errors="replace"))
        components.update(line.component for line in found)
        lines.extend(line for line in reversed(found)
                     if levels[line.level] >= levels[level] and component in ("", line.component))
        if len(lines) >= LINES_MAX:
            break
    return LogView(lines=lines[:LINES_MAX], components=sorted(components))


__all__ = ["DEFAULT_LEVEL", "LINES_MAX", "LogLine", "LogView", "last_lines", "parse"]
