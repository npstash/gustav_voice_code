"""Tests of the maintenance parts: command channel menus, log channel, model downloader.

These parts do no voice processing.
"""
import asyncio
import hashlib
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from aiohttp import web
from gustav_agent_broker_client.testing import PASSWORD, USERNAME, FakeBroker
from maya_creds import CredentialStore
from secrets_rig import CREDENTIALS
from voice_rig import close_agent_client, fake_engines, point_settings_at, start_agent_client

from gustav_voice_code_voice_client import downloader, settings
from gustav_voice_code_discord_bot import logchannel
from gustav_voice_code_discord_bot import settings as bot_settings
from gustav_voice_code_discord_bot.frontend import DiscordFrontEnd, DiscordStart
from gustav_voice_code_discord_bot.menus import CommandChannel
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.plan import ModelPlan
from gustav_voice_code_voice_client.agent_client import AgentClient, AgentSettings, BrokerLink, StateFile
from gustav_voice_code_voice_client.commands import Commands
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.config import ConfigError, ConfigFile
from gustav_voice_code_voice_client.jsontypes import JsonObject



@pytest.fixture(autouse=True)
def levels() -> Iterator[None]:
    logs.setup({}, None, settings.COMPONENTS)
    yield


def copy_config(tmp_path: Path) -> ConfigFile:
    path, bot_path = tmp_path / "config.yaml", tmp_path / "bot.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    bot_path.write_text(bot_settings.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    return bot_settings.load(path, None, bot_path)


# --- command channel ------------------------------------------------------------------

USER = "user-1"          # DISCORD_USER of the tests
KEY = f"discord/{USER}"  # the key of the Discord conversation


def agent_client(tmp_path: Path, url: str, reconnect_s: float) -> AgentClient:
    link = BrokerLink.http(url=url, username=USERNAME, password=PASSWORD, client_id="voice_code",
                           reconnect_s=reconnect_s)
    return AgentClient(link, StateFile(tmp_path / "state" / "agents.json").conversation(key=KEY), "claude",
                       AgentSettings, user=USER)


async def started_client(tmp_path: Path, broker: FakeBroker) -> AgentClient:
    client = agent_client(tmp_path=tmp_path, url=broker.url, reconnect_s=0.2)
    await start_agent_client(client=client)
    await client.wait_state(lambda s: s is not None, 5)
    return client


def test_new_chat_command(tmp_path: Path) -> None:
    async def scenario() -> None:
        broker = FakeBroker()
        await broker.start()
        client = await started_client(tmp_path, broker)
        menu = CommandChannel(Commands(agents=client, conf=copy_config(tmp_path), status=lambda: [],
                                       restart=lambda: None, at_restart=bot_settings.applies_at_restart,
                                       check=bot_settings.check))
        try:
            session_id, before = client.session_id, client.chat_id
            assert session_id is not None and before is not None
            answer = await menu.handle("10")
            assert client.session_id == session_id and client.chat_id not in (None, before)
            assert before in broker.chats                                         # the earlier chat stays
            assert answer.startswith(f"New chat of the agent claude: {client.chat_id}, workspace voice_code_workspace")
            current = client.chat_id
            broker.sessions[session_id]["state"] = "working"                     # a command runs
            busy = await menu.handle("10")
            assert busy.startswith("The agent claude works on a command: no new chat.")
            assert client.chat_id == current and broker.sessions[session_id]["chat"] == current
        finally:
            await close_agent_client(client=client)
            await broker.stop()

    asyncio.run(scenario())


