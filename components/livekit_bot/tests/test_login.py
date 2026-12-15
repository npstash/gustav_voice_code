"""Functional tests of the login endpoint of livekit_bot, with a fake room server and a fake user store."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import jwt
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from fake_livekit import API_SECRET, BotRig, make_bot_rig
from maya_auth import CredentialStore

from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.jsontypes import JsonObject, JsonValue

OWNER = "user-1"
type Client = TestClient[web.Request, web.Application]


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[BotRig, Client], Awaitable[None]],
        changes: dict[str, JsonValue] | None = None) -> list[str]:
    lines: list[str] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(f"{record.levelname} {record.getMessage()}")

    async def main() -> None:
        rig = await make_bot_rig(tmp_path=tmp_path, store=store, changes=changes)
        handler = Collector(level=logging.INFO)
        logging.getLogger(logs.ROOT).addHandler(handler)
        client = TestClient(TestServer(rig.bot.endpoint.app()))
        await client.start_server()
        try:
            await scenario(rig, client)
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
            await client.close()
            await rig.close()

    asyncio.run(main())
    return lines


async def login(client: Client, user: str, password: str) -> tuple[int, JsonObject, str | None]:
    response = await client.post("/v1/login", json={"user": user, "password": password})
    body = await response.json()
    assert isinstance(body, dict)
    return response.status, body, response.headers.get("Retry-After")


def test_a_login_gives_the_address_the_room_and_a_token_for_this_room_only(tmp_path: Path,
                                                                          store: CredentialStore) -> None:
    tokens: list[str] = []

    async def scenario(rig: BotRig, client: Client) -> None:
        status, body, _ = await login(client, OWNER, "password-1")
        assert status == 200 and set(body) == {"url", "room", "identity", "token", "expires_in_s"}
        assert (body["url"], body["room"], body["identity"], body["expires_in_s"]) == (
            "wss://livekit.example.org", f"voice_code.{OWNER}", OWNER, 60)
        tokens.append(str(body["token"]))
        claims = jwt.decode(tokens[0], API_SECRET, algorithms=["HS256"])
        assert claims["sub"] == OWNER and claims["video"]["room"] == f"voice_code.{OWNER}"
        assert rig.server.joins == [f"voice_code.{OWNER}"]          # livekit_bot joined the room of the user
        assert rig.bot.connection_of(user=OWNER).administrator
        await login(client, OWNER, "password-1")
        assert rig.server.joins == [f"voice_code.{OWNER}"]          # it is in the room already: no second join

        wrong = await login(client, OWNER, "a wrong password")
        unknown = await login(client, "nobody", "password-1")
        assert wrong[0] == unknown[0] == 401 and wrong[1] == unknown[1]           # one answer for both
        assert wrong[1]["error"] == "invalid_login"

        for payload in (b"not json", b'{"user": "user-1"}', b'{"user": "Not A User", "password": "password-1"}',
                        b'{"user": "user-1", "password": "' + b"x" * 5000 + b'"}', b"[1]"):
            response = await client.post("/v1/login", data=payload)
            body = await response.json()
            assert (response.status, body["error"]) == (400, "bad_request"), payload[:30]
        assert (await client.get("/v1/login")).status == 405 and (await client.post("/v1/other")).status == 404

        rig.users.broken = True                                      # the user store is not readable
        assert (await login(client, OWNER, "password-1"))[:2] == (
            503, {"error": "unavailable", "message": "The service is not available."})
        rig.users.broken = False
        rig.server.down = True                                       # no connection to the LiveKit server
        status, body, _ = await login(client, "user-2", "password-2")
        assert (status, body["error"]) == (503, "unavailable")

    lines = run(tmp_path, store, scenario)
    assert f"INFO Login of {OWNER}" in lines and f"INFO Login of {OWNER} failed" in lines
    text = "\n".join(lines)
    assert "password-1" not in text and "a wrong password" not in text and tokens[0] not in text


def test_failed_logins_block_a_user_id_also_for_the_right_password(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        for _ in range(2):
            assert (await login(client, OWNER, "wrong"))[0] == 401
        assert (await login(client, OWNER, "password-1"))[0] == 200     # a login that succeeds: the count is 0
        for _ in range(3):
            assert (await login(client, OWNER, "wrong"))[0] == 401      # the failed login number 3 starts the block
        for password in ("password-1", "wrong"):
            status, body, retry_after = await login(client, OWNER, password)
            assert (status, body["error"]) == (429, "blocked")
            assert retry_after is not None and 0 < int(retry_after) <= 60 and body["retry_after_s"] == int(retry_after)
        for _ in range(4):
            assert (await client.post("/v1/login", data=b"not json")).status == 400   # no failed login is counted
        for _ in range(3):
            assert (await login(client, "nobody", "wrong"))[0] == 401   # an unknown user ID is counted too
        assert (await login(client, "nobody", "wrong"))[0] == 429
        assert (await login(client, "user-2", "password-2"))[0] == 200  # another user ID is not blocked

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 3, "login.block_min": 1.0})
    assert lines.count(f"WARNING Login of {OWNER} is blocked: too many failed logins") == 1
    assert "WARNING Login of nobody is blocked: too many failed logins" in lines


def test_the_endpoint_listens_on_each_address_that_is_available(tmp_path: Path, store: CredentialStore) -> None:
    import aiohttp

    async def scenario(rig: BotRig, client: Client) -> None:
        # 192.0.2.1 is no address of this machine, as a Docker bridge that does not exist.
        await rig.bot.endpoint.start(addresses=["127.0.0.1", "192.0.2.1"], port=38998)
        async with aiohttp.ClientSession() as session:
            async with session.post("http://127.0.0.1:38998/v1/login",
                                    json={"user": OWNER, "password": "password-1"}) as response:
                assert response.status == 200

    lines = run(tmp_path, store, scenario)
    assert "INFO Login endpoint listens on 127.0.0.1:38998" in lines
    assert any(line.startswith("WARNING Login endpoint: no listen on 192.0.2.1:38998") for line in lines)
