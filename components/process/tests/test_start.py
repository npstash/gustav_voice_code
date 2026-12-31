"""Tests of the start of the process: the configuration of all components and the front ends."""
import ast
import asyncio
import logging
import os
import re
import signal
import socket
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import aiohttp
import pytest
from maya_creds import CredentialStore, CredentialStoreError
from ruamel.yaml import YAML
from secrets_rig import CREDENTIALS
from voice_rig import FakeTranscriber, FakeVad, FakeVoices, database_values, fake_engines, point_settings_at

from gustav_voice_code_process import settings, start
from gustav_voice_code_process.frontends import RunningFrontEnd
from gustav_voice_code_voice_client import credentials, logs
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.credentials import SecretRef
from gustav_voice_code_web.settings import Web, open_web


# The values that a host gives for the Discord front end, in discord.yaml.
DISCORD = ("discord:\n  user: owner\n  guild_id: 1\n  voice_channel_id: 2\n  text_channel_id: 3\n  log_channel_id: 4\n"
           "  command_channel_id: 5\n  allowed_user_ids: ['7']\n")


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


def folder_of(tmp_path: Path, **files: str) -> Path:
    """A new configuration folder of a host: the local file ``<name>.yaml`` of each component of ``files``."""
    folder = tmp_path / f"config-{len(list(tmp_path.glob('config-*')))}"
    folder.mkdir()
    for name, text in files.items():
        (folder / f"{name}.yaml").write_text(text, encoding="utf-8")
    return folder


def test_each_component_reads_only_its_own_default_file_and_its_own_local_file(tmp_path: Path) -> None:
    folder = folder_of(
        tmp_path, discord="discord:\n  typed_mode: voice\n  guard_enabled: true\nhistory:\n  load: 3\n",
        process="logging:\n  levels:\n    segmenter: DEBUG\ndiscord:\n  typed_mode: text\n",
        voice_client="server:\n  client_id: other\nwatchdog:\n  heartbeat_s: 30\nguard:\n  enabled: true\n",
        web="web:\n  port: 1234\n", console="console:\n  idle_min: 5\n", livekit="livekit:\n  history:\n    load: 4\n",
        local="frontends:\n  discord: false\nserver:\n  client_id: old\n")
    configs = settings.load(folder=folder)
    assert [config.name for config in configs.all()] == ["process", "voice_client", "web", "console", "discord",
                                                          "livekit"]
    assert [config.conf.local_path for config in configs.all()] == [
        folder / name for name in ("process.yaml", "voice_client.yaml", "web.yaml", "console.yaml", "discord.yaml",
                                   "livekit.yaml")]
    assert configs.process.conf.get("frontends.discord") is True                   # local.yaml is not read
    assert configs.process.conf.get("logging.levels.segmenter") == "DEBUG"
    assert configs.service.conf.get("server.client_id") == "other"
    assert configs.fronts["discord"].conf.get("discord.typed_mode") == "voice"
    assert configs.fronts["discord"].conf.get("discord.guard_enabled") is True
    assert configs.fronts["livekit"].conf.get("livekit.history.load") == 4
    assert configs.web.conf.get("web.port") == 1234 and configs.console.conf.get("console.idle_min") == 5
    # A key in the file of another component is an unknown key: no component uses it.
    assert configs.process.conf.unknown_keys == ["discord.typed_mode"]
    assert configs.fronts["discord"].conf.unknown_keys == ["history.load"]
    assert configs.service.conf.unknown_keys == ["watchdog.heartbeat_s", "guard.enabled"]
    assert [front.name for front in configs.enabled()] == ["discord"]
    assert configs.fronts["livekit"].at_restart("livekit.rejoin_s") and configs.web.at_restart("web.listen")
    assert configs.console.at_restart("console.idle_min") and configs.process.at_restart("frontends.discord")
    assert not configs.process.at_restart("logging.levels.segmenter")
    assert configs.fronts["discord"].at_restart("discord.guild_id")
    assert not configs.fronts["discord"].at_restart("discord.guard_enabled")
    assert not configs.fronts["discord"].at_restart("discord.watchdog.heartbeat_s")
    assert not configs.fronts["discord"].at_restart("discord.outputs.text.gap_s")
    assert configs.service.at_restart("server.url") and not configs.service.at_restart("history.retention_days")
    with pytest.raises(ConfigError, match="give true or false"):
        settings.load(folder=folder_of(tmp_path, process="frontends:\n  discord: 'yes'\n"))