def test_menus(tmp_path: Path) -> None:
    async def scenario() -> tuple[dict[str, str], list[int], ConfigFile, FakeBroker, str, str | None, str | None]:
        broker = FakeBroker()
        broker.config["claude"] = {"listen.port": 38443, "logging.levels.api": "INFO"}
        await broker.start()
        client = await started_client(tmp_path, broker)
        conf = copy_config(tmp_path)
        conf.set("discord.user", USER)
        session_id, chat_id = client.session_id, client.chat_id
        restarts: list[int] = []
        menu = CommandChannel(Commands(agents=client, conf=conf, status=lambda: ["state: Listening"],
                                       restart=lambda: restarts.append(3),
                                       at_restart=bot_settings.applies_at_restart, check=bot_settings.check))
        out: dict[str, str] = {}
        try:
            out["hello"] = await menu.handle("hello")
            out["status"] = await menu.handle("1")
            out["stop"] = await menu.handle("3")
            out["start"] = await menu.handle("2")
            out["levels"] = await menu.handle("7")
            out["set_level"] = await menu.handle("1 debug")
            out["bad_level"] = await menu.handle("1 loud")
            out["all"] = await menu.handle("8 warning")
            out["server_levels"] = await menu.handle("9 debug")
            out["back"] = await menu.handle("0")
            out["config"] = await menu.handle("8")
            number = [k for k, _ in conf.items()].index("guard.enabled") + 1
            out["set_guard"] = await menu.handle(f"{number} true")
            ids = [k for k, _ in conf.items()].index("discord.allowed_user_ids") + 1
            out["set_ids"] = await menu.handle(f"{ids} 111, 222")
            out["bad_value"] = await menu.handle(f"{number} maybe")
            switch = [k for k, _ in conf.items()].index("segmenter.silence_timeout_ms") + 1
            out["set_switch"] = await menu.handle(f"{switch} 3000")
            model = [k for k, _ in conf.items()].index("vad.model") + 1
            out["bad_model"] = await menu.handle(f"{model} nothing")
            user = [k for k, _ in conf.items()].index("discord.user") + 1
            out["empty_user"] = await menu.handle(f"{user} ")
            level = [k for k, _ in conf.items()].index("logging.levels.transcription") + 1
            out["set_transcription_level"] = await menu.handle(f"{level} error")
            await menu.handle("0")
            out["server"] = await menu.handle("9")
            port = [k for k, _ in broker.config["claude"].items()].index("listen.port") + 1
            out["server_set"] = await menu.handle(f"{port} 9000")
            out["server_bad"] = await menu.handle(f"{port} x")
            await menu.handle("0")
            out["agents"] = await menu.handle("6")
            out["no_agent"] = await menu.handle("2 nothing")
            out["select"] = await menu.handle("2 opencode")
            out["restart_bot"] = await menu.handle("5")
            out["unknown"] = await menu.handle("42")
            return out, restarts, conf, broker, client.agent, session_id, chat_id
        finally:
            await close_agent_client(client=client)
            await broker.stop()

    out, restarts, conf, broker, agent, session_id, chat_id = asyncio.run(scenario())
    main_list = "1. Status\n2. Start agent\n3. Stop agent\n4. Restart agent\n5. Restart bot\n6. Agent"
    for key in ("hello", "status", "stop", "start", "back", "restart_bot", "unknown", "select"):
        assert main_list in out[key], key
    assert out["hello"].startswith("Send a number from the list.")
    assert "Bot:\n  state: Listening" in out["status"]
    assert f"Agent claude:\n  session: ID {session_id}, state idle, stream connected" in out["status"]
    assert "container: running" in out["status"] and "version: 1.0" in out["status"]
    assert out["stop"].startswith("Agent claude: container exited")
    assert out["start"].startswith("Agent claude: container running")
    assert "8. all bot components" in out["levels"]
    assert "9. all server components of claude (api INFO)" in out["levels"]
    assert out["set_level"].startswith("Log level DEBUG: bot watchdog.")
    assert out["server_levels"].startswith("Log level DEBUG: server api.")
    assert "9. all server components of claude (api DEBUG)" in out["server_levels"]
    assert "the level must be one of" in out["bad_level"]
    assert out["all"].startswith("Log level WARNING:")
    assert logs.levels_now(["segmenter"]) == {"segmenter": "WARNING"}
    assert conf.get("logging.levels.watchdog") == "WARNING"
    assert "guard.enabled = true" in out["set_guard"] and conf.get("guard.enabled") is True
    assert conf.get("discord.allowed_user_ids") == ["111", "222"]
    assert "not true or false" in out["bad_value"]
    assert "guard.enabled = false (now)" in out["config"] and "segmenter.silence_timeout_ms = 1500 (restart)" in out["config"]
    assert out["set_guard"].startswith("guard.enabled = true. The change applies now.")
    assert out["set_switch"].startswith("segmenter.silence_timeout_ms = 3000. The change applies after Restart bot.")
    assert "not in the section models" in out["bad_model"]
    assert conf.get("vad.model") == "silero_vad"   # the refused value is not kept
    assert "discord.user is empty" in out["empty_user"] and conf.get("discord.user") == USER
    assert out["set_transcription_level"].startswith("logging.levels.transcription = ERROR. The change applies now.")
    assert logs.levels_now(["transcription"]) == {"transcription": "ERROR"}
    assert "listen.port = 38443" in out["server"]
    assert out["server_set"].startswith("listen.port = 9000: applies at restart.")
    assert broker.config["claude"]["listen.port"] == 9000
    assert broker.config["claude"]["logging.levels.api"] == "DEBUG"
    assert out["server_bad"].startswith("listen.port: 'x' is not an integer")
    assert "1. claude (current): container running, agent ok, version 1.0" in out["agents"]
    assert "2. opencode: container exited" in out["agents"]
    assert out["no_agent"].startswith("There is no agent nothing.")
    assert out["select"].startswith("The current agent is opencode.") and agent == "opencode"
    assert restarts == [3]
    assert out["unknown"].startswith("There is no command 42.")
    assert out["hello"].endswith("10. New chat\n11. Chats\n12. Delete chat")
    assert f"  chat: {chat_id}, workspace voice_code_workspace\n  container: running" in out["status"]
    saved = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "# safety limit" in saved and "watchdog: WARNING" in saved


