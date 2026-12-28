"""The recordings of the conversations, for debugging.

A recording is one period with a voice connection of a conversation: from ``start`` to ``end``. Its folder
``<user ID>/<UTC yyyymmdd-HHMMSS>_<id>/`` holds the audio of each input (``0001.wav``…, 16 kHz mono PCM16)
and ``transcript.jsonl``: one JSON line for each input and each output, and one for the words of each speech
that ended. The folder is made at the first entry. Only the process user can read the files. ``cleanup`` deletes old recordings.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import time
import wave
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.outputs import Delivery, Output, OutputKind
from gustav_voice_code_voice_client.pcm import MODEL_RATE
from gustav_voice_code_voice_client.timing import SpokenWord

log = logs.get("watchdog")

CLEANUP_INTERVAL_S = 24 * 3600        # RECORDING_CLEANUP_INTERVAL
FOLDER_MODE = 0o700
FILE_MODE = 0o600
TRANSCRIPT = "transcript.jsonl"
SPEECH_TIMING = "speech_timing"       # the kind of the line with the words of a speech
_NAME = re.compile(r"^(\d{8}-\d{6})_[0-9a-f]+$")


class Recorder:
    """Write the entries of the current recording of one conversation.

    ``root`` is the folder of all recordings. ``enabled`` is read at the start of a recording. ``conversation`` is
    the key of the conversation.
    """

    def __init__(self, root: Path, user_id: str, enabled: Callable[[], bool], agent_session: Callable[[], str | None],
                 agent_chat: Callable[[], str | None], *, conversation: str,
                 clock: Callable[[], float] = time.time):
        self.root = root
        self.user_id = user_id
        self.conversation = conversation
        self._enabled = enabled
        self._agent_session = agent_session
        self._agent_chat = agent_chat
        self._clock = clock
        self._name: str | None = None
        self._active = False
        self._audio_count = 0

    @property
    def current(self) -> str | None:
        """The folder of the current recording in ``root``; None without a voice connection."""
        return f"{self.user_id}/{self._name}" if self._name is not None else None

    def start(self) -> None:
        """A new recording starts: the conversation got a voice connection."""
        stamp = datetime.fromtimestamp(self._clock(), UTC).strftime("%Y%m%d-%H%M%S")
        self._name = f"{stamp}_{secrets.token_hex(3)}"
        self._audio_count = 0
        self._active = self._enabled()

    def end(self) -> None:
        self._name = None

    # --- entries ------------------------------------------------------------------------

    def input(self, kind: str, text: str, language: str | None, *, audio: bytes | None = None,
              raw_text: str | None = None, models: Mapping[str, str] | None = None,
              context_terms: Sequence[str] | None = None) -> None:
        """An input: ``input`` (also a typed command) or ``discarded``.

        ``models``: the text of each model of the audio service for the utterance, by the name of the model.
        ``context_terms``: the context terms of the prompt of the utterance (REQ-022).
        """
        folder = self._folder()
        if folder is None:
            return
        entry: JsonObject = {"kind": kind, "text": text}
        if raw_text is not None:
            entry["raw_text"] = raw_text
        if models:
            entry["models"] = dict(models)
        if context_terms is not None:
            entry["context_terms"] = list(context_terms)
        entry["language"] = language
        if audio is not None:
            self._audio_count += 1
            name = f"{self._audio_count:04d}.wav"
            _write_wav(folder / name, audio)
            entry["audio"] = name
        self._write(folder, entry)

    def output(self, output: Output) -> None:
        """An output of the voice client: reply, notice, cue or message. A reply and a notice have their spoken
        text."""
        folder = self._folder()
        if folder is None:
            return
        entry: JsonObject = {"kind": output.kind.value, "text": output.text, "language": output.language}
        if output.spoken_text is not None:
            entry["spoken_text"] = output.spoken_text
        self._write(folder, entry)

    def speech(self, output: Output, words: Sequence[SpokenWord], complete: bool) -> None:
        """The speech of an output ended: the words that were spoken, with their times."""
        folder = self._folder()
        if folder is None:
            return
        self._write(folder, {"kind": SPEECH_TIMING, "text": output.speech_text, "language": output.language,
                             "spoken_words": [word.to_json() for word in words], "complete": complete})

    def _folder(self) -> Path | None:
        if self._name is None or not self._active:
            return None
        parent = self.root / self.user_id
        folder = parent / self._name
        if not folder.is_dir():
            self.root.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
            parent.mkdir(mode=FOLDER_MODE, exist_ok=True)
            folder.mkdir(mode=FOLDER_MODE, exist_ok=True)
            log.info("Recording of %s: %s", self.conversation, folder)
        return folder

    def _write(self, folder: Path, entry: JsonObject) -> None:
        line: JsonObject = {"time": datetime.fromtimestamp(self._clock(), UTC).isoformat(timespec="milliseconds"),
                            "conversation": self.conversation, **entry,
                            "agent_session": self._agent_session(), "agent_chat": self._agent_chat()}
        fd = os.open(folder / TRANSCRIPT, os.O_WRONLY | os.O_CREAT | os.O_APPEND, FILE_MODE)
        with os.fdopen(fd, "a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")


def _folders(root: Path) -> list[tuple[float, str, int]]:
    """The recordings below a folder: start time, path in the folder and size of each one, the oldest first. A
    recording is in the folder of its user, or directly in ``root``."""
    found: list[tuple[float, str, int]] = []
    if not root.is_dir():
        return found
    for folder in [*root.iterdir(), *root.glob("*/*")]:
        match = _NAME.match(folder.name)
        if match is None or not folder.is_dir():
            continue
        started = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=UTC).timestamp()
        size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
        found.append((started, str(folder.relative_to(root)), size))
    found.sort()
    return found


def delete_user(root: Path, user_id: str) -> None:
    """Delete the recordings of a user. Raise OSError when a file stays."""
    folder = root / user_id
    if folder.is_dir():
        shutil.rmtree(folder)
        log.info("Recording: deleted the recordings of the user %s", user_id)


def cleanup(root: Path, *, retention_days: float, storage_max_mb: float, current: Collection[str],
            legacy_root: Path | None = None, now: float | None = None) -> list[str]:
    """Delete the recordings older than RECORDING_RETENTION, then the oldest recordings while all
    recordings together are larger than RECORDING_STORAGE_MAX. Never a recording of ``current``: the
    current recordings of the conversations.

    ``legacy_root`` holds the folders of an earlier version: they are deleted only by their age.
    Return the paths of the deleted recordings in their root folder.
    """
    limit = (time.time() if now is None else now) - retention_days * 86400
    recordings = _folders(root=root)
    deleted: list[str] = []
    total = sum(size for _, _, size in recordings)
    max_bytes = storage_max_mb * 1024 * 1024
    for started, name, size in recordings:
        if name in current:
            continue
        if started < limit or total > max_bytes:
            shutil.rmtree(root / name, ignore_errors=True)
            total -= size
            deleted.append(name)
    if legacy_root is not None:
        for started, name, _ in _folders(root=legacy_root):
            if started < limit:
                shutil.rmtree(legacy_root / name, ignore_errors=True)
                deleted.append(name)
    if deleted:
        log.info("Recording: deleted %d old recordings", len(deleted))
    return deleted


class RecordingChannel:
    """The output channel ``recording``: it writes each output with a text into the transcript."""

    id = "recording"
    default_gap_s = 0.0

    def __init__(self, recorder: Recorder):
        self._recorder = recorder

    def accepts(self, output: Output) -> bool:
        # The pipeline records each input itself, with its audio.
        return output.kind not in (OutputKind.SOUND, OutputKind.INPUT) and bool(output.text.strip())

    async def prepare(self, output: Output) -> Delivery:
        self._recorder.output(output)          # at once: the time of the line is the time of the output

        async def nothing() -> None:
            pass
        return nothing


def _write_wav(path: Path, pcm16k: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(fd, "wb") as file, wave.open(file, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(MODEL_RATE)
        out.writeframes(pcm16k)
