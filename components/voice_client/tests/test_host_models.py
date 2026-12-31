"""The models of the machine: files that the voice client copies from a path."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import downloader, settings
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.plan import ModelPlan


def fetch(models: JsonObject, folder: Path) -> list[Path]:
    return list(asyncio.run(downloader.fetch_all(models=models, names=["m"], folder=folder)).values())


def test_a_model_is_copied_from_a_path_and_again_after_a_change(tmp_path: Path) -> None:
    source, folder = tmp_path / "voice.onnx", tmp_path / "models"
    source.write_bytes(b"first")
    models: JsonObject = {"m": {"files": [{"path": str(source)}]}}
    target = folder / "m" / "voice.onnx"
    assert fetch(models=models, folder=folder) == [target]
    assert target.read_bytes() == b"first"
    first = target.stat().st_mtime_ns
    fetch(models=models, folder=folder)
    assert target.stat().st_mtime_ns == first            # the same content: no new copy
    source.write_bytes(b"other")                         # the same size, other content
    fetch(models=models, folder=folder)
    assert target.read_bytes() == b"other"
    assert not target.with_name("voice.onnx.download").exists()


def test_without_the_source_only_a_completed_copy_is_used(tmp_path: Path) -> None:
    source, folder = tmp_path / "voice.onnx", tmp_path / "models"
    models: JsonObject = {"m": {"files": [{"path": str(source)}]}}
    with pytest.raises(downloader.DownloadError, match="no completed copy"):
        fetch(models=models, folder=folder)
    source.write_bytes(b"voice")
    fetch(models=models, folder=folder)
    source.unlink()
    target = folder / "m" / "voice.onnx"
    assert fetch(models=models, folder=folder) == [target]
    target.write_bytes(b"cut")
    with pytest.raises(downloader.DownloadError, match="no completed copy"):
        fetch(models=models, folder=folder)


def test_a_source_with_a_wrong_sha256_is_not_copied(tmp_path: Path) -> None:
    source, folder = tmp_path / "voice.onnx", tmp_path / "models"
    source.write_bytes(b"voice")
    models: JsonObject = {"m": {"files": [{"path": str(source), "sha256": "0" * 64}]}}
    with pytest.raises(downloader.DownloadError, match="wrong SHA-256"):
        fetch(models=models, folder=folder)
    assert not (folder / "m" / "voice.onnx").exists()


def test_the_local_file_gives_a_voice_of_the_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host_languages = tmp_path / "languages.yaml"
    host_languages.write_text("voices:\n  pl: [piper_pl_example, piper_pl_mc_speech_medium, piper_pl_gosia_medium]\n"
                              "voice_pairs:\n  pl:\n    pairs:\n      pl-1: {voices: {pl: piper_pl_example}}\n", encoding="utf-8")
    monkeypatch.setattr(settings, "LANGUAGES_FILE", host_languages)
    local = tmp_path / "voice_client.yaml"

    def load(text: str) -> cfg.ConfigFile:
        local.write_text(text, encoding="utf-8")
        return settings.load(path=settings.CONFIG_FILE, local_path=local)

    conf = load(text="host_models:\n  piper_pl_example:\n    files:\n      - path: /voices/example.onnx\n"
                     "      - path: /voices/example.onnx.json\n")
    assert conf.unknown_keys == []
    plan = ModelPlan(conf_get=conf.get, models_dir=tmp_path / "models", languages=settings.load_languages())
    assert "piper_pl_example" in plan.names() and "piper_pl_example" in plan.used_voices()
    assert plan.file(name="piper_pl_example", suffix=".onnx") == (
        tmp_path / "models" / "piper_pl_example" / "example.onnx")
    with pytest.raises(cfg.ConfigError, match="piper_pl_example"):
        load(text="{}\n")
    with pytest.raises(cfg.ConfigError, match="not absolute"):
        load(text="host_models:\n  piper_pl_example:\n    files:\n      - path: voices/example.onnx\n")
    with pytest.raises(cfg.ConfigError, match="silero_vad"):
        load(text="host_models:\n  silero_vad:\n    files:\n      - path: /voices/example.onnx\n")
