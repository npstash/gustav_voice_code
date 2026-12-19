"""Tests of the start of the process: the configuration of all components and the front ends."""
import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from gustav_agent_broker_client.testing import make_tls_files
from maya_auth import CredentialStore
from secrets_rig import CREDENTIALS
from voice_rig import FakeTranscriber, FakeVad, FakeVoices, fake_engines, point_settings_at

from gustav_voice_code_process import settings, start
from gustav_voice_code_voice_client import cli, logs
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_discord_bot import settings as discord_settings
from gustav_voice_code_voice_client.config import ConfigError, ConfigFile


class FakeFrontEnd:
    """A front end of the test: it runs until ``end`` gives its exit code, or until it stops."""

    def __init__(self, name: str, events: list[str]):
        self.name = name
        self.events = events
        self.end: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def run(self) -> int:
        self.events.append(f"{self.name} runs")
        try:
            return await self.end
        finally:
            self.events.append(f"{self.name} ended")

    async def stop(self) -> None:
        self.events.append(f"{self.name} stops")
        if not self.end.done():
            self.end.set_result(0)


def local_file(tmp_path: Path, text: str) -> Path:
    local = tmp_path / "local.yaml"
    local.write_text(text, encoding="utf-8")
    return local


def test_the_default_files_of_all_components_and_one_local_file(tmp_path: Path) -> None:
    conf = settings.load(local_path=local_file(tmp_path, "discord:\n  typed_mode: voice\nguard:\n  enabled: true\n"))
    assert conf.get("frontends.discord") is True
    assert conf.get("discord.typed_mode") == "voice" and conf.get("guard.enabled") is True
    assert conf.get("server.client_id") == "voice_code" and conf.get("watchdog.heartbeat_s") == 60
    assert conf.get("frontends.livekit") is False and conf.get("login.port") == 38447
    assert [front.name for front in settings.enabled(conf=conf)] == ["discord"]
    assert settings.applies_at_restart("livekit.rejoin_s") and settings.applies_at_restart("login.listen")
    assert settings.applies_at_restart("frontends.discord") and settings.applies_at_restart("discord.guild_id")
    assert not settings.applies_at_restart("guard.enabled") and not settings.applies_at_restart("watchdog.heartbeat_s")
    assert settings.applies_at_restart("server.url")
    with pytest.raises(ConfigError, match="give true or false"):
        settings.load(local_path=local_file(tmp_path, "frontends:\n  discord: 'yes'\n"))


def test_the_start_needs_a_front_end_and_the_discord_user(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="discord.user is empty"):
        settings.load_for_start(local_path=local_file(tmp_path, "guard:\n  enabled: true\n"))
    with pytest.raises(ConfigError, match="discord.user"):
        settings.load_for_start(local_path=local_file(tmp_path, "discord:\n  user: 'Not A User'\n"))
    conf = settings.load_for_start(local_path=local_file(tmp_path, "discord:\n  user: owner\n"))
    assert conf.get("discord.user") == "owner"
    assert [ref.key for ref in settings.secret_refs(conf=conf)] == ["token"]
    off = "discord:\n  user: owner\nfrontends:\n  discord: false\n"
    with pytest.raises(ConfigError, match="no front end is on"):
        settings.load_for_start(local_path=local_file(tmp_path, off))
    assert settings.secret_refs(conf=settings.load(local_path=local_file(tmp_path, off))) == []
    both = "discord:\n  user: owner\nfrontends:\n  livekit: true\n"
    with pytest.raises(ConfigError, match="livekit.public_url is empty"):
        settings.load_for_start(local_path=local_file(tmp_path, both))
    with pytest.raises(ConfigError, match="is not a wss URL"):
        settings.load_for_start(local_path=local_file(tmp_path, both + "livekit:\n  public_url: ws://example.org\n"))
    conf = settings.load_for_start(local_path=local_file(
        tmp_path, both + "livekit:\n  public_url: wss://livekit.example.org\n"))
    assert [front.name for front in settings.enabled(conf=conf)] == ["discord", "livekit"]
    assert [ref.key for ref in settings.secret_refs(conf=conf)] == ["token", "api_key", "api_secret"]
    only = "frontends:\n  discord: false\n  livekit: true\nlivekit:\n  public_url: wss://livekit.example.org\n"
    conf = settings.load_for_start(local_path=local_file(tmp_path, only))     # no DISCORD_USER is necessary
    assert [front.name for front in settings.enabled(conf=conf)] == ["livekit"]
    assert [ref.env for ref in settings.secret_refs(conf=conf)] == ["GUSTAV_VOICE_CODE_LIVEKIT_API_KEY",
                                                                    "GUSTAV_VOICE_CODE_LIVEKIT_API_SECRET"]