def test_the_process_owns_the_vault_and_an_absolute_socket_of_the_credential_daemon(tmp_path: Path) -> None:
    configs = settings.load(folder=folder_of(
        tmp_path, process="credentials:\n  vault: vault-example\n  socket: /run/example/daemon.sock\n"))
    assert configs.vault == "vault-example"
    assert configs.process.values.get_str("credentials.socket") == "/run/example/daemon.sock"
    with pytest.raises(ConfigError, match="absolute"):
        settings.load(folder=folder_of(tmp_path, process="credentials:\n  socket: relative.sock\n"))


def test_the_start_needs_a_front_end_and_the_values_of_the_host(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="discord.user is empty"):
        settings.load_for_start(folder=folder_of(tmp_path, discord="discord:\n  guard_enabled: true\n"))
    with pytest.raises(ConfigError, match="discord.yaml"):
        settings.load_for_start(folder=folder_of(tmp_path, discord="discord:\n  user: owner\n"))
    with pytest.raises(ConfigError, match="discord.user"):
        settings.load_for_start(folder=folder_of(tmp_path, discord="discord:\n  user: 'Not A User'\n"))
    with pytest.raises(ConfigError, match="discord.guild_id"):
        settings.load_for_start(folder=folder_of(tmp_path, discord="discord:\n  user: owner\n"))
    configs = settings.load_for_start(folder=folder_of(tmp_path, discord=DISCORD))
    assert not settings.needs_web_server(configs=configs)
    assert configs.fronts["discord"].conf.get("discord.user") == "owner"
    assert [ref.key for ref in settings.secret_refs(configs=configs)][-1:] == ["token"]
    assert len(settings.secret_refs(configs=configs)) == 6                        # five of voice_client
    off = "frontends:\n  discord: false\n"
    with pytest.raises(ConfigError, match="no front end is on.*process.yaml"):
        settings.load_for_start(folder=folder_of(tmp_path, process=off))
    assert len(settings.secret_refs(configs=settings.load(folder=folder_of(tmp_path, process=off)))) == 5
    both = "frontends:\n  livekit: true\n"
    with pytest.raises(ConfigError, match="livekit.public_url is empty"):
        settings.load_for_start(folder=folder_of(tmp_path, process=both, discord=DISCORD))
    with pytest.raises(ConfigError, match="is not a wss URL"):
        settings.load_for_start(folder=folder_of(tmp_path, process=both, discord=DISCORD,
                                                 livekit="livekit:\n  public_url: ws://example.org\n"))
    configs = settings.load_for_start(folder=folder_of(
        tmp_path, process=both, discord=DISCORD, livekit="livekit:\n  public_url: wss://livekit.example.org\n"))
    assert [front.name for front in configs.enabled()] == ["discord", "livekit"]
    assert not settings.needs_web_server(configs=configs)
    assert [ref.key for ref in settings.secret_refs(configs=configs)][-3:] == ["token", "api_key", "api_secret"]
    # The process checks the files of the front ends that are on; a front end that is off needs no values.
    configs = settings.load_for_start(folder=folder_of(
        tmp_path, discord="discord:\n  user: ''\n", process="frontends:\n  discord: false\n  livekit: true\n",
        livekit="livekit:\n  public_url: wss://livekit.example.org\n"))
    assert [front.name for front in configs.enabled()] == ["livekit"]
    assert settings.needs_web_server(configs=configs)
    assert [ref.env for ref in settings.secret_refs(configs=configs)][-2:] == ["GUSTAV_VOICE_CODE_LIVEKIT_API_KEY",
                                                                             "GUSTAV_VOICE_CODE_LIVEKIT_API_SECRET"]


def test_a_change_of_the_console_must_keep_the_start_possible(tmp_path: Path) -> None:
    folder = folder_of(tmp_path, discord=DISCORD)
    configs = settings.load_for_start(folder=folder)
    off = configs.process.copy()
    off.set("frontends.discord", False, save=False)
    with pytest.raises(ConfigError, match="no front end is on"):
        configs.process.take(off)
    livekit = configs.process.copy()
    livekit.set("frontends.livekit", True, save=False)
    with pytest.raises(ConfigError, match="livekit.public_url is empty"):
        configs.process.take(livekit)
    no_user = configs.fronts["discord"].copy()
    no_user.set("discord.user", "", save=False)
    with pytest.raises(ConfigError, match="discord.user is empty"):
        configs.fronts["discord"].take(no_user)
    assert not (folder / "process.yaml").exists()
    on = configs.process.copy()
    on.set("logging.levels.feedback", "DEBUG", save=False)
    configs.process.take(on)
    assert "feedback: DEBUG" in (folder / "process.yaml").read_text(encoding="utf-8")


