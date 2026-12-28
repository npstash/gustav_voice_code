"""Functional tests of the login endpoint of livekit_bot, with a fake room server and the accounts of the database."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import jwt
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from fake_livekit import API_SECRET, USER_PASSWORD, BotRig, make_bot_rig
from maya_creds import CredentialStore
from postgres_server import PostgresServer

from gustav_voice_code_livekit_bot import messages
from gustav_voice_code_livekit_bot.connection import FRONT_END
from gustav_voice_code_livekit_bot.messages import RpcRefused
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.users import SessionEndedError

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
        client = TestClient(TestServer(rig.rig.client.web.app))
        await client.start_server()
        try:
            await scenario(rig, client)
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
            await client.close()
            await rig.close()

    asyncio.run(main())
    return lines


async def login(client: Client, user: str, password: str,
                address: str | None = None) -> tuple[int, JsonObject, str | None]:
    headers = {"X-Forwarded-For": address} if address is not None else {}
    response = await client.post("/v1/login", json={"username": user, "password": password}, headers=headers)
    body = await response.json()
    assert isinstance(body, dict)
    return response.status, body, response.headers.get("Retry-After")


def test_a_login_gives_a_session_the_room_and_a_token_for_this_room_only(tmp_path: Path,
                                                                         store: CredentialStore) -> None:
    secrets: list[str] = []

    async def scenario(rig: BotRig, client: Client) -> None:
        user_id = rig.user_id(OWNER)
        room = f"voice_code.{user_id}"
        status, body, _ = await login(client, OWNER, USER_PASSWORD)
        assert status == 200 and set(body) == {"url", "room", "identity", "token", "session", "expires_in_s"}
        assert (body["url"], body["room"], body["identity"], body["expires_in_s"]) == (
            "wss://livekit.example.org", room, user_id, 60)
        secrets.extend([str(body["token"]), str(body["session"])])
        claims = jwt.decode(secrets[0], API_SECRET, algorithms=["HS256"])
        assert claims["sub"] == user_id and claims["video"]["room"] == room
        assert rig.rig.client.users.session(session_id=secrets[1], front_end=FRONT_END).user_id == user_id
        assert rig.server.joins == [room]                           # livekit_bot joined the room of the user
        again = (await login(client, OWNER, USER_PASSWORD))[1]
        assert again["session"] != secrets[1]
        assert rig.server.joins == [room]                           # it is in the room already: no second join

        wrong = await login(client, OWNER, "a wrong password")
        unknown = await login(client, "nobody", USER_PASSWORD)
        assert wrong[0] == unknown[0] == 401 and wrong[1] == unknown[1]           # one answer for both
        assert wrong[1]["error"] == "invalid_login"

    lines = run(tmp_path, store, scenario)
    assert f"INFO Login of {OWNER} at livekit" in lines and f"INFO Login of {OWNER} failed" in lines
    text = "\n".join(lines)
    for secret in (USER_PASSWORD, "a wrong password", *secrets):
        assert secret not in text


def test_a_login_that_is_not_valid_is_refused_and_not_counted(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        for payload in (b"not json", b'{"username": "user-1"}', b'{"username": "Not A User", "password": "x"}',
                        b'{"username": "user-1", "password": "' + b"x" * 5000 + b'"}', b"[1]", b"\xff"):
            response = await client.post("/v1/login", data=payload)
            body = await response.json()
            assert (response.status, body["error"]) == (400, "bad_request"), payload[:30]
        assert (await client.get("/v1/login")).status == 405 and (await client.post("/v1/other")).status == 404
        # Half of a surrogate pair is a wrong password.
        response = await client.post("/v1/login", data=b'{"username": "user-1", "password": "half \\ud83d"}')
        assert response.status == 401
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200

    run(tmp_path, store, scenario, changes={"login.attempts_max": 2})


def test_failed_logins_block_the_address_that_the_trusted_proxy_gives(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        stranger, other = "203.0.113.5", "198.51.100.7"
        for _ in range(3):
            assert (await login(client, OWNER, "wrong", stranger))[0] == 401
        status, body, retry_after = await login(client, OWNER, USER_PASSWORD, stranger)
        assert (status, body["error"]) == (429, "blocked")                       # also the right password
        assert retry_after is not None and 0 < int(retry_after) <= 60 and body["retry_after_s"] == int(retry_after)
        assert (await login(client, OWNER, USER_PASSWORD, other))[0] == 200

    run(tmp_path, store, scenario, changes={"login.attempts_max": 3, "login.block_min": 1.0,
                                            "web.trusted_proxies": ["127.0.0.1"]})


def test_a_login_without_a_room_or_without_the_database_gives_no_session(
        tmp_path: Path, store: CredentialStore, database: PostgresServer) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        users = rig.rig.client.users
        rig.server.down = True
        status, body, _ = await login(client, OWNER, USER_PASSWORD)
        assert (status, body["error"]) == (503, "unavailable")
        assert users.sessions(user_id=rig.user_id(OWNER)) == []
        rig.server.down = False
        await asyncio.to_thread(database.stop)
        try:
            assert (await login(client, OWNER, USER_PASSWORD))[:2] == (
                503, {"error": "unavailable", "message": "The service is not available."})
        finally:
            await asyncio.to_thread(database.start)
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200

    run(tmp_path, store, scenario)


def test_a_session_with_no_hello_ends_after_a_time_and_hello_keeps_it(tmp_path: Path, store: CredentialStore,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        monkeypatch.setattr(rig.bot.endpoint, "_session_wait_s", 0.3)
        users = rig.rig.client.users
        unused = str((await login(client, OWNER, USER_PASSWORD))[1]["session"])
        await asyncio.sleep(0.5)
        with pytest.raises(SessionEndedError):
            users.session(session_id=unused, front_end=FRONT_END)
        rig.server.app_join(user=OWNER)
        with pytest.raises(RpcRefused) as refused:
            await rig.server.call(user=OWNER, method=messages.HELLO, body={"protocol": 1, "session": unused})
        assert refused.value.code == messages.SESSION_ENDED
        used = str((await login(client, OWNER, USER_PASSWORD))[1]["session"])
        rig.server.app_join(user=OWNER)
        await rig.server.call(user=OWNER, method=messages.HELLO, body={"protocol": 1, "session": used})
        await asyncio.sleep(0.5)
        assert not users.session(session_id=used, front_end=FRONT_END).ended

    run(tmp_path, store, scenario)
