"""Log lines with time, level, component and message.

Each component is a logger ``voice_code.<component>``. Use ``get(component)``.
The loggers pass all levels. The log file gets all lines (DEBUG and higher), also the log lines of the agents.
"""
from __future__ import annotations

import logging
import logging.handlers
import textwrap
from pathlib import Path
from types import TracebackType

type ExceptionInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]

ROOT = "voice_code"
LEVELS = ("ERROR", "WARNING", "INFO", "DEBUG")
FORMAT = "%(asctime)s %(levelname)s %(component)s %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class _ComponentFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        name = record.name
        component = name[len(ROOT) + 1:] if name.startswith(ROOT + ".") else name
        record.component = "_".join(component.split()) or "-"        # one word in the line
        return True


class OneLineFormatter(logging.Formatter):
    """Each record is one line: a line break in the message becomes the two characters ``\\n``.

    A filter by time or by level then keeps the whole message. A traceback stays on its own lines. They
    are indented, thus no text of an exception looks like a record.
    """

    def formatMessage(self, record: logging.LogRecord) -> str:
        return super().formatMessage(record).replace("\r", "").replace("\n", "\\n")

    def formatException(self, ei: ExceptionInfo) -> str:
        return textwrap.indent(super().formatException(ei), "    ")


def formatter() -> logging.Formatter:
    return OneLineFormatter(FORMAT, DATE_FORMAT)


def get(component: str) -> logging.Logger:
    return logging.getLogger(f"{ROOT}.{component}")


def level_number(level: str) -> int:
    name = str(level).upper()
    if name not in LEVELS:
        raise ValueError(f"unknown log level '{level}'")
    number = logging.getLevelNamesMapping()[name]
    return number


def add_handler(handler: logging.Handler) -> None:
    """Send the lines of all components to one more destination."""
    handler.setFormatter(formatter())
    handler.addFilter(_ComponentFilter())
    logging.getLogger(ROOT).addHandler(handler)


def setup(log_file: Path | None) -> None:
    """Open the log file. None: no log file.

    The file gets all lines. It rotates at 5 MB and keeps 5 old files.
    """
    root = logging.getLogger(ROOT)
    root.setLevel(logging.DEBUG)
    root.propagate = False
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    if log_file is not None:
        log_file = Path(log_file)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        add_handler(logging.handlers.RotatingFileHandler(
            log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"))
