"""CI tests of the configuration of voice_client."""
import subprocess
import sys
from pathlib import Path

import pytest

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import settings


def test_cli_loads_no_discord_and_no_audio_library() -> None:
    code = ("import sys, gustaw_voice_code_voice_client.cli, gustaw_voice_code_voice_client.agent_client\n"
            "bad = [m for m in ('discord', 'numpy', 'soxr', 'onnxruntime', 'openvino', 'openvino_genai', 'piper')"
            " if m in sys.modules]\n"
            "print(bad)\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


def test_committed_configuration_loads() -> None:
    conf = settings.load(local_path=None)
    assert conf.get_str("server.url") == "https://localhost:38443"
    assert conf.get_str("server.client_id") == "voice_code"
    assert conf.get_str("server.ca_file") == ""
    with pytest.raises(cfg.ConfigError, match="server.ca_file is empty"):
        settings.ca_file(conf.get_str("server.ca_file"))
    agents = settings.agent_settings(conf.get_str, conf.get)
    assert conf.get_str("agents.default") == "claude"
    assert (agents.workspace_of("claude"), agents.model_of("claude")) == ("voice_code_workspace", "default")
    assert agents.kits == ("https://github.com/npstash/maya-agent-kit",)
    assert agents.instructions.startswith("Commands marked [Voice mode] were spoken")
    assert agents.instructions.endswith("The reply will be spoken.")
    assert "- maya-agent-kit: https://github.com/npstash/maya-agent-kit\n" in agents.kit_command
    assert agents.kit_command.startswith("Agent kits.") and ".agent_kits/<name>" in agents.kit_command
    assert "setup.sh skills --workspace <workspace folder>" in agents.kit_command
    assert settings.applies_at_restart("agents.kit_command")
    assert "discord" not in {key.split(".")[0] for key, _ in conf.items()}


def test_agent_settings_of_each_agent(tmp_path: Path) -> None:
    local = tmp_path / "local.yaml"
    local.write_text("agents:\n  workspaces: {opencode: other}\n  models: {opencode: cloudflare/x}\n",
                     encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    agents = settings.agent_settings(conf.get_str, conf.get)
    assert (agents.workspace_of("opencode"), agents.model_of("opencode")) == ("other", "cloudflare/x")
    assert (agents.workspace_of("claude"), agents.model_of("claude")) == ("voice_code_workspace", "default")
    local.write_text("agents:\n  models: {opencode: ''}\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="agents.models"):
        settings.load(settings.CONFIG_FILE, local)


def test_kit_command_from_the_local_file(tmp_path: Path) -> None:
    local = tmp_path / "local.yaml"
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
        "service_url: http://127.0.0.1:38445", "service_url: 127.0.0.1:38445"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="transcription.service_url"):
        settings.load(path, None)
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "      method: phonemes", "      method: espeak"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="feedback.multilingual.pl.method"):
        settings.load(path, None)
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8").replace(
        "        pl: piper_pl_mc_speech_medium\n", "        pl: piper_en_us_amy_medium\n"), encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="is not in feedback.voices.pl"):
        settings.load(path, None)


def test_multilingual_methods_of_the_committed_configuration() -> None:
    conf = settings.load(local_path=None)
    assert (conf.get("feedback.multilingual.pl.method"), conf.get("feedback.multilingual.en.method")) == (
        "phonemes", "split")
    assert not settings.applies_at_restart("feedback.multilingual.pl.method")
    assert settings.applies_at_restart("feedback.multilingual.pl.voices.en")
    assert settings.applies_at_restart("feedback.voices.en")


def test_keys_that_apply_at_once_and_after_a_restart() -> None:
    assert settings.applies_at_restart("server.reconnect_s")
    assert settings.applies_at_restart("history.load")
    assert not settings.applies_at_restart("history.retention_days")


def test_local_values_of_the_machine(tmp_path: Path) -> None:
    """local values replace the defaults; menus write only the local file."""
    local = tmp_path / "local.yaml"
    local.write_text("server:\n  reconnect_s: 9\nold_section:\n  enabled: true\n", encoding="utf-8")
    conf = settings.load(settings.CONFIG_FILE, local)
    assert conf.get("server.reconnect_s") == 9 and conf.unknown_keys == ["old_section.enabled"]
    conf.set("guard.enabled", True)
    assert "guard:" in local.read_text(encoding="utf-8")