def test_status_when_the_broker_is_down(tmp_path: Path) -> None:
    async def scenario() -> tuple[str, str]:
        broker = FakeBroker()
        await broker.start()
        url = broker.url
        await broker.stop()
        client = agent_client(tmp_path=tmp_path, url=url, reconnect_s=5)
        await start_agent_client(client=client)
        menu = CommandChannel(Commands(agents=client, conf=copy_config(tmp_path), status=lambda: [],
                                       restart=lambda: None))
        try:
            return await menu.handle("1"), await menu.handle("2")
        finally:
            await close_agent_client(client=client)

    status, start = asyncio.run(scenario())
    assert "session: ID none, state unknown, stream not connected" in status and "status not available" in status
    assert start.startswith("Agent Broker: ")


# --- log channel ------------------------------------------------------------------------

def test_pack() -> None:
    lines = ["a" * 1500, "b" * 600, "c" * 10, "d" * 4500]
    out = logchannel.pack(lines)
    assert all(len(m) <= 2000 for m in out)
    assert out[0] == "a" * 1500
    assert out[1] == "b" * 600 + "\n" + "c" * 10
    assert "".join(out[2:]) == "d" * 4500


def test_channel_handler_batches_and_keeps_lines_on_failure() -> None:
    async def scenario() -> list[str]:
        sent: list[str] = []
        fail = [True]

        async def send(text: str) -> None:
            if fail[0]:
                fail[0] = False
                raise RuntimeError("Discord is down")
            sent.append(text)

        handler = logchannel.ChannelLogHandler(period_s=0.05)
        logs.add_handler(handler)
        try:
            logs.get("segmenter").info("before the connection")
            handler.attach(send)
            for word in ("alpha", "beta", "gamma"):
                logs.get("transcription").info("line %s", word)
            for i in range(4):
                logs.get("downloader").info("model.bin: %d%%", i * 10)
            await asyncio.sleep(0.3)
        finally:
            logs.remove_handler(handler)
            await handler.close_async()
        return sent

    sent = asyncio.run(scenario())
    text = "\n".join(sent)
    assert "INFO segmenter before the connection" in text
    assert text.count("INFO transcription line") == 3
    assert text.count("INFO downloader model.bin") == 1 and "model.bin: 0% (x4, last " in text
    assert len(sent) == 1


