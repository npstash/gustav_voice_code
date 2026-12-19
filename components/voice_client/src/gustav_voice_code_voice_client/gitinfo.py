"""Facts about the clone and the process, for the status outputs."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

_START = time.monotonic()
COMMIT_SUBJECT_MAX = 80


def uptime_s() -> int:
    return int(time.monotonic() - _START)


def git_commit(folder: Path) -> str:
    """The 12-character ID of the checked-out commit, or 'unknown'.

    In a Docker image there is no git data: the build gives the commit in GUSTAV_VOICE_CODE_COMMIT.
    """
    from_image = os.environ.get("GUSTAV_VOICE_CODE_COMMIT", "").strip()
    if from_image:
        return from_image[:12]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"], cwd=folder,
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else "unknown"


def version(folder: Path) -> str:
    """The commit ID, the commit date and the commit subject, for the start line.

    In a Docker image the build gives the date and the subject in GUSTAV_VOICE_CODE_COMMIT_DATE and
    GUSTAV_VOICE_CODE_COMMIT_SUBJECT. The subject has a maximum of COMMIT_SUBJECT_MAX characters.
    """
    commit = git_commit(folder)
    date = os.environ.get("GUSTAV_VOICE_CODE_COMMIT_DATE", "").strip()
    subject = os.environ.get("GUSTAV_VOICE_CODE_COMMIT_SUBJECT", "").strip()
    if not date:
        try:
            result = subprocess.run(
                ["git", "log", "-1", "--format=%cI%n%s"], cwd=folder,
                capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is not None and result.returncode == 0:
            date, _, subject = result.stdout.strip().partition("\n")
    return " ".join(part for part in (commit, date or "unknown", subject[:COMMIT_SUBJECT_MAX]) if part)


def free_memory_mb() -> int | None:
    """Available physical memory in MB (Linux), or None if it is not known."""
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        return None
    return None
