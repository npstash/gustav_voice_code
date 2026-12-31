"""CI tests of the configuration of voice_client."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import settings
from gustav_voice_code_voice_client.jsontypes import JsonValue


def test_the_agent_client_loads_no_discord_and_no_audio_library() -> None:
    code = ("import sys, gustav_voice_code_voice_client.agent_client\n"
            "bad = [m for m in ('discord', 'numpy', 'soxr', 'onnxruntime', 'openvino', 'openvino_genai', 'piper')"
            " if m in sys.modules]\n"
            "print(bad)\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


@pytest.mark.parametrize("own_folders", [False, True], ids=["default", "xdg"])
def test_the_files_are_in_the_xdg_folders_of_the_process_user(tmp_path: Path, own_folders: bool) -> None:
    names = ("LOCAL_CONFIG", "LANGUAGES_FILE", "RECORDINGS_DIR", "LEGACY_RECORDINGS_DIR", "MODELS_DIR")
    folders = {"XDG_CONFIG_HOME": tmp_path / "c", "XDG_STATE_HOME": tmp_path / "s", "XDG_CACHE_HOME": tmp_path / "k"}
    environment = {name: value for name, value in os.environ.items() if name not in folders}
    environment["HOME"] = str(tmp_path)
    if own_folders:
        environment.update({name: str(folder) for name, folder in folders.items()})
        config, state, cache = folders.values()
    else:
        config, state, cache = tmp_path / ".config", tmp_path / ".local" / "state", tmp_path / ".cache"
    code = ("from gustav_voice_code_voice_client import settings\n"
            f"for name in {names!r}:\n"
            "    print(getattr(settings, name))\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, env=environment)
    app = "gustav_voice_code"
    assert [Path(line) for line in result.stdout.splitlines()] == [
        config / app / "voice_client.yaml",
        config / app / "languages.yaml",
        state / app / "recordings",
        state / app / "sessions",
        cache / app / "models",
    ]


def test_committed_configuration_loads() -> None:
    conf = settings.load(local_path=None)
    assert conf.get_str("server.url") == "http://gustav_agent_broker:38443"
    assert conf.get_str("transcription.service_url") == "http://gustav_audio_service:38445"
    assert conf.get_str("server.client_id") == "voice_code"
    agents = settings.agent_settings(conf.get_str, conf.get)
    assert conf.get_str("agents.default") == "claude"
    assert agents.model_of("claude") == "default"
    assert agents.kits == ("https://github.com/npstash/maya-agent-kit",)
    assert agents.instructions.startswith("Rules for voice mode. Apply them to each reply to a command marked [Voice mode].")
    assert "- Use a list for 3 or more items, steps or facts." in agents.instructions
    assert agents.instructions.endswith("Continue with the next step.")
    assert "- maya-agent-kit: https://github.com/npstash/maya-agent-kit\n" in agents.kit_command
    assert agents.kit_command.startswith("Agent kits.") and ".agent_kits/<name>" in agents.kit_command
    assert "setup.sh skills --workspace <workspace folder>" in agents.kit_command
    assert settings.applies_at_restart("agents.kit_command")
    assert "discord" not in {key.split(".")[0] for key, _ in conf.items()}


def test_agent_settings_of_each_agent(tmp_path: Path) -> None:
    local = tmp_path / "voice_client.yaml"
    local.write_text("agents:\n  models: {opencode: cloudflare/x}\n",
                     encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    agents = settings.agent_settings(conf.get_str, conf.get)
    assert agents.model_of("opencode") == "cloudflare/x"
    assert agents.model_of("claude") == "default"
    local.write_text("agents:\n  models: {opencode: ''}\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="agents.models"):
        settings.load(settings.CONFIG_FILE, local)


def test_kit_command_from_the_local_file(tmp_path: Path) -> None:
    local = tmp_path / "voice_client.yaml"
    local.write_text("agents:\n  kit_command: \"Use {kits} now.\"\n  kits: [https://example.com/a.git, "
                     "https://example.com/b]\n", encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    agents = settings.agent_settings(conf.get_str, conf.get)
    assert agents.kit_command == "Use - a: https://example.com/a.git\n- b: https://example.com/b now."
    local.write_text("agents:\n  kit_command: \" \"\n", encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    assert settings.agent_settings(conf.get_str, conf.get).kit_command == ""
    local.write_text("agents:\n  kits: []\n", encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    assert settings.agent_settings(conf.get_str, conf.get).kit_command == ""
    local.write_text("agents:\n  kit_command: [a]\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="agents.kit_command"):
        settings.load(settings.CONFIG_FILE, local)


def test_configuration_checks(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "model: silero_vad ", "model: nothing "), encoding="utf-8")
    with pytest.raises(cfg.ConfigError):
        settings.load(path, None)
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "vad_threshold: 0.3", "vad_threshold: 0.95"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError):
        settings.load(path, None)
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "    revision: 5041a7a49ae5b3a0f30e6837769eb03fdbb231bd\n", "", 1), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="no revision"):
        settings.load(path, None)
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "service_url: http://gustav_audio_service:38445", "service_url: gustav_audio_service:38445"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="transcription.service_url"):
        settings.load(path, None)


def test_the_counts_of_the_filters_must_be_integers(tmp_path: Path) -> None:
    keys = ("agree_below_ms", "repeat_max", "repeat_group_max", "prompt_echo_terms")
    for key in keys:
        with pytest.raises(cfg.ConfigError, match="integer"):
            settings.VALIDATORS[f"transcription.{key}"](2.5)
        settings.VALIDATORS[f"transcription.{key}"](3)
    with pytest.raises(cfg.ConfigError, match="2 or more"):
        settings.VALIDATORS["transcription.repeat_max"](1)
    path = tmp_path / "config.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "repeat_max: 4", "repeat_max: 2.5"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="transcription.repeat_max"):
        settings.load(path, None)


def test_a_key_of_another_component_in_the_file_of_voice_client_is_not_used(tmp_path: Path) -> None:
    local = tmp_path / "voice_client.yaml"
    local.write_text("segmenter:\n  typed_mode: voice\n  guard_enabled: true\nweb:\n  port: 1\n"
                     "logging:\n  levels:\n    watchdog: DEBUG\nhistory:\n  load: 3\n", encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    assert conf.unknown_keys == ["segmenter.typed_mode", "segmenter.guard_enabled", "web.port",
                                 "logging.levels.watchdog", "history.load"]
    assert conf.get("segmenter.typed_mode", None) is None and conf.get("web.port", None) is None
    local.write_text("vad:\n  model: nothing\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match=f"^{local}: the model 'nothing'"):  # the error names the local file
        settings.load(settings.CONFIG_FILE, local)


def test_the_configuration_of_voice_client_checks_a_change_and_writes_only_its_own_file(tmp_path: Path) -> None:
    local = tmp_path / "voice_client.yaml"
    component = settings.config(local_path=local)
    assert (component.name, component.conf.local_path) == ("voice_client", local)
    changed = component.copy()
    changed.set("history.retention_days", 5, save=False)
    assert component.conf.get("history.retention_days") == 30 and not local.exists()       # only the copy changed
    component.take(changed)
    assert component.conf.get("history.retention_days") == 5 and "retention_days: 5" in local.read_text(encoding="utf-8")
    assert [path.name for path in tmp_path.iterdir()] == ["voice_client.yaml"]
    wrong = component.copy()
    wrong.data["vad"]["model"] = "nothing"
    with pytest.raises(cfg.ConfigError, match="nothing"):
        component.take(wrong)
    assert component.conf.get("vad.model") == "silero_vad"
    other = settings.config(local_path=tmp_path / "other.yaml")
    with pytest.raises(cfg.ConfigError, match="not the one of voice_client"):
        component.take(other.copy())


def test_the_speech_noise_is_a_number_from_0_to_1_and_applies_after_a_restart(tmp_path: Path) -> None:
    assert settings.load(settings.CONFIG_FILE, None).get("feedback.speech_noise_w") == 0.333
    assert settings.applies_at_restart("feedback.speech_noise_w")
    for value in (0, 0.5, 1):
        settings.VALIDATORS["feedback.speech_noise_w"](value)
    for wrong in (-0.1, 1.5, "low"):
        with pytest.raises(cfg.ConfigError):
            settings.VALIDATORS["feedback.speech_noise_w"](wrong)
    path = tmp_path / "config.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "speech_noise_w: 0.333", "speech_noise_w: 2"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="feedback.speech_noise_w"):
        settings.load(path, None)


def test_keys_that_apply_at_once_and_after_a_restart() -> None:
    assert settings.applies_at_restart("server.reconnect_s")
    assert not settings.applies_at_restart("history.retention_days")


def test_local_values_of_the_machine(tmp_path: Path) -> None:
    """local values replace the defaults; the console writes only the local file."""
    local = tmp_path / "voice_client.yaml"
    local.write_text("server:\n  reconnect_s: 9\nold_section:\n  enabled: true\n", encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    assert conf.get("server.reconnect_s") == 9 and conf.unknown_keys == ["old_section.enabled"]
    conf.set("history.retention_days", 10)
    assert "history:" in local.read_text(encoding="utf-8")
    conf.set("server.reconnect_s", 7)
    assert conf.reset("server.reconnect_s") == 5 == conf.get("server.reconnect_s")       # back to the default
    assert "server:" not in local.read_text(encoding="utf-8") and "history:" in local.read_text(encoding="utf-8")
    assert "old_section:" in local.read_text(encoding="utf-8")
    assert conf.reset("server.reconnect_s") == 5                                         # it has no local value


def test_a_mapping_without_a_default_entry_is_one_value(tmp_path: Path) -> None:
    local = tmp_path / "voice_client.yaml"
    conf = settings.load(settings.CONFIG_FILE, local)
    assert ("agents.models", {}) in conf.default_items() and conf.default("agents.models") == {}
    conf.set("agents.models", {"opencode": "x", "claude": "y"})
    again = settings.load(settings.CONFIG_FILE, local)
    assert again.get("agents.models") == {"opencode": "x", "claude": "y"}
    assert ("agents.models", {}) in again.default_items()
    again.reset("agents.models")
    assert settings.load(settings.CONFIG_FILE, local).get("agents.models") == {}


@pytest.mark.parametrize(("key", "wrong", "right"), [
    ("debug.recording.users", ["Not A Name"], ["owner"]),
    ("accounts.password_character_types", ["vowel"], ["digit", "symbol"]),
    ("accounts.password_min", 0, 8),
    ("accounts.password_refuse_username", "yes", False)])
def test_the_values_of_the_users_are_checked(key: str, wrong: JsonValue, right: JsonValue) -> None:
    with pytest.raises(cfg.ConfigError):
        settings.VALIDATORS[key](wrong)
    settings.VALIDATORS[key](right)