def test_channel_handler_drops_the_lowest_level_with_a_summary() -> None:
    """merge similar lines, then drop the lowest level and report the dropped lines."""
    async def scenario() -> list[str]:
        sent: list[str] = []

        async def send(text: str) -> None:
            sent.append(text)

        handler = logchannel.ChannelLogHandler(period_s=0.05, keep_lines=3)
        logs.add_handler(handler)
        try:
            logs.get("segmenter").error("disk full")
            for word in ("one", "two", "three"):
                logs.get("server_client").debug("event %s", word)
            logs.get("feedback").info("spoken text")
            logs.get("feedback").info("spoken text")
            handler.attach(send)
            await asyncio.sleep(0.2)
        finally:
            logs.remove_handler(handler)
            await handler.close_async()
        return sent

    text = "\n".join(asyncio.run(scenario()))
    assert text.splitlines()[0] == "WARNING log channel: 2 lines dropped: server_client DEBUG 2"
    assert "ERROR segmenter disk full" in text and "DEBUG server_client event three" in text
    assert "INFO feedback spoken text (x2, last " in text


# --- downloader --------------------------------------------------------------------------

data = bytes(range(256)) * 400
digest = hashlib.sha256(data).hexdigest()


async def file_server(requests: list[tuple[str, str, str | None, str | None]],
                      api_ok: bool | list[bool] = True) -> tuple[web.AppRunner, str]:
    """A server with a file, a missing file and a Hugging Face API for the repository org/repo at rev1."""
    async def model(request: web.Request) -> web.StreamResponse:
        requests.append((request.method, request.path, request.headers.get("Range"),
                         request.headers.get("Authorization")))
        if request.method == "HEAD":
            return web.Response(headers={"Content-Length": str(len(data))})
        start = 0
        status = 200
        if request.headers.get("Range"):
            start = int(request.headers["Range"].split("=")[1].rstrip("-"))
            status = 206
        response = web.StreamResponse(status=status, headers={"Content-Length": str(len(data) - start)})
        await response.prepare(request)
        await response.write(data[start:])
        return response

    async def broken(request: web.Request) -> web.StreamResponse:
        return web.Response(status=404)

    async def tree(request: web.Request) -> web.StreamResponse:
        requests.append(("API", request.path, None, request.headers.get("Authorization")))
        if not api_ok[0] if isinstance(api_ok, list) else not api_ok:
            return web.Response(status=503)
        if "cursor" not in request.query:     # the first page links to the second page
            next_url = f"{request.scheme}://{request.host}{request.path}?recursive=1&cursor=2"
            return web.json_response(
                [{"type": "file", "path": "weights/model.bin", "size": len(data), "lfs": {"oid": digest}}],
                headers={"Link": f'<{next_url}>; rel="next"'})
        return web.json_response([
            {"type": "file", "path": "config.json", "size": len(data)},
            {"type": "file", "path": ".gitattributes", "size": 10},
            {"type": "directory", "path": "weights"}])

    app = web.Application()
    app.router.add_route("*", "/files/model.bin", model)
    app.router.add_route("*", "/files/missing.bin", broken)
    app.router.add_route("GET", "/api/models/org/repo/tree/rev1", tree)
    app.router.add_route("*", "/org/repo/resolve/rev1/{path:.*}", model)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    return runner, f"http://127.0.0.1:{port}"


