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
from maya_creds import CredentialStore
from secrets_rig import CREDENTIALS

from gustav_voice_code_livekit_bot.frontend import LivekitBot
from gustav_voice_code_livekit_bot.login import RefusedLoginLog
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue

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


# The test client is a trusted proxy: the header X-Forwarded-For of a test gives the address of its login.
PROXY: dict[str, JsonValue] = {"login.trusted_proxies": ["127.0.0.1"]}


async def login(client: Client, user: str, password: str,
                address: str | None = None) -> tuple[int, JsonObject, str | None]:
    headers = {"X-Forwarded-For": address} if address is not None else {}
    response = await client.post("/v1/login", json={"user": user, "password": password}, headers=headers)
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


def test_failed_logins_block_their_address_for_each_user_id_and_no_other_address(tmp_path: Path,
                                                                                 store: CredentialStore) -> None:
    stranger, other, third, fourth = "203.0.113.5", "198.51.100.7", "198.51.100.8", "198.51.100.9"

    async def scenario(rig: BotRig, client: Client) -> None:
        for _ in range(2):
            assert (await login(client, OWNER, "wrong", stranger))[0] == 401
        assert (await login(client, OWNER, "password-1", stranger))[0] == 200    # it changes no count
        for _ in range(4):
            assert (await client.post("/v1/login", data=b"not json")).status == 400   # no failed login is counted
        assert (await login(client, OWNER, "wrong", stranger))[0] == 401         # the failed login number 3
        for user, password in ((OWNER, "password-1"), (OWNER, "wrong"), ("user-2", "password-2"), ("nobody", "x")):
            status, body, retry_after = await login(client, user, password, stranger)
            assert (status, body["error"]) == (429, "blocked")                   # each user ID, also the right one
            assert retry_after is not None and 0 < int(retry_after) <= 60 and body["retry_after_s"] == int(retry_after)
        assert (await login(client, OWNER, "password-1", other))[0] == 200       # the user is not blocked
        # A user ID that exists and one that does not exist get the same answers.
        answers = [[(await login(client, user, "wrong", address))[:2] for _ in range(4)]
                   for user, address in ((OWNER, third), ("nobody", fourth))]
        assert answers[0] == answers[1] and [status for status, _ in answers[0]] == [401, 401, 401, 429]

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 3, "login.block_min": 1.0, **PROXY})
    assert lines.count(f"WARNING Logins from {stranger} are blocked: too many failed logins") == 1
    assert not any("is limited" in line for line in lines)


def test_many_addresses_limit_a_user_id_to_its_known_addresses(tmp_path: Path, store: CredentialStore) -> None:
    home, new = "192.0.2.10", "192.0.2.99"

    async def scenario(rig: BotRig, client: Client) -> None:
        rig.bot.endpoint._refused = RefusedLoginLog(lines=50)
        assert (await login(client, OWNER, "password-1", home))[0] == 200        # a known address of the user
        for number in range(6):                                                  # two failed logins of each address
            assert (await login(client, OWNER, "wrong", f"203.0.113.{number // 2}"))[0] == 401
        status, body, retry_after = await login(client, OWNER, "password-1", new)
        assert (status, body["error"]) == (429, "blocked") and retry_after is not None   # also the right password
        assert (await login(client, OWNER, "password-1", home))[0] == 200        # the known address is not limited
        assert (await login(client, OWNER, "wrong", home))[0] == 401
        assert (await login(client, "user-2", "password-2", new))[0] == 200      # another user ID is not limited
        for number in range(6):
            assert (await login(client, "hunter2horse", "wrong", f"198.51.100.{number // 2}"))[0] == 401
        unknown = await login(client, "hunter2horse", "wrong", new)              # the answer of a user that exists
        assert (unknown[0], unknown[1]["error"], unknown[1]["message"]) == (status, body["error"], body["message"])

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 3, "login.user_attempts_max": 6,
                                                    "login.block_min": 1.0, **PROXY})
    limited = "is limited to its known addresses: too many failed logins"
    assert lines.count(f"WARNING Login of {OWNER} {limited}") == 1
    assert f"WARNING Login of an unknown user ID {limited}" in lines
    assert not any("Logins from" in line for line in lines)                      # no address got its number


def test_the_log_gets_no_unknown_user_id_and_an_address_only_at_the_start_of_its_block(
        tmp_path: Path, store: CredentialStore) -> None:
    """A person can type the password into the field of the user ID."""
    address = "203.0.113.77"

    async def scenario(rig: BotRig, client: Client) -> None:
        assert (await login(client, OWNER, "wrong", address))[0] == 401
        for _ in range(2):
            assert (await login(client, "hunter2horse", "wrong", address))[0] == 401
        assert (await login(client, "hunter2horse", "wrong", address))[0] == 429
        assert (await login(client, OWNER, "password-1", "198.51.100.1"))[0] == 200

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 3, **PROXY})
    text = "\n".join(lines)
    assert "hunter2horse" not in text
    assert lines.count("INFO Login of an unknown user ID failed") == 2 and f"INFO Login of {OWNER} failed" in lines
    assert any(line.startswith("INFO Login of an unknown user ID refused: blocked for") for line in lines)
    assert [line for line in lines if address in line] == [
        f"WARNING Logins from {address} are blocked: too many failed logins"]
    assert "198.51.100.1" not in text


