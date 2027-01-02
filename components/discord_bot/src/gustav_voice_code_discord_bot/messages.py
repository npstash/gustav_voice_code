"""The texts of the bot as Discord messages."""
from __future__ import annotations

LIMIT = 2000                   # the most characters of a Discord message


def pack(lines: list[str], limit: int = LIMIT) -> list[str]:
    """Group lines into messages of up to ``limit`` characters. Cut a line that is too long."""
    out: list[str] = []
    current = ""
    for line in lines:
        while len(line) > limit:
            if current:
                out.append(current)
                current = ""
            out.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            out.append(current)
            current = line
        else:
            current = candidate
    if current:
        out.append(current)
    return out


__all__ = ["LIMIT", "pack"]