def test_downloader_url_files(tmp_path: Path) -> None:
    async def scenario() -> tuple[Path, int, list[tuple[str, str, str | None, str | None]], Path, str]:
        requests: list[tuple[str, str, str | None, str | None]] = []
        runner, base = await file_server(requests)
        folder = tmp_path / "models"
        good: JsonObject = {"m": {"files": [{"url": f"{base}/files/model.bin", "sha256": digest}]}}
        try:
            first = await downloader.fetch_all(good, ["m"], folder)
            count_first = len(requests)
            await downloader.fetch_all(good, ["m"], folder)
            count_second = len(requests) - count_first
            path = list(first.values())[0]
            path.unlink()
            (folder / "m" / "model.bin.download").write_bytes(data[:1000])
            await downloader.fetch_all(good, ["m"], folder)
            marker = (folder / "m" / "model.bin.done").read_text(encoding="ascii")
            wrong: JsonObject = {"m": {"files": [{"url": f"{base}/files/model.bin", "sha256": "0" * 64}]}}
            (folder / "m" / "model.bin.done").unlink()
            with pytest.raises(downloader.DownloadError):
                await downloader.fetch_all(wrong, ["m"], folder, attempts=1)
            missing: JsonObject = {"x": {"files": [{"url": f"{base}/files/missing.bin"}]}}
            with pytest.raises(downloader.DownloadError):
                await downloader.fetch_all(missing, ["x"], folder, attempts=1)
            return path, count_second, requests, folder, marker
        finally:
            await runner.cleanup()

    path, count_second, requests, folder, marker = asyncio.run(scenario())
    assert path == folder / "m" / "model.bin"
    assert count_second == 1          # only the size check
    assert ("GET", "/files/model.bin", "bytes=1000-", None) in requests
    assert not (folder / "m" / "model.bin.download").exists()
    assert marker == str(len(data))
    assert not (folder / "m" / "model.bin.done").exists()      # the wrong SHA-256 removed the marker


def test_downloader_repository_at_a_revision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """a model is a repository at a fixed revision; the file list comes from the API."""
    async def scenario() -> tuple[dict[downloader.ModelFile, Path], dict[downloader.ModelFile, Path], list[tuple[str, str, str | None, str | None]]]:
        requests: list[tuple[str, str, str | None, str | None]] = []
        api_ok = [True]
        runner, base = await file_server(requests, api_ok)
        monkeypatch.setattr(downloader, "HF", base)
        folder = tmp_path / "models"
        models: JsonObject = {"all": {"repo": "org/repo", "revision": "rev1"},
                  "one": {"repo": "org/repo", "revision": "rev1", "files": ["weights/model.bin"]}}
        try:
            result = await downloader.fetch_all(models, ["all", "one"], folder, token="secret")
            api_ok[0] = False                                  # the API is down: the saved list is used
            again = await downloader.fetch_all(models, ["one"], folder, token="secret")
            with_token = list(requests)
            unknown: JsonObject = {"x": {"repo": "org/repo", "revision": "rev1"}}
            with pytest.raises(downloader.DownloadError):
                await downloader.fetch_all(unknown, ["x"], folder)
            return result, again, with_token
        finally:
            await runner.cleanup()

    result, again, requests = asyncio.run(scenario())
    names = sorted(f.name for f in result)
    assert names == ["all/config.json", "all/weights/model.bin", "one/weights/model.bin"]   # no dot files
    assert (tmp_path / "models" / "all" / "weights" / "model.bin").read_bytes() == data
    assert [f.name for f in again] == ["one/weights/model.bin"]
    assert all(auth == "Bearer secret" for kind, path, _, auth in requests if kind in ("API", "GET"))


