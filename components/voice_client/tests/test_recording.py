"""CI tests of the recordings of the conversations."""
import asyncio
import json
import re
import stat
import wave
from pathlib import Path

from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.outputs import Output, OutputKind
from gustav_voice_code_voice_client.recording import Recorder, RecordingChannel, cleanup, delete_user
from gustav_voice_code_voice_client.speech_filters import DEFAULT_NAMES, FilterContext, SpeechFilters
from gustav_voice_code_voice_client.timing import SpokenWord

NOW = 1_796_000_000.0           # 2026-11-30 UTC
DAY = 86400.0
AUDIO = b"\x01\x00" * 16000      # 1 s at 16 kHz


class Settings:
    def __init__(self) -> None:
        self.enabled = True
        self.retention_days = 30.0
        self.storage_max_mb = 500.0
        self.now = NOW


KEY = "discord/user-1"          # the key of the conversation of the recorder


def recorder(root: Path, values: Settings, conversation: str = KEY) -> Recorder:
    return Recorder(root, conversation.rsplit("/", 1)[1], lambda: values.enabled, lambda: "session-1", lambda: "chat-1", conversation=conversation,
                    clock=lambda: values.now)


def clean(root: Path, values: Settings, *recorders: Recorder, legacy_root: Path | None = None) -> list[str]:
    """The cleanup of the shared part: it knows the current recording of each conversation."""
    return cleanup(root=root, retention_days=values.retention_days, storage_max_mb=values.storage_max_mb,
                   current={rec.current for rec in recorders if rec.current is not None}, legacy_root=legacy_root,
                   now=values.now)


def lines(folder: Path) -> list[JsonObject]:
    return [json.loads(line) for line in (folder / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]


def test_a_recording_holds_the_audio_and_the_transcript_for_the_process_user_only(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "recordings", values)
    rec.start()
    rec.input("input", "git push", "en", audio=AUDIO, raw_text="git push, do it")
    rec.input("discarded", "", "en", audio=AUDIO, raw_text="delete it")
    rec.input("input", "typed text", None)
    rec.output(Output(OutputKind.REPLY, "Pushed.", "en"))
    assert rec.current is not None and re.fullmatch(r"user-1/20261130-\d{6}_[0-9a-f]{6}", rec.current)
    folder = tmp_path / "recordings" / rec.current
    assert sorted(p.name for p in folder.iterdir()) == ["0001.wav", "0002.wav", "transcript.jsonl"]
    with wave.open(str(folder / "0001.wav"), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getnframes()) == (16000, 1, 2, 16000)
    entries = lines(folder)
    assert [e["kind"] for e in entries] == ["input", "discarded", "input", "reply"]
    assert entries[0] == {"time": entries[0]["time"], "conversation": KEY, "kind": "input", "text": "git push",
                          "raw_text": "git push, do it",
                          "language": "en", "audio": "0001.wav", "agent_session": "session-1",
                          "agent_chat": "chat-1"}
    assert "audio" not in entries[2] and "raw_text" not in entries[2]
    assert entries[3]["text"] == "Pushed." and str(entries[3]["time"]).startswith("2026-11-30T")
    assert stat.S_IMODE(folder.stat().st_mode) & 0o077 == 0
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())


def test_nothing_is_recorded_without_a_connection_or_when_the_recording_is_off(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "recordings", values)
    rec.input("input", "no connection", "en", audio=AUDIO)
    assert not (tmp_path / "recordings").exists()
    values.enabled = False
    rec.start()
    rec.input("input", "off", "en", audio=AUDIO)
    assert not (tmp_path / "recordings").exists()
    values.enabled = True                                   # applies from the next voice connection
    rec.input("input", "still off", "en", audio=AUDIO)
    assert not (tmp_path / "recordings").exists()
    rec.start()
    rec.input("input", "on", "en", audio=AUDIO)
    values.enabled = False                                  # the open recording goes on
    rec.input("input", "still on", "en", audio=AUDIO)
    assert rec.current is not None
    assert [e["text"] for e in lines(tmp_path / "recordings" / rec.current)] == ["on", "still on"]
    rec.end()
    rec.input("input", "after the end", "en")
    assert len(list((tmp_path / "recordings" / "user-1").iterdir())) == 1


def make_recording(root: Path, name: str, size: int) -> None:
    (root / name).mkdir(parents=True)
    (root / name / "0001.wav").write_bytes(b"\x00" * size)