def test_the_start_fails_with_no_front_end_and_writes_the_reason_to_the_log(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    folder = folder_of(tmp_path, process="frontends:\n  discord: false\n  livekit: false\n")
    monkeypatch.setattr(settings, "LOG_FILE", tmp_path / "logs" / "gustav_voice_code.log")
    monkeypatch.setattr(start, "prepare", lambda: start_prepare(folder=folder))
    assert start.main() == 1
    text = (tmp_path / "logs" / "gustav_voice_code.log").read_text(encoding="utf-8")
    assert "ERROR watchdog Configuration: no front end is on" in text


def test_the_start_writes_each_key_in_a_wrong_file_to_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = folder_of(tmp_path, discord=DISCORD + "history:\n  load: 3\n", voice_client="watchdog:\n  heartbeat_s: 30\n")
    log_file = tmp_path / "logs" / "gustav_voice_code.log"
    monkeypatch.setattr(settings, "LOG_FILE", log_file)

    def no_store(socket: str, vault: str, refs: Sequence[SecretRef]) -> CredentialStore:
        raise CredentialStoreError("no store in this test")

    # A process has one credential store: the start of the test stops at the store, after the log lines of the
    # configuration.
    monkeypatch.setattr(credentials, "open_store", no_store)
    assert start_prepare(folder=folder) is None
    for handler in logging.getLogger(logs.ROOT).handlers:
        handler.flush()
    text = log_file.read_text(encoding="utf-8")
    logs.setup(levels={}, log_file=None)
    assert (f"WARNING watchdog {folder / 'voice_client.yaml'}: the key watchdog.heartbeat_s is no configuration key "
            "of voice_client; the value is not used") in text
    assert f"{folder / 'discord.yaml'}: the key history.load is no configuration key of discord" in text


PREPARE = start.prepare


def start_prepare(folder: Path) -> tuple[settings.Configurations, CredentialStore] | None:
    return PREPARE(load=lambda: settings.load_for_start(folder=folder))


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
    assert restart == 3                                       # the exit code of the front end that ended
    assert events == ["discord runs", "livekit runs", "livekit ended", "discord stops", "discord ended"]
    failed, events = asyncio.run(scenario(None))
    assert failed == 1 and events[-2:] == ["discord stops", "discord ended"]


def test_an_unexpected_error_goes_to_the_log_file_with_its_traceback(tmp_path: Path, store: CredentialStore,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    point_settings_at(tmp_path=tmp_path)
    log_file = tmp_path / "logs" / "gustav_voice_code.log"
    configs = settings.load(folder=folder_of(tmp_path=tmp_path, discord=DISCORD))

    def prepared() -> tuple[settings.Configurations, CredentialStore]:
        logs.setup(levels={}, log_file=log_file, components=voice_settings.COMPONENTS)
        return configs, store

    def failing_client(*args: object, **kwargs: object) -> VoiceClient:
        raise RuntimeError("the voice client does not start")

    monkeypatch.setattr(start, "prepare", prepared)
    monkeypatch.setattr(start, "VoiceClient", failing_client)
    assert start.main() == 1
    for handler in logging.getLogger(logs.ROOT).handlers:
        handler.flush()
    text = log_file.read_text(encoding="utf-8")
    logs.setup(levels={}, log_file=None)
    assert "ERROR watchdog The process stopped with an error" in text
    assert "Traceback (most recent call last)" in text and "RuntimeError: the voice client does not start" in text


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass
class Parts:
    """The voice client, the web server and the configurations of a process of the test."""
    client: VoiceClient
    web: Web
    configs: settings.Configurations

    async def run(self, fronts: Sequence[tuple[str, RunningFrontEnd]], needs_web_server: bool = False) -> int:
        return await start.run(client=self.client, web=self.web, configs=self.configs, fronts=fronts,
                               needs_web_server=needs_web_server)


async def process_parts(tmp_path: Path, store: CredentialStore, listen: str = "127.0.0.1") -> Parts:
    """A voice client with the configurations of the process and with fakes. Its web server has a free port."""
    logs.setup({}, None, voice_settings.COMPONENTS)
    point_settings_at(tmp_path=tmp_path)
    configs = settings.load(folder=folder_of(
        tmp_path, discord=DISCORD, voice_client="server:\n  url: http://127.0.0.1:9\n",
        web=f"web:\n  listen: [{listen}]\n  port: {free_port()}\n"))
    for key, value in database_values().items():
        configs.service.conf.set(key, value, save=False)
    client = VoiceClient(configs.service.conf, CREDENTIALS, store, configs.service.at_restart, engines=fake_engines())
    client.transcriber = FakeTranscriber()
    return Parts(client=client, web=open_web(values=configs.web.values, users=client.users), configs=configs)


async def fronts_run(events: list[str], count: int) -> None:
    async with asyncio.timeout(10):
        while sum(event.endswith(" runs") for event in events) < count:
            await asyncio.sleep(0.01)


def test_the_process_loads_the_models_one_time_and_runs_each_front_end(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> tuple[int, list[str], VoiceClient]:
        parts = await process_parts(tmp_path=tmp_path, store=store)
        events: list[str] = []
        discord, livekit = FakeFrontEnd("discord", events), FakeFrontEnd("livekit", events)

        async def end() -> None:
            await fronts_run(events=events, count=2)
            livekit.end.set_result(1)

        ending = asyncio.get_running_loop().create_task(end())
        code = await parts.run(fronts=[("discord", discord), ("livekit", livekit)])
        await ending
        return code, events, parts.client

    code, events, client = asyncio.run(scenario())
    voices, vad, transcriber = client.voices, client.vad, client.transcriber
    assert isinstance(voices, FakeVoices) and isinstance(vad, FakeVad) and isinstance(transcriber, FakeTranscriber)
    assert (voices.loads, vad.loads, transcriber.loads) == (1, 1, 1)      # one time for both front ends
    assert code == 1 and events[:2] == ["discord runs", "livekit runs"] and events[-1] == "discord ended"


def test_a_restart_from_the_console_stops_each_front_end_and_ends_with_3(tmp_path: Path, store: CredentialStore,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> tuple[int, list[str], str]:
        parts = await process_parts(tmp_path=tmp_path, store=store)
        url = f"http://127.0.0.1:{parts.configs.web.conf.get('web.port')}/admin"
        events: list[str] = []
        fronts = [("discord", FakeFrontEnd("discord", events)), ("livekit", FakeFrontEnd("livekit", events))]
        running = asyncio.get_running_loop().create_task(parts.run(fronts=fronts))
        await fronts_run(events=events, count=2)
        # The password of the account admin is the one that the deployment gives.
        password = store.get_secret(vault=CREDENTIALS.vault, system=CREDENTIALS.admin_password.system,
                                    key=CREDENTIALS.admin_password.key)
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as browser:
            async with browser.post(f"{url}/login", data={"username": "admin", "password": password},
                                    allow_redirects=False) as answer:
                assert answer.status == 303
                name, morsel = next(iter(answer.cookies.items()))
            headers = {"Cookie": f"{name}={morsel.value}"}
            async with browser.get(f"{url}/commands", headers=headers) as answer:
                found = re.search(r'name="token" value="([^"]+)"', await answer.text())
            assert found is not None
            async with browser.post(f"{url}/commands/restart", headers=headers, data={"token": found.group(1)}) as answer:
                text = await answer.text()
        return await asyncio.wait_for(running, 10), events, text

    monkeypatch.setattr(start, "RESTART_WAIT_S", 0.1)
    code, events, text = asyncio.run(scenario())
    assert "The service restarts." in text                           # the answer comes before the stop
    assert code == 3 and sorted(events[2:]) == ["discord ended", "discord stops", "livekit ended", "livekit stops"]


def test_the_process_ends_without_a_web_address_only_when_each_front_end_needs_it(tmp_path: Path,
                                                                                 store: CredentialStore) -> None:
    async def scenario(needed: bool) -> int:
        parts = await process_parts(tmp_path=tmp_path, store=store, listen="192.0.2.1")   # no address of the machine
        front = FakeFrontEnd("discord", [])
        front.end.set_result(0)
        return await parts.run(fronts=[("discord", front)], needs_web_server=needed)

    assert asyncio.run(scenario(needed=False)) == 0
    with pytest.raises(OSError, match="listens on no address"):
        asyncio.run(scenario(needed=True))


def test_sigterm_stops_each_front_end_and_the_process_ends_with_0(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> tuple[int, list[str]]:
        parts = await process_parts(tmp_path=tmp_path, store=store)
        events: list[str] = []
        fronts = [("discord", FakeFrontEnd("discord", events)), ("livekit", FakeFrontEnd("livekit", events))]

        async def terminate_when_running() -> None:
            # The handler of SIGTERM is set before the front ends run: an earlier signal ends the test process.
            await fronts_run(events=events, count=len(fronts))
            os.kill(os.getpid(), signal.SIGTERM)

        terminator = asyncio.get_running_loop().create_task(terminate_when_running())
        code = await parts.run(fronts=fronts)
        await terminator
        return code, events

    code, events = asyncio.run(scenario())
    assert code == 0 and sorted(events[2:]) == ["discord ended", "discord stops", "livekit ended", "livekit stops"]


def test_each_front_end_that_is_on_is_made(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> list[str]:
        parts = await process_parts(tmp_path=tmp_path, store=store)
        fronts = start.open_fronts(configs=parts.configs, client=parts.client, web=parts.web, store=store)
        await parts.client.close()
        await parts.web.close()
        return [name for name, _ in fronts]

    assert asyncio.run(scenario()) == ["discord"]


def test_the_start_of_the_process_loads_no_front_end_library_and_no_audio_library() -> None:
    code = ("import sys, gustav_voice_code_process.start, gustav_voice_code_process.settings\n"
            "bad = [m for m in ('discord', 'livekit', 'numpy', 'soxr', 'onnxruntime', 'openvino', 'openvino_genai',"
            " 'piper', 'davey', 'nacl') if m in sys.modules]\n"
            "print(bad)\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


def test_the_process_imports_only_the_front_end_start_of_a_front_end() -> None:
    own = ("gustav_voice_code_process", "gustav_voice_code_voice_client", "gustav_voice_code_admin_console",
           "gustav_voice_code_web")
    source = Path(start.__file__).resolve().parent
    modules: set[str] = set()
    for path in sorted(source.glob("**/*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
                modules.add(node.module)
    of_front_ends = sorted(name for name in modules
                           if name.startswith("gustav_voice_code_") and name.split(".")[0] not in own)
    assert of_front_ends == [f"{type(front).__module__}" for front in settings.FRONT_ENDS]
    assert all(name.endswith(".frontend") for name in of_front_ends)


def test_the_launcher_refuses_an_unknown_command(tmp_path: Path) -> None:
    deploy = tmp_path / "containers" / "gustav_voice_code"
    deploy.mkdir(parents=True)
    (deploy / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    launcher = Path(__file__).resolve().parents[1] / "run.sh"
    result = subprocess.run([str(launcher), "other"], capture_output=True, text=True, check=False,
                            env={**os.environ, "HOME": str(tmp_path)})
    assert result.returncode == 2
    assert result.stderr.strip() == "usage: run.sh test|qas|download"


def test_the_container_gets_the_host_folders_and_the_optional_file_of_secrets() -> None:
    project = Path(__file__).resolve().parents[3]
    compose = YAML(typ="safe").load(project / "compose.yaml")
    service = compose["services"]["voice_code"]
    app = "gustav_voice_code"
    home = Path(service["environment"]["HOME"])

    def host(name: str) -> str:
        return f"${{{name}:?run prepare.sh}}/{app}"

    assert service["env_file"] == [{"path": f"{host(name='HOST_CONFIG_HOME')}/gustav_voice_code.env", "required": False}]
    assert {volume["source"]: Path(volume["target"]) for volume in service["volumes"]} == {
        host(name="HOST_CONFIG_HOME"): home / ".config" / app,
        host(name="HOST_STATE_HOME"): home / ".local" / "state" / app,
        host(name="HOST_CACHE_HOME"): home / ".cache" / app,
    }


def test_the_host_folders_are_the_xdg_folders_of_the_user_that_deploys(tmp_path: Path) -> None:
    project = Path(__file__).resolve().parents[3]
    programs = tmp_path / "bin"
    programs.mkdir()
    # The script needs the group docker and a user that is not root. The host of the test can have neither.
    (programs / "id").write_text('#!/bin/sh\ncase "$1" in -nG) echo docker ;; -un) echo tester ;; *) echo 1234 ;; esac\n',
                                 encoding="utf-8")
    (programs / "id").chmod(0o755)
    home = tmp_path / "home"
    environment = {name: value for name, value in os.environ.items() if not name.startswith("XDG_")}
    environment.update({"HOME": str(home), "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}"})
    result = subprocess.run(["bash", str(project / "prepare.sh"), "--dry-run"], capture_output=True, text=True,
                            check=True, env=environment)
    lines = [line.strip() for line in result.stdout.splitlines()]
    assert f"HOST_CONFIG_HOME={home}/.config" in lines
    assert f"HOST_STATE_HOME={home}/.local/state" in lines
    assert f"HOST_CACHE_HOME={home}/.cache" in lines
    assert not home.exists()


def test_each_launcher_is_executable() -> None:
    components = Path(__file__).resolve().parents[2]
    launchers = sorted(components.glob("*/run.sh"))
    assert [path.parent.name for path in launchers] == ["admin_console", "discord_bot", "livekit_bot", "process",
                                                        "voice_client", "web"]
    assert all(os.access(path, os.X_OK) for path in launchers)
