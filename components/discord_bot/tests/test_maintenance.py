"""Tests of the maintenance parts: command channel menus, log channel, model downloader.

These parts do no voice processing.
"""
import asyncio
import hashlib
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from aiohttp import web
from maya_creds import CredentialStore
from secrets_rig import CREDENTIALS
from voice_rig import fake_engines, make_rig, point_settings_at

from gustav_voice_code_discord_bot import logchannel
from gustav_voice_code_discord_bot import settings as bot_settings
from gustav_voice_code_discord_bot.frontend import DiscordFrontEnd, DiscordStart
from gustav_voice_code_discord_bot.menus import CommandChannel
from gustav_voice_code_voice_client import downloader, logs, settings
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.config import ConfigError, ConfigFile
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.plan import ModelPlan


@pytest.fixture(autouse=True)
def levels() -> Iterator[None]:
    logs.setup({}, None, settings.COMPONENTS)
    yield


IDS: dict[str, JsonValue] = {"discord.guild_id": 1, "discord.voice_channel_id": 2, "discord.text_channel_id": 3,
                             "discord.log_channel_id": 4, "discord.command_channel_id": 5,
                             "discord.allowed_user_ids": ["7"]}
USER = "user-1"          # DISCORD_USER of the tests


def copy_config(tmp_path: Path) -> ConfigFile:
    """The committed configuration as a copy, with the values that a host gives."""
    path, bot_path = tmp_path / "config.yaml", tmp_path / "bot.yaml"
    path.write_text(settings.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    bot_path.write_text(bot_settings.CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    conf = bot_settings.load(path, None, bot_path)
    for key, value in {"discord.user": USER, **IDS}.items():
        conf.set(key, value)
    return conf


# --- command channel ------------------------------------------------------------------

def menu_answers(tmp_path: Path, store: CredentialStore, texts: list[str], broker_down: bool = False) -> list[str]:
    """The answers of the command channel to these texts."""
    async def scenario() -> list[str]:
        rig = await make_rig(tmp_path=tmp_path, store=store)
        try:
            conversation, _ = await rig.open("discord", USER, settings_command=True)
            if broker_down:
                await rig.broker.stop()
            menu = CommandChannel(commands=conversation.commands)
            return [await menu.handle(text) for text in texts]
        finally:
            await rig.close()

    return asyncio.run(scenario())


def test_the_command_channel_shows_the_commands_and_the_choices_as_numbered_text(tmp_path: Path,
                                                                                store: CredentialStore) -> None:
    hello, status, agents, back, unknown, empty = menu_answers(
        tmp_path=tmp_path, store=store, texts=["hello", "1", "2", "0", "42", ""])
    commands = ("Commands:\n1. Status\n2. Agent\n3. New chat\n4. New chat in…\n5. Chats\n6. Delete chat\n7. Settings")
    assert hello == f"Send a number from the list.\n\n{commands}"
    assert "Agent claude:" in status and status.endswith(commands)
    lines = agents.splitlines()
    assert lines[0] == "Menu:" and lines[1] == "0\\. Back"        # Discord shows "0. Back" after "9. ..." as 10
    assert any(line.startswith("1. claude") for line in lines) and lines[-1].startswith("Send <number> <name>")
    assert back == commands == empty
    assert unknown == f"There is no command 42.\n\n{commands}"


def test_the_command_channel_goes_through_the_steps_of_a_command(tmp_path: Path, store: CredentialStore) -> None:
    new, workspaces, made, settings_list, one, changed, no_entry = menu_answers(
        tmp_path=tmp_path, store=store, texts=["3", "4", "2 second-one", "7", "1", "2", "99"])
    assert new.startswith("New chat of the agent claude: ") and "\nCommands:\n" in new
    assert "(current)" in workspaces and "2. New workspace" in workspaces
    assert workspaces.splitlines()[-1].endswith("For a new workspace, send <number> <name>.")
    assert "workspace second-one" in made and "\nCommands:\n" in made
    assert "(default)" in settings_list and settings_list.splitlines()[-1].startswith("Send <number> to select a setting")
    assert "\nMenu:\n0\\. Back\n1. Default = " in one
    assert "\nMenu:\n" in changed
    assert no_entry.startswith("There is no entry 99.") and "\nMenu:\n" in no_entry


def test_the_command_channel_without_the_agent_broker(tmp_path: Path, store: CredentialStore) -> None:
    status, agents = menu_answers(tmp_path=tmp_path, store=store, texts=["1", "2"], broker_down=True)
    assert "status not available" in status and agents.startswith("Agent Broker: ")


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
        conf = copy_config(tmp_path=tmp_path)
        client = VoiceClient(conf=conf, creds=CREDENTIALS, store=store, at_restart=bot_settings.applies_at_restart,
                             check=bot_settings.check, engines=fake_engines())
        front = DiscordStart().open(client=client, creds=CREDENTIALS, store=store)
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
        conf = copy_config(tmp_path=tmp_path)
        client = VoiceClient(conf=conf, creds=CREDENTIALS, store=store, at_restart=bot_settings.applies_at_restart,
                             check=bot_settings.check, engines=fake_engines())
        front = DiscordStart().open(client=client, creds=CREDENTIALS, store=store)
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
    assert sorted(plan.used_voices()) == ["piper_en_us_amy_medium", "piper_en_us_hfc_male_medium",
                                          "piper_pl_gosia_medium", "piper_pl_mc_speech_medium"]
    assert plan.file("piper_pl_gosia_medium", ".onnx") == (
        tmp_path / "models" / "piper_pl_gosia_medium" / "pl" / "pl_PL" / "gosia" / "medium" / "pl_PL-gosia-medium.onnx")
    assert plan.file("silero_vad", ".onnx") == tmp_path / "models" / "silero_vad" / "silero_vad.onnx"
    assert plan.folder("silero_vad") == tmp_path / "models" / "silero_vad"


# --- configuration ------------------------------------------------------------------------

def test_both_default_files_and_one_local_file(tmp_path: Path) -> None:
    local = tmp_path / "local.yaml"
    local.write_text("discord:\n  typed_mode: voice\n  guard_enabled: true\n", encoding="utf-8")
    conf = bot_settings.load(local_path=local)
    assert conf.get("discord.typed_mode") == "voice" and conf.get("discord.guard_enabled") is True
    assert conf.get("server.client_id") == "voice_code" and conf.get("discord.watchdog.heartbeat_s") == 60
    assert conf.get("discord.bot_token") == {"system": "", "key": "token", "env": "GUSTAV_VOICE_CODE_DISCORD_BOT_TOKEN"}
    conf.set("discord.watchdog.voice_rejoin_s", 20)
    text = local.read_text(encoding="utf-8")
    assert "voice_rejoin_s: 20" in text and "typed_mode: voice" in text
    assert bot_settings.applies_at_restart("discord.guild_id")
    assert not bot_settings.applies_at_restart("discord.watchdog.x")
    assert not bot_settings.applies_at_restart("discord.guard_enabled") and bot_settings.applies_at_restart("server.url")
    with pytest.raises(ConfigError, match="true or false"):
        conf.set("discord.guard_enabled", "yes")


def test_the_discord_guard_is_off_by_default_and_a_key_in_a_wrong_section_is_not_used(tmp_path: Path) -> None:
    local = tmp_path / "local.yaml"
    local.write_text("discord:\n  heartbeat_s: 30\nserver:\n  guard_enabled: true\n", encoding="utf-8")
    conf = bot_settings.load(local_path=local)
    assert conf.get("discord.guard_enabled") is False and conf.get("discord.watchdog.heartbeat_s") == 60
    assert conf.unknown_keys == ["discord.heartbeat_s", "server.guard_enabled"]


def test_a_section_in_both_default_files_stops_the_load(tmp_path: Path) -> None:
    bot_path = tmp_path / "bot.yaml"
    bot_path.write_text(bot_settings.CONFIG_FILE.read_text(encoding="utf-8") + "server:\n  url: x\n",
                        encoding="utf-8")
    with pytest.raises(ConfigError, match="the section server is also in"):
        bot_settings.load(local_path=None, bot_path=bot_path)


def test_the_start_needs_the_user_and_each_discord_id_of_the_host(tmp_path: Path) -> None:
    local = tmp_path / "local.yaml"
    conf = bot_settings.load(local_path=local)                # the committed defaults give no ID and no user
    assert conf.get("discord.user") == "" and conf.get("discord.allowed_user_ids") == []
    with pytest.raises(ConfigError, match="discord.user is empty"):
        DiscordStart().check(conf=conf)
    conf.set("discord.user", "owner_1-a")
    with pytest.raises(ConfigError, match=", ".join(IDS)):
        DiscordStart().check(conf=conf)
    for key, value in IDS.items():
        with pytest.raises(ConfigError, match=key):
            bot_settings.check(conf=conf)
        conf.set(key, value)
    DiscordStart().check(conf=conf)
    bot_settings.check(conf=conf)
    assert bot_settings.username(conf=bot_settings.load(local_path=local)) == "owner_1-a"
    for wrong in ("Owner", "a b", "x" * 33):
        with pytest.raises(ConfigError):
            conf.set("discord.user", wrong)
    wrong_lists: list[JsonValue] = ["7", ["a name"]]
    for wrong_ids in wrong_lists:
        with pytest.raises(ConfigError):
            conf.set("discord.allowed_user_ids", wrong_ids)
    assert bot_settings.applies_at_restart("discord.user")


def test_user_allowed() -> None:
    assert bot_settings.user_allowed(["1", "2"], 2) and not bot_settings.user_allowed(["1"], 2)
    assert bot_settings.user_allowed(["*"], 99)