def test_downloader_without_the_server_needs_a_completed_download(tmp_path: Path) -> None:
    """without the server, only a file with a correct marker is used."""
    folder = tmp_path / "models"
    (folder / "m").mkdir(parents=True)
    with socket.socket() as probe:                        # a closed port: the connection fails at once
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    models: JsonObject = {"m": {"files": [{"url": f"http://127.0.0.1:{port}/files/model.bin"}]}}
    target = folder / "m" / "model.bin"
    target.write_bytes(b"x" * 100)
    with pytest.raises(downloader.DownloadError):        # no marker: not a completed download
        asyncio.run(downloader.fetch_all(models, ["m"], folder, attempts=1))
    (folder / "m" / "model.bin.done").write_text("100", encoding="ascii")
    assert list(asyncio.run(downloader.fetch_all(models, ["m"], folder, attempts=1)).values()) == [target]
    target.write_bytes(b"x" * 50)                         # the file changed after the download
    with pytest.raises(downloader.DownloadError):
        asyncio.run(downloader.fetch_all(models, ["m"], folder, attempts=1))


def test_the_front_end_keeps_the_log_lines_and_opens_no_conversation_before_it_runs(tmp_path: Path,
                                                                                     store: CredentialStore) -> None:
    async def scenario() -> tuple[list[str], list[str]]:
        point_settings_at(tmp_path=tmp_path)
        conf = bot_settings.load(local_path=tmp_path / "local.yaml")
        conf.set("discord.user", "user-1")
        client = VoiceClient(conf=conf, creds=CREDENTIALS, store=store, at_restart=bot_settings.applies_at_restart,
                             check=bot_settings.check, engines=fake_engines())
        front = DiscordStart().open(client=client, creds=CREDENTIALS, store=store, alone=True)
        assert isinstance(front, DiscordFrontEnd)
        sent: list[str] = []

        async def send(text: str) -> None:
            sent.append(text)

        try:
            await asyncio.to_thread(client.load_models)
            opened = [conversation.key for conversation in client.conversations()]
            front.channel_log.attach(send=send)
            await front.channel_log.flush_once()
        finally:
            logs.remove_handler(handler=front.channel_log)
            await front.channel_log.close_async()
            await client.close()
        return opened, sent

    opened, sent = asyncio.run(scenario())
    assert opened == []                                      # the models are in memory before the conversation opens
    assert "INFO watchdog All models loaded in" in "\n".join(sent)