def test_the_start_fails_with_no_front_end_and_writes_the_reason_to_the_log(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch,
                                                                           capsys: pytest.CaptureFixture[str]) -> None:
    cert = make_tls_files(tmp_path / "tls").cert
    local = local_file(tmp_path, f"server:\n  ca_file: {cert.as_posix()}\nfrontends:\n  discord: false\n  livekit: false\n")
    monkeypatch.setattr(voice_settings, "LOG_FILE", tmp_path / "logs" / "gustav_voice_code.log")
    monkeypatch.setattr(settings, "load_for_start", lambda: _load_for_start(local))
    assert start.main() == 1
    text = (tmp_path / "logs" / "gustav_voice_code.log").read_text(encoding="utf-8")
    assert "ERROR watchdog Configuration: no front end is on" in text


def _load_for_start(local: Path) -> ConfigFile:
    conf = settings.load(local_path=local)
    settings.check(conf=conf)
    return conf


def test_when_one_front_end_ends_the_others_stop_and_the_process_gets_its_exit_code() -> None:
    async def scenario(code: int | None) -> tuple[int, list[str]]:
        events: list[str] = []
        discord, livekit = FakeFrontEnd("discord", events), FakeFrontEnd("livekit", events)
        task = asyncio.get_running_loop().create_task(start.supervise(fronts=[("discord", discord),
                                                                             ("livekit", livekit)]))
        await asyncio.sleep(0.01)
        if code is None:
            livekit.end.set_exception(RuntimeError("the front end failed"))
        else:
            livekit.end.set_result(code)
        return await task, events

    logs.setup({}, None, voice_settings.COMPONENTS)
    restart, events = asyncio.run(scenario(3))
    assert restart == 3                                       # Restart bot of one front end restarts the process
    assert events == ["discord runs", "livekit runs", "livekit ended", "discord stops", "discord ended"]
    failed, events = asyncio.run(scenario(None))
    assert failed == 1 and events[-2:] == ["discord stops", "discord ended"]


