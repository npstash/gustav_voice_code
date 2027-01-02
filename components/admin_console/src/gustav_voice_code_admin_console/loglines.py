"""The last lines of the log file for the page Logs."""
from __future__ import annotations

import dataclasses
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from gustav_voice_code_voice_client.logs import LEVELS

LINES_MAX = 500                  # LOG_PAGE_LINES: the most log lines of the page
DEFAULT_LEVEL = "INFO"
TEXT_MAX = 4000                  # the most characters of a line that the page shows
_LEVELS = {"CRITICAL", *LEVELS}
_TIME = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")


@dataclass(frozen=True)
class LogLine:
    """A log line. ``text``: its message, with the lines of its traceback."""
    time: str
    level: str
    component: str
    text: str


@dataclass(frozen=True)
class LogView:
    """``lines``: the lines that match. ``components``: each component of the files that were read."""
    lines: list[LogLine]
    components: list[str]


def parse(text: str, level: str, component: str) -> LogView:
    """The log lines of a file at or above a level, the oldest first. ``component`` empty: of all components.

    The text before the first complete line is not used.
    """
    numbers = logging.getLevelNamesMapping()
    wanted = {name for name in _LEVELS if numbers[name] >= numbers[level]}
    lines: list[LogLine] = []
    components: set[str] = set()
    parts: list[str] = []                 # the text of the last line of ``lines``, while its traceback goes on
    is_wanted = False

    def close() -> None:
        if parts:
            lines[-1] = dataclasses.replace(lines[-1], text="\n".join(parts))
        parts.clear()

    for line in text.removesuffix("\n").split("\n"):
        head = line[20:].split(" ", 2)
        if head[0] not in _LEVELS or len(head) < 3 or _TIME.fullmatch(line, 0, 19) is None:
            if is_wanted:
                parts.append(line)
            continue
        components.add(head[1])
        is_wanted = head[0] in wanted and component in ("", head[1])
        if is_wanted:
            close()
            lines.append(LogLine(time=line[:19], level=head[0], component=head[1], text=head[2]))
            parts.append(head[2])
    close()
    return LogView(lines=lines, components=sorted(components))


def _files(log_file: Path) -> list[Path]:
    """The log file, then its old files from the newest to the oldest."""
    files = [log_file]
    while (old := log_file.with_name(f"{log_file.name}.{len(files)}")).is_file():
        files.append(old)
    return files


def last_lines(log_file: Path, level: str, component: str) -> LogView:
    """The last LINES_MAX lines at or above a level, the newest first. ``component`` empty: of all components.

    An old file is read only when the newer files do not have enough lines. Raise OSError.
    """
    if level not in LEVELS:
        level = DEFAULT_LEVEL
    lines: list[LogLine] = []
    components: set[str] = set()
    for path in _files(log_file=log_file):
        try:
            found = parse(text=path.read_text(encoding="utf-8", errors="replace"), level=level, component=component)
        except FileNotFoundError:
            if path == log_file:
                raise
            break                                    # the log file changed to a new one in this moment
        components.update(found.components)
        lines.extend(reversed(found.lines))
        if len(lines) >= LINES_MAX:
            break
    shown = [line if len(line.text) <= TEXT_MAX else dataclasses.replace(line, text=f"{line.text[:TEXT_MAX]}…")
             for line in lines[:LINES_MAX]]
    return LogView(lines=shown, components=sorted(components))


__all__ = ["DEFAULT_LEVEL", "LINES_MAX", "LogLine", "LogView", "last_lines", "parse"]