@pytest.mark.parametrize("trusted", [False, True])
def test_a_login_whose_client_address_is_not_known_blocks_no_address(tmp_path: Path, store: CredentialStore,
                                                                     trusted: bool) -> None:
    """A proxy that the configuration does not name, or a proxy that gives no address of a client: the failed
    logins of one client must not block each client."""
    header = "hunter2, 127.0.0.1" if trusted else "203.0.113.5"      # only the trusted proxy; a header not trusted

    async def scenario(rig: BotRig, client: Client) -> None:
        rig.bot.endpoint._refused = RefusedLoginLog(lines=3, interval_s=0.3)
        for _ in range(5):                                           # more than LOGIN_ATTEMPTS_MAX
            assert (await login(client, "nobody", "wrong", header))[0] == 401
        assert (await login(client, OWNER, "password-1", header))[0] == 200      # no address is blocked
        for _ in range(6):
            assert (await login(client, OWNER, "wrong", header))[0] == 401
        assert (await login(client, OWNER, "password-1", header))[0] == 429      # the limit of the user ID stays,
        assert (await login(client, "user-2", "password-2", header))[0] == 200   # and the login made no known address
        await asyncio.sleep(0.8)                                     # an interval with no refused login ended
        assert (await login(client, "user-2", "wrong", header))[0] == 401        # the WARNING comes again
        if not trusted:
            for _ in range(3):                                       # without the header, the sender is the client
                assert (await login(client, "user-2", "wrong"))[0] == 401
            assert (await login(client, "user-2", "password-2"))[0] == 429

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 3, "login.user_attempts_max": 6,
                                                    **(PROXY if trusted else {})})
    cause = ("X-Forwarded-For of the trusted proxy 127.0.0.1 gives no address of a client; check login.trusted_proxies "
             "and the proxy") if trusted else "the sender 127.0.0.1 sent X-Forwarded-For and is not in login.trusted_proxies"
    warning = (f"WARNING Login endpoint: the address of a login is not known: {cause}. The block of an address does "
               "not apply to this login")
    assert lines.count(warning) == 3                                 # two of the first lines, and one later
    assert any("more refused logins" in line for line in lines)
    assert not any("hunter2" in line or "203.0.113.5" in line for line in lines)


def test_a_trusted_proxy_gives_the_address_and_one_ipv6_network_is_one_address(tmp_path: Path,
                                                                             store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        for number in range(3):                                      # three addresses of one network
            assert (await login(client, OWNER, "wrong", f"2001:db8:1:2:{number}::1"))[0] == 401
        assert (await login(client, OWNER, "password-1", "2001:db8:1:2:ffff::9"))[0] == 429
        assert (await login(client, OWNER, "password-1", "2001:db8:1:3::9"))[0] == 200       # another network
        # A client cannot give the last address of the header: the proxy adds it.
        for _ in range(3):
            assert (await login(client, OWNER, "wrong", "198.51.100.1, 203.0.113.9"))[0] == 401
        assert (await login(client, OWNER, "password-1", "198.51.100.2, 203.0.113.9"))[0] == 429
        assert (await login(client, OWNER, "password-1", "198.51.100.1"))[0] == 200

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 3, **PROXY})
    assert "WARNING Logins from 2001:db8:1:2::/64 are blocked: too many failed logins" in lines
    assert not any("is not known" in line for line in lines)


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
        for number in range(120):                                   # failed logins, blocks and refused ones
            await login(client, f"random-{number % 40}", "wrong", f"198.51.100.{number % 40}")
        for number in range(5):
            assert (await login(client, OWNER, "wrong", f"203.0.113.{number}"))[0] == 401
        assert (await login(client, OWNER, "password-1", "203.0.113.50"))[0] == 429
        await asyncio.sleep(1.0)

    lines = run(tmp_path, store, scenario, changes={"login.attempts_max": 2, "login.user_attempts_max": 5, **PROXY})
    written = [line for line in lines if "Login of" in line or "Logins from" in line]
    assert len(written) <= 6
    # The limit of a user that exists is always in the log.
    assert written.count(f"WARNING Login of {OWNER} is limited to its known addresses: too many failed logins") == 1
    numbers = [int(line.split("Login endpoint: ")[1].split(" ")[0]) for line in lines if "more refused logins" in line]
    assert numbers and sum(numbers) >= 120                                   # each other one is counted


def test_a_connection_with_no_complete_request_closes_after_a_time(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rig.bot.endpoint._idle_timeout_s = 0.3
        await rig.bot.endpoint.start(addresses=["127.0.0.1"], port=38992)
        for start in (b"POST /v1/login HTTP/1.1\r\nHost: x\r\n", b""):         # a part of the headers; nothing
            reader, writer = await asyncio.open_connection("127.0.0.1", 38992)
            writer.write(start)
            assert await asyncio.wait_for(reader.read(), 3) == b""             # the server closes; no answer
            writer.close()
        async with aiohttp.ClientSession() as session:                         # a slow login is not cut
            rig.server.hold_joins = asyncio.Event()
            asyncio.get_running_loop().call_later(0.8, rig.server.hold_joins.set)
            async with session.post("http://127.0.0.1:38992/v1/login",
                                    json={"user": OWNER, "password": "password-1"}) as response:
                assert response.status == 200

    run(tmp_path, store, scenario)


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

    lines = run(tmp_path, store, scenario, changes={"login.port": 38996, "login.listen": ["127.0.0.1"]})
    assert sum("ERROR Login endpoint: no listen on 127.0.0.1:38996" in line for line in lines) == 1
    assert "INFO Login endpoint listens on 127.0.0.1:38996" in lines