def test_the_process_loads_the_models_one_time_and_runs_each_front_end(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> tuple[int, list[str], VoiceClient]:
        logs.setup({}, None, voice_settings.COMPONENTS)
        point_settings_at(tmp_path=tmp_path)
        cert = make_tls_files(tmp_path / "tls").cert
        conf = settings.load(local_path=local_file(
            tmp_path, f"server:\n  ca_file: {cert.as_posix()}\n  url: https://127.0.0.1:9\ndiscord:\n  user: owner\n"))
        client = VoiceClient(conf, CREDENTIALS, store, settings.applies_at_restart, check=settings.check,
                             engines=fake_engines())
        client.transcriber = FakeTranscriber()
        events: list[str] = []
        discord, livekit = FakeFrontEnd("discord", events), FakeFrontEnd("livekit", events)
        asyncio.get_running_loop().call_later(0.05, livekit.end.set_result, 3)
        code = await start.run(client=client, fronts=[("discord", discord), ("livekit", livekit)])
        return code, events, client

    code, events, client = asyncio.run(scenario())
    voices, vad, transcriber = client.voices, client.vad, client.transcriber
    assert isinstance(voices, FakeVoices) and isinstance(vad, FakeVad) and isinstance(transcriber, FakeTranscriber)
    assert (voices.loads, vad.loads, transcriber.loads) == (1, 1, 1)      # one time for both front ends
    assert code == 3 and events[:2] == ["discord runs", "livekit runs"] and events[-1] == "discord ended"


def test_a_front_end_knows_if_it_is_alone(tmp_path: Path, store: CredentialStore,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(text: str) -> dict[str, bool]:
        alone: dict[str, bool] = {}

        def opener(name: str) -> object:
            def open_front(*args: object, **options: bool) -> FakeFrontEnd:
                alone[name] = options["alone"]
                return FakeFrontEnd(name, [])
            return open_front

        for front in settings.FRONT_ENDS:
            monkeypatch.setattr(type(front), "open", opener(front.name))
        conf = settings.load(local_path=local_file(tmp_path, text))
        client = VoiceClient(conf, CREDENTIALS, store, engines=fake_engines())
        start.open_fronts(conf=conf, client=client, creds=CREDENTIALS, store=store)
        return alone

    point_settings_at(tmp_path=tmp_path)
    cert = f"server:\n  ca_file: {make_tls_files(tmp_path / 'tls').cert.as_posix()}\n"
    assert asyncio.run(scenario(cert + "frontends:\n  livekit: true\n")) == {"discord": False, "livekit": False}
    assert asyncio.run(scenario(cert + "frontends:\n  discord: false\n  livekit: true\n")) == {"livekit": True}


def test_sigterm_stops_each_front_end_and_the_process_ends_with_0(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> tuple[int, list[str]]:
        logs.setup({}, None, voice_settings.COMPONENTS)
        point_settings_at(tmp_path=tmp_path)
        cert = make_tls_files(tmp_path / "tls").cert
        conf = settings.load(local_path=local_file(
            tmp_path, f"server:\n  ca_file: {cert.as_posix()}\n  url: https://127.0.0.1:9\ndiscord:\n  user: owner\n"))
        client = VoiceClient(conf, CREDENTIALS, store, engines=fake_engines())
        client.transcriber = FakeTranscriber()
        events: list[str] = []
        fronts = [("discord", FakeFrontEnd("discord", events)), ("livekit", FakeFrontEnd("livekit", events))]
        asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
        return await start.run(client=client, fronts=fronts), events

    code, events = asyncio.run(scenario())
    assert code == 0 and sorted(events[2:]) == ["discord ended", "discord stops", "livekit ended", "livekit stops"]


def test_cli_stops_with_an_empty_discord_user(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cert = make_tls_files(tmp_path / "tls").cert
    local = local_file(tmp_path, f"server:\n  ca_file: {cert.as_posix()}\n")
    code = cli.main(load=lambda: settings.load(local_path=local), user=discord_settings.user)
    err = capsys.readouterr().err
    assert code == 1 and err.startswith("error ") and "discord.user is empty" in err


def test_the_cli_path_of_the_process_loads_no_front_end_library_and_no_audio_library() -> None:
    code = ("import sys, gustav_voice_code_process.start, gustav_voice_code_process.settings\n"
            "bad = [m for m in ('discord', 'livekit', 'numpy', 'soxr', 'onnxruntime', 'openvino', 'openvino_genai',"
            " 'piper', 'davey', 'nacl') if m in sys.modules]\n"
            "print(bad)\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


def test_each_launcher_is_executable() -> None:
    components = Path(__file__).resolve().parents[2]
    launchers = sorted(components.glob("*/run.sh"))
    assert [path.parent.name for path in launchers] == ["discord_bot", "livekit_bot", "process", "voice_client"]
    assert all(os.access(path, os.X_OK) for path in launchers)
