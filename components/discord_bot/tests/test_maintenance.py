"""Tests of the maintenance parts: Discord messages, model downloader.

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

from gustav_voice_code_discord_bot import messages
from gustav_voice_code_discord_bot import settings as bot_settings
from gustav_voice_code_discord_bot.frontend import DiscordStart
from gustav_voice_code_voice_client import downloader, logs, settings
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.config import ComponentConfig, ConfigError
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.plan import ModelPlan


@pytest.fixture(autouse=True)
def log() -> Iterator[None]:
    logs.setup(log_file=None)
    yield


IDS: dict[str, JsonValue] = {"discord.guild_id": 1, "discord.voice_channel_id": 2, "discord.text_channel_id": 3,
                             "discord.allowed_user_ids": ["7"]}
USER = "user-1"          # DISCORD_USER of the tests


def bot_config(tmp_path: Path) -> ComponentConfig:
    """The configuration of discord_bot with the values that a host gives in discord.yaml."""
    local = tmp_path / "discord.yaml"
    conf = bot_settings.config(local_path=local).conf
    for key, value in {"discord.user": USER, **IDS}.items():
        conf.set(key, value)
    return bot_settings.config(local_path=local)


def test_pack() -> None:
    lines = ["a" * 1500, "b" * 600, "c" * 10, "d" * 4500]
    out = messages.pack(lines)
    assert all(len(m) <= 2000 for m in out)
    assert out[0] == "a" * 1500
    assert out[1] == "b" * 600 + "\n" + "c" * 10
    assert "".join(out[2:]) == "d" * 4500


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


def test_the_front_end_opens_no_conversation_before_it_runs(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> list[str]:
        point_settings_at(tmp_path=tmp_path)
        client = VoiceClient(conf=settings.load(local_path=None), creds=CREDENTIALS, store=store,
                             engines=fake_engines())
        DiscordStart().open(client=client, config=bot_config(tmp_path=tmp_path), web=None, store=store,
                            vault=CREDENTIALS.vault)
        try:
            await asyncio.to_thread(client.load_models)
            return [conversation.key for conversation in client.conversations()]
        finally:
            await client.close()

    assert asyncio.run(scenario()) == []      # the models are in memory before the conversation opens


def test_a_front_end_that_stops_before_its_run_makes_no_bot(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario() -> tuple[int, list[str]]:
        point_settings_at(tmp_path=tmp_path)
        client = VoiceClient(conf=settings.load(local_path=None), creds=CREDENTIALS, store=store,
                             engines=fake_engines())
        front = DiscordStart().open(client=client, config=bot_config(tmp_path=tmp_path), web=None, store=store,
                                    vault=CREDENTIALS.vault)
        try:
            await front.stop()
            code = await asyncio.wait_for(front.run(), timeout=5)
        finally:
            await client.close()
        return code, [conversation.key for conversation in client.conversations()]

    code, opened = asyncio.run(scenario())
    assert code == 0 and opened == []                        # the run made no bot: the bot opens the conversation


def test_model_plan(tmp_path: Path) -> None:
    conf = settings.load(local_path=None)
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

def test_discord_bot_has_its_own_default_file_and_its_own_local_file(tmp_path: Path) -> None:
    local = tmp_path / "discord.yaml"
    local.write_text("discord:\n  typed_mode: voice\n  guard_enabled: true\n", encoding="utf-8")
    config = bot_settings.config(local_path=local)
    conf = config.conf
    assert config.name == "discord" and conf.local_path == local
    assert conf.get("discord.typed_mode") == "voice" and conf.get("discord.guard_enabled") is True
    assert conf.get("discord.watchdog.heartbeat_s") == 60 and conf.get("discord.outputs.text.gap_s") == 0.0
    assert conf.get("server.client_id", None) is None                     # a key of voice_client is not here
    assert conf.get("discord.bot_token") == {"system": "", "key": "token", "env": "GUSTAV_VOICE_CODE_DISCORD_BOT_TOKEN"}
    conf.set("discord.watchdog.voice_rejoin_s", 20)
    text = local.read_text(encoding="utf-8")
    assert "voice_rejoin_s: 20" in text and "typed_mode: voice" in text
    assert bot_settings.applies_at_restart("discord.guild_id")
    assert not bot_settings.applies_at_restart("discord.watchdog.x")
    assert not bot_settings.applies_at_restart("discord.outputs.text.gap_s")
    assert not bot_settings.applies_at_restart("discord.guard_enabled")
    with pytest.raises(ConfigError, match="true or false"):
        conf.set("discord.guard_enabled", "yes")
    with pytest.raises(ConfigError):
        conf.set("discord.outputs.text.gap_s", 11.0)


def test_the_discord_guard_is_off_by_default_and_a_key_in_a_wrong_place_is_not_used(tmp_path: Path) -> None:
    local = tmp_path / "discord.yaml"
    local.write_text("discord:\n  heartbeat_s: 30\nwatchdog:\n  heartbeat_s: 30\nguard:\n  enabled: true\n"
                     "outputs:\n  text:\n    gap_s: 1.0\n", encoding="utf-8")
    conf = bot_settings.config(local_path=local).conf
    assert conf.get("discord.guard_enabled") is False and conf.get("discord.watchdog.heartbeat_s") == 60
    assert conf.unknown_keys == ["discord.heartbeat_s", "watchdog.heartbeat_s", "guard.enabled", "outputs.text.gap_s"]


def test_the_start_needs_the_user_and_each_discord_id_of_the_host(tmp_path: Path) -> None:
    local = tmp_path / "discord.yaml"
    conf = bot_settings.config(local_path=local).conf          # the committed defaults give no ID and no user
    assert conf.get("discord.user") == "" and conf.get("discord.allowed_user_ids") == []
    with pytest.raises(ConfigError, match="discord.user is empty: give the username of the front end in .*discord.yaml"):
        DiscordStart().check(conf=conf)
    conf.set("discord.user", "owner_1-a")
    with pytest.raises(ConfigError, match=", ".join(IDS)):
        DiscordStart().check(conf=conf)
    for key, value in IDS.items():
        with pytest.raises(ConfigError, match=key):
            bot_settings.check_front_end(conf=conf)
        conf.set(key, value)
    DiscordStart().check(conf=conf)
    assert bot_settings.username(conf=bot_settings.config(local_path=local).conf) == "owner_1-a"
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
