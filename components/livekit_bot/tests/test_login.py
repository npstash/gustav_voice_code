"""Functional tests of the login endpoint of livekit_bot, with a fake room server and a fake user store."""
import asyncio
import logging
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path

import aiohttp
import jwt
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from fake_livekit import API_SECRET, BotRig, make_bot_rig
from maya_auth import CredentialStore
from secrets_rig import CREDENTIALS

from gustaw_voice_code_livekit_bot.frontend import LivekitBot
from gustaw_voice_code_livekit_bot.login import RefusedLoginLog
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


def test_the_endpoint_listens_on_each_address_that_is_available(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        # 192.0.2.1 is no address of this machine, as a Docker bridge that does not exist.
        await rig.bot.endpoint.start(addresses=["127.0.0.1", "192.0.2.1"], port=38998)
        async with aiohttp.ClientSession() as session:
            async with session.post("http://127.0.0.1:38998/v1/login",
                                    json={"user": OWNER, "password": "password-1"}) as response:
                assert response.status == 200

    lines = run(tmp_path, store, scenario)
    assert "INFO Login endpoint listens on 127.0.0.1:38998" in lines
    assert any(line.startswith("ERROR Login endpoint: no listen on 192.0.2.1:38998") for line in lines)


def test_livekit_bot_alone_without_a_login_address_ends_with_an_error(tmp_path: Path, store: CredentialStore) -> None:
    """No other front end runs: Docker starts the process again."""
    async def scenario(rig: BotRig, client: Client) -> None:
        with pytest.raises(OSError, match="listens on no address"):
            await rig.bot.endpoint.start(addresses=["192.0.2.1"], port=38994, needed=True)
        await rig.bot.endpoint.stop()
        await rig.bot.endpoint.start(addresses=["127.0.0.1", "192.0.2.1"], port=38994, needed=True)   # one is enough
        alone = LivekitBot(rig.rig.client, CREDENTIALS, store, server=rig.server, users=rig.users, alone=True)
        with pytest.raises(OSError, match="listens on no address"):
            await alone.run()

    run(tmp_path, store, scenario, changes={"login.listen": ["192.0.2.1"]})


def test_a_flood_of_refused_logins_gives_a_few_log_lines_and_a_number(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rig.bot.endpoint._refused = RefusedLoginLog(lines=5, interval_s=0.4)
        for number in range(120):
            await login(client, f"random-{number % 40}", "wrong")           # failed logins, blocks and refused ones
        for _ in range(5):
            assert (await login(client, OWNER, "wrong"))[0] == 401
        assert (await login(client, OWNER, "password-1"))[0] == 429
        await asyncio.sleep(1.0)

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 5})
    written = [line for line in lines if "Login of" in line]
    assert len(written) <= 6
    # The block of a user that exists is always in the log.
    assert written.count(f"WARNING Login of {OWNER} is blocked: too many failed logins") == 1
    numbers = [int(line.split("Login endpoint: ")[1].split(" ")[0]) for line in lines if "more refused logins" in line]
    assert numbers and sum(numbers) >= 120                                   # each other one is counted


def test_a_body_that_does_not_end_is_refused_after_a_time(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rig.bot.endpoint._body_timeout_s = 0.3
        await rig.bot.endpoint.start(addresses=["127.0.0.1"], port=38995)
        reader, writer = await asyncio.open_connection("127.0.0.1", 38995)
        writer.write(b"POST /v1/login HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                     b"Content-Length: 100\r\n\r\n{\"user\": ")
        answer = await asyncio.wait_for(reader.read(), 5)                    # to the end: the server closes
        writer.close()
        assert answer.startswith(b"HTTP/1.1 400") and b"bad_request" in answer
        assert (await login(client, OWNER, "password-1"))[0] == 200

    run(tmp_path, store, scenario)


async def raw(request: bytes) -> bytes:
    """Send bytes and close the sending side. Return the answer."""
    reader, writer = await asyncio.open_connection("127.0.0.1", 38993)
    writer.write(request)
    writer.write_eof()
    answer = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return answer


def test_requests_that_are_not_readable_write_no_traceback_and_no_text_of_them(
        tmp_path: Path, store: CredentialStore, capfd: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rig.bot.endpoint._refused = RefusedLoginLog(lines=5, interval_s=0.4)
        await rig.bot.endpoint.start(addresses=["127.0.0.1"], port=38993)
        head = b"POST /v1/login HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
        for _ in range(10):
            await raw(head + b"Content-Length: 100\r\n\r\n{\"password\": \"hunter2")                # ends in the body
            answer = await raw(head + b"Content-Encoding: gzip\r\nContent-Length: 12\r\n\r\nhunter2horse")
            assert answer.startswith(b"HTTP/1.1 400")
            await raw(b"hunter2 horse\r\n\r\n")                                                     # no HTTP
            await raw(head + b"hunter2 horse\r\n\r\n")                                              # a bad header
            await raw(head + b"Content-Length: hunter2\r\n\r\n")
        rig.users.broken_with = RuntimeError("hunter2")                                             # an own error
        body = b'{"user": "user-1", "password": "hunter2"}'
        answer = await raw(head + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
        assert answer.startswith(b"HTTP/1.1 500") and b"hunter2" not in answer
        rig.users.broken_with = None
        await asyncio.sleep(0.6)
        assert (await login(client, OWNER, "password-1"))[0] == 200

    lines = run(tmp_path, store, scenario)
    written = [line for line in lines if "is not readable" in line or "a request failed" in line]
    assert 1 <= len(written) <= 5
    assert any("more refused logins" in line for line in lines)
    output = capfd.readouterr()
    text = "\n".join(lines) + output.out + output.err + caplog.text         # caplog: the loggers of each library
    assert "Traceback" not in text and "hunter2" not in text


def test_half_of_a_surrogate_pair_in_a_login_is_a_wrong_password(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        response = await client.post("/v1/login", data=b'{"user": "user-1", "password": "half \\ud83d"}')
        assert response.status == 401

    run(tmp_path, store, scenario)


def test_livekit_bot_runs_without_its_login_address_and_opens_it_later(tmp_path: Path,
                                                                      store: CredentialStore) -> None:
    """An address that is not available must not end the process: the other front end runs in it."""
    async def scenario(rig: BotRig, client: Client) -> None:
        taken = socket.socket()
        taken.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        taken.bind(("127.0.0.1", 38996))
        taken.listen()
        rig.bot.endpoint._listen_retry_s = 0.1
        running = asyncio.get_running_loop().create_task(rig.bot.run())
        await asyncio.sleep(0.5)
        assert not running.done()
        taken.close()
        async with aiohttp.ClientSession() as session:
            for _ in range(50):
                await asyncio.sleep(0.1)
                try:
                    async with session.post("http://127.0.0.1:38996/v1/login",
                                            json={"user": OWNER, "password": "password-1"}) as response:
                        assert response.status == 200
                        break
                except aiohttp.ClientConnectionError:
                    continue
            else:
                raise AssertionError("the endpoint did not open the address")
        await rig.bot.stop()
        assert await running == 0

    lines = run(tmp_path, store, scenario, changes={"login.port": 38996})
    assert sum("ERROR Login endpoint: no listen on 127.0.0.1:38996" in line for line in lines) == 1
    assert "INFO Login endpoint listens on 127.0.0.1:38996" in lines
