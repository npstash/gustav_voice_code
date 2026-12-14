"""CI tests of the recording of the voice sessions (REQ-155 to REQ-158)."""
import asyncio
import json
import re
import stat
import wave
from pathlib import Path

from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.outputs import Output, OutputKind
from gustaw_voice_code_voice_client.recording import RecordingChannel, SessionRecorder

NOW = 1_796_000_000.0           # 2026-11-30 UTC
DAY = 86400.0
AUDIO = b"\x01\x00" * 16000      # 1 s at 16 kHz


class Settings:
    def __init__(self) -> None:
        self.enabled = True
        self.retention_days = 30.0
        self.storage_max_mb = 500.0
        self.now = NOW


def recorder(root: Path, values: Settings) -> SessionRecorder:
    return SessionRecorder(root, lambda: values.enabled, lambda: values.retention_days,
                           lambda: values.storage_max_mb, lambda: "session-1", agent_chat=lambda: "chat-1",
                           clock=lambda: values.now)


def lines(folder: Path) -> list[JsonObject]:
    return [json.loads(line) for line in (folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]


def test_a_session_writes_the_audio_and_the_transcript_for_the_process_user_only(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "sessions", values)
    rec.start()
    rec.input("input", "git push", "en", audio=AUDIO, raw_text="git push, do it")
    rec.input("discarded", "", "en", audio=AUDIO, raw_text="delete it")
    rec.input("input", "typed text", None)
    rec.output(Output(OutputKind.REPLY, "Pushed.", "en"))
    assert rec.session is not None and re.fullmatch(r"20261130-\d{6}_[0-9a-f]{6}", rec.session)
    folder = tmp_path / "sessions" / rec.session
    assert sorted(p.name for p in folder.iterdir()) == ["0001.wav", "0002.wav", "transcript.jsonl"]
    with wave.open(str(folder / "0001.wav"), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getnframes()) == (16000, 1, 2, 16000)
    entries = lines(folder)
    assert [e["kind"] for e in entries] == ["input", "discarded", "input", "reply"]
    assert entries[0] == {"time": entries[0]["time"], "kind": "input", "text": "git push", "raw_text": "git push, do it",
                          "language": "en", "audio": "0001.wav", "agent_session": "session-1",
                          "agent_chat": "chat-1"}
    assert "audio" not in entries[2] and "raw_text" not in entries[2]
    assert entries[3]["text"] == "Pushed." and str(entries[3]["time"]).startswith("2026-11-30T")
    assert stat.S_IMODE(folder.stat().st_mode) & 0o077 == 0
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())


def test_nothing_is_recorded_outside_a_session_or_when_the_recording_is_off(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "sessions", values)
    rec.input("input", "no session", "en", audio=AUDIO)
    assert not (tmp_path / "sessions").exists()
    values.enabled = False
    rec.start()
    rec.input("input", "off", "en", audio=AUDIO)
    assert not (tmp_path / "sessions").exists()
    values.enabled = True                                   # applies at once, in the same session
    rec.input("input", "on", "en", audio=AUDIO)
    assert rec.session is not None
    assert [e["text"] for e in lines(tmp_path / "sessions" / rec.session)] == ["on"]
    rec.end()
    rec.input("input", "after the end", "en")
    assert len(list((tmp_path / "sessions").iterdir())) == 1


def make_session(root: Path, name: str, size: int) -> None:
    (root / name).mkdir(parents=True)
    (root / name / "0001.wav").write_bytes(b"\x00" * size)


def test_cleanup_deletes_old_sessions_then_the_oldest_above_the_size_and_never_the_current(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    values = Settings()
    values.storage_max_mb = 1.2
    mb = 1024 * 1024
    make_session(root, "20261020-100000_aaaaaa", 10)          # 41 days old: deleted by the age
    make_session(root, "20261125-100000_bbbbbb", mb // 2)     # deleted by the size
    make_session(root, "20261128-100000_cccccc", mb // 2)
    (root / "notes").mkdir()                                  # not a session folder: kept
    rec = recorder(root, values)
    rec.start()
    rec.input("input", "now", "en", audio=b"\x00" * (mb // 2))
    current = rec.session
    assert rec.cleanup() == ["20261020-100000_aaaaaa", "20261125-100000_bbbbbb"]
    assert sorted(p.name for p in root.iterdir()) == sorted(["20261128-100000_cccccc", "notes", str(current)])
    values.storage_max_mb = 0.1                               # the current session is never deleted
    assert rec.cleanup() == ["20261128-100000_cccccc"]
    assert (root / str(current)).is_dir()
    values.now = NOW + 40 * DAY
    rec.end()
    assert rec.cleanup() == [str(current)]


def test_the_channel_recording_writes_each_output_with_a_text(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "sessions", values)
    channel = RecordingChannel(rec)
    assert not channel.accepts(Output(OutputKind.SOUND))
    assert not channel.accepts(Output(OutputKind.MESSAGE, "  "))
    rec.start()

    async def deliver() -> None:
        for kind in (OutputKind.MESSAGE, OutputKind.CUE, OutputKind.NOTICE):
            output = Output(kind, f"a {kind.value}", "pl")
            assert channel.accepts(output)
            await (await channel.prepare(output))()
    asyncio.run(deliver())
    assert rec.session is not None
    assert [(e["kind"], e["language"]) for e in lines(tmp_path / "sessions" / rec.session)] == [
        ("message", "pl"), ("cue", "pl"), ("notice", "pl")]