def test_cleanup_deletes_old_recordings_then_the_oldest_above_the_size_and_never_a_current_one(tmp_path: Path) -> None:
    root = tmp_path / "recordings"
    values = Settings()
    values.storage_max_mb = 1.2
    mb = 1024 * 1024
    make_recording(root, "20261020-100000_aaaaaa", 10)          # 41 days old: deleted by the age
    make_recording(root, "user-2/20261125-100000_bbbbbb", mb // 2)     # deleted by the size
    make_recording(root, "user-1/20261128-100000_cccccc", mb // 2)
    (root / "notes").mkdir()                                    # not a recording folder: kept
    rec = recorder(root, values)
    rec.start()
    rec.input("input", "now", "en", audio=b"\x00" * (mb // 2))
    current = rec.current
    assert clean(root, values, rec) == ["20261020-100000_aaaaaa", "user-2/20261125-100000_bbbbbb"]
    assert sorted(p.name for p in root.iterdir()) == ["notes", "user-1", "user-2"]
    assert sorted(f"user-1/{p.name}" for p in (root / "user-1").iterdir()) == ["user-1/20261128-100000_cccccc", current]
    values.storage_max_mb = 0.1                                 # a current recording is never deleted
    assert clean(root, values, rec) == ["user-1/20261128-100000_cccccc"]
    assert (root / str(current)).is_dir()
    values.now = NOW + 40 * DAY
    rec.end()
    assert clean(root, values, rec) == [str(current)]


def test_cleanup_keeps_the_current_recording_of_each_conversation(tmp_path: Path) -> None:
    root = tmp_path / "recordings"
    values = Settings()
    values.storage_max_mb = 0.001                               # each recording is above the size
    first, second = recorder(root, values), recorder(root, values, conversation="livekit/user-2")
    for rec in (first, second):
        rec.start()
        rec.input("input", "now", "en", audio=AUDIO)
    assert first.current != second.current
    assert clean(root, values, first, second) == []
    assert [lines(root / str(rec.current))[0]["conversation"] for rec in (first, second)] == [KEY, "livekit/user-2"]
    second.end()                                                # the connection of one conversation ended
    assert len(clean(root, values, first, second)) == 1 and (root / str(first.current)).is_dir()


def test_cleanup_deletes_a_folder_of_an_earlier_version_only_by_its_age(tmp_path: Path) -> None:
    root, legacy = tmp_path / "recordings", tmp_path / "sessions"
    values = Settings()
    values.storage_max_mb = 0.001
    make_recording(legacy, "20261020-100000_aaaaaa", 10)        # 41 days old: deleted
    make_recording(legacy, "20261128-100000_bbbbbb", 4096)      # above the size, not old: kept
    assert clean(root, values, legacy_root=legacy) == ["20261020-100000_aaaaaa"]
    assert [p.name for p in legacy.iterdir()] == ["20261128-100000_bbbbbb"]


def test_the_recordings_of_a_deleted_user_go(tmp_path: Path) -> None:
    root = tmp_path / "recordings"
    make_recording(root, "user-1/20261128-100000_aaaaaa", 10)
    make_recording(root, "user-2/20261128-100000_bbbbbb", 10)
    delete_user(root=root, user_id="user-1")
    delete_user(root=root, user_id="user-1")                    # a second try finds nothing
    assert [p.name for p in root.iterdir()] == ["user-2"]


def test_the_channel_recording_writes_each_output_with_a_text(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "recordings", values)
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
    assert rec.current is not None
    assert [(e["kind"], e["language"]) for e in lines(tmp_path / "recordings" / rec.current)] == [
        ("message", "pl"), ("cue", "pl"), ("notice", "pl")]


def test_the_transcript_has_the_spoken_text_of_a_reply_and_the_words_of_its_speech(tmp_path: Path) -> None:
    values = Settings()
    rec = recorder(tmp_path / "recordings", values)
    rec.start()
    spoken = SpeechFilters.of(DEFAULT_NAMES).apply(text="See `src/main.py` (now).",
                                                   context=FilterContext(language="en", code_omitted="code omitted"))
    output = Output(OutputKind.REPLY, "See `src/main.py` (now).", "en", spoken=spoken)
    rec.output(output)
    rec.output(Output(OutputKind.CUE, "editing a.py", "en"))
    words = [SpokenWord(start=0, end=3, text_start=0, text_end=3, start_ms=0, end_ms=200),
             SpokenWord(start=4, end=8, text_start=5, text_end=16, start_ms=250, end_ms=700)]
    rec.speech(output=output, words=words, complete=False)
    assert rec.current is not None
    reply, cue, speech = lines(tmp_path / "recordings" / rec.current)
    assert (reply["kind"], reply["text"], reply["spoken_text"]) == ("reply", "See `src/main.py` (now).", "See main.")
    assert "spoken_text" not in cue
    assert speech == {"time": speech["time"], "conversation": KEY, "kind": "speech_timing", "text": "See main.",
                      "language": "en", "complete": False, "agent_session": "session-1", "agent_chat": "chat-1",
                      "spoken_words": [{"start": 0, "end": 3, "text_start": 0, "text_end": 3, "start_ms": 0,
                                        "end_ms": 200},
                                       {"start": 4, "end": 8, "text_start": 5, "text_end": 16, "start_ms": 250,
                                        "end_ms": 700}]}