def test_a_front_end_that_stops_before_its_run_makes_no_bot(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> tuple[int, list[str]]:
        point_settings_at(tmp_path=tmp_path)
        conf = bot_settings.load(local_path=tmp_path / "local.yaml")
        conf.set("discord.user", "user-1")
        client = VoiceClient(conf=conf, creds=CREDENTIALS, store=store, at_restart=bot_settings.applies_at_restart,
                             check=bot_settings.check, engines=fake_engines())
        front = DiscordStart().open(client=client, creds=CREDENTIALS, store=store, alone=True)
        try:
            await front.stop()
            code = await asyncio.wait_for(front.run(), timeout=5)
        finally:
            assert isinstance(front, DiscordFrontEnd)
            logs.remove_handler(handler=front.channel_log)
            await client.close()
        return code, [conversation.key for conversation in client.conversations()]

    code, opened = asyncio.run(scenario())
    assert code == 0 and opened == []                        # the run made no bot: the bot opens the conversation


def test_model_plan(tmp_path: Path) -> None:
    conf = copy_config(tmp_path)
    plan = ModelPlan(conf_get=conf.get, models_dir=tmp_path / "models", languages=settings.load_languages())
    assert plan.names() == ["piper_en_us_hfc_male_medium", "piper_en_us_amy_medium", "piper_pl_gosia_medium",
                            "piper_pl_mc_speech_medium", "silero_vad"]
    assert plan.used_voices() == ["piper_en_us_hfc_male_medium", "piper_pl_mc_speech_medium"]
    assert plan.voice_roles()["pl"] == {"en": "piper_en_us_hfc_male_medium", "pl": "piper_pl_mc_speech_medium"}
    assert plan.file("piper_pl_gosia_medium", ".onnx") == (
        tmp_path / "models" / "piper_pl_gosia_medium" / "pl" / "pl_PL" / "gosia" / "medium" / "pl_PL-gosia-medium.onnx")
    assert plan.file("silero_vad", ".onnx") == tmp_path / "models" / "silero_vad" / "silero_vad.onnx"
    assert plan.folder("silero_vad") == tmp_path / "models" / "silero_vad"


def test_back_is_first_and_escaped(tmp_path: Path) -> None:
    """Discord showed "0. Back" after "9. ..." as "10. Back" (2026-10-10)."""
    from gustav_voice_code_discord_bot import menus

    async def scenario() -> tuple[str, str]:
        conf = copy_config(tmp_path)
        agent = cast(AgentClient, SimpleNamespace(agent="claude"))
        menu = menus.CommandChannel(Commands(agents=agent, conf=conf, status=lambda: [], restart=lambda: None))
        out = await menu.handle("7")
        lines = out.splitlines()
        back_at = lines.index("Menu:") + 1
        return lines[back_at], await menu.handle("0")

    first, after_back = asyncio.run(scenario())
    assert first == "0\\. Back"
    assert "Commands:" in after_back


# --- configuration ------------------------------------------------------------------------

def test_both_default_files_and_one_local_file(tmp_path: Path) -> None:
    local = tmp_path / "local.yaml"
    local.write_text("discord:\n  typed_mode: voice\nguard:\n  enabled: true\n", encoding="utf-8")
    conf = bot_settings.load(local_path=local)
    assert conf.get("discord.typed_mode") == "voice" and conf.get("guard.enabled") is True
    assert conf.get("server.client_id") == "voice_code" and conf.get("watchdog.heartbeat_s") == 60
    assert conf.get("discord.bot_token") == {"system": "", "key": "token", "env": "GUSTAV_VOICE_CODE_DISCORD_BOT_TOKEN"}
    conf.set("watchdog.voice_rejoin_s", 20)
    text = local.read_text(encoding="utf-8")
    assert "voice_rejoin_s: 20" in text and "typed_mode: voice" in text
    assert bot_settings.applies_at_restart("discord.guild_id") and not bot_settings.applies_at_restart("watchdog.x")
    assert not bot_settings.applies_at_restart("guard.enabled") and bot_settings.applies_at_restart("server.url")


def test_a_section_in_both_default_files_stops_the_load(tmp_path: Path) -> None:
    bot_path = tmp_path / "bot.yaml"
    bot_path.write_text(bot_settings.CONFIG_FILE.read_text(encoding="utf-8") + "guard:\n  enabled: true\n",
                        encoding="utf-8")
    with pytest.raises(ConfigError, match="the section guard is also in"):
        bot_settings.load(local_path=None, bot_path=bot_path)


def test_discord_user_must_be_a_user_id_of_the_agent_broker(tmp_path: Path) -> None:
    conf = copy_config(tmp_path)
    assert conf.get("discord.user") == ""                     # the committed default: the host gives the value
    with pytest.raises(ConfigError, match="discord.user is empty"):
        bot_settings.user(conf=conf)
    with pytest.raises(ConfigError, match="discord.user is empty"):
        bot_settings.check(conf)                               # the menu refuses an empty value
    local = tmp_path / "local.yaml"
    for value in ("Owner", "a b", "x" * 33):
        local.write_text(f"discord:\n  user: '{value}'\n", encoding="utf-8")
        with pytest.raises(ConfigError, match="discord.user"):
            bot_settings.load(local_path=local)
    local.write_text("discord:\n  user: owner_1-a\n", encoding="utf-8")
    assert bot_settings.user(conf=bot_settings.load(local_path=local)) == "owner_1-a"
    assert bot_settings.applies_at_restart("discord.user")


def test_user_allowed() -> None:
    assert bot_settings.user_allowed(["1", "2"], 2) and not bot_settings.user_allowed(["1"], 2)
    assert bot_settings.user_allowed(["*"], 99)
