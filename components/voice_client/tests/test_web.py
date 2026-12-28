"""CI tests of the web server of the process."""
import asyncio
import logging
import socket

import aiohttp
import pytest
from aiohttp import web

from gustav_voice_code_voice_client.addresses import networks
from gustav_voice_code_voice_client.login_limit import RefusedLoginLog
from gustav_voice_code_voice_client.web import BodyRefusedError, WebServer, read_body

SMALL = 100


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def echo(request: web.Request) -> web.Response:
    try:
        body = await read_body(request, size_max=SMALL, timeout_s=0.3)
    except BodyRefusedError as exc:
        response = web.Response(status=400, text=f"the body {exc}")
        response.force_close()
        return response
    return web.Response(body=body)


async def broken(request: web.Request) -> web.Response:
    raise RuntimeError("hunter2")


def server(trusted: list[str] | None = None, idle_timeout_s: float = 15, listen_retry_s: float = 0.1) -> WebServer:
    made = WebServer(trusted_proxies=networks(values=trusted or []), refused=RefusedLoginLog(lines=5, interval_s=0.2),
                     idle_timeout_s=idle_timeout_s, listen_retry_s=listen_retry_s)

    async def address(request: web.Request) -> web.Response:
        return web.Response(text=str(made.address_of(request)))

    made.add_routes([web.post("/echo", echo), web.post("/broken", broken), web.get("/address", address)])
    return made


async def raw(port: int, request: bytes) -> bytes:
    """Send bytes and close the sending side. Return the answer."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    writer.write_eof()
    answer = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return answer


def test_the_server_opens_each_address_that_is_available_and_the_other_ones_later(
        caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> None:
        taken = socket.socket()
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = int(taken.getsockname()[1])
        made = server()
        await made.start(addresses=["127.0.0.1"], port=port)             # no error: another front end can run
        await asyncio.sleep(0.25)
        taken.close()
        async with aiohttp.ClientSession() as session, asyncio.timeout(5):
            while True:
                await asyncio.sleep(0.05)
                try:
                    async with session.post(f"http://127.0.0.1:{port}/echo", data=b"x") as response:
                        assert await response.read() == b"x"
                        break
                except aiohttp.ClientConnectionError:
                    continue
        await made.stop()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    lines = [record.getMessage() for record in caplog.records]
    assert sum("no listen on 127.0.0.1" in line for line in lines) == 1  # one line, not one for each try
    assert any(line.startswith("Web server listens on 127.0.0.1") for line in lines)


def test_the_start_fails_when_each_front_end_needs_the_server_and_no_address_is_available() -> None:
    async def scenario() -> None:
        alone, one = server(), server()
        with pytest.raises(OSError, match="listens on no address"):
            await alone.start(addresses=["192.0.2.1"], port=free_port(), needed=True)
        await alone.stop()
        await one.start(addresses=["127.0.0.1", "192.0.2.1"], port=free_port(), needed=True)     # one is enough
        await one.stop()

    asyncio.run(scenario())


def test_a_body_that_is_too_large_or_does_not_end_is_refused_and_its_connection_closes() -> None:
    async def scenario() -> None:
        made, port = server(), free_port()
        await made.start(addresses=["127.0.0.1"], port=port)
        head = b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n"
        large = await raw(port, head % (SMALL + 1) + b"x" * (SMALL + 1))
        assert large.startswith(b"HTTP/1.1 400") and b"too large" in large
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(head % 50 + b"a part")
        slow = await asyncio.wait_for(reader.read(), 5)                  # to the end: the server closes
        writer.close()
        assert slow.startswith(b"HTTP/1.1 400") and b"not complete" in slow
        await made.stop()

    asyncio.run(scenario())


def test_a_connection_with_no_complete_request_closes_after_a_time() -> None:
    async def scenario() -> None:
        made, port = server(idle_timeout_s=0.3), free_port()
        await made.start(addresses=["127.0.0.1"], port=port)
        for start in (b"POST /echo HTTP/1.1\r\nHost: x\r\n", b""):       # a part of the headers; nothing
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(start)
            assert await asyncio.wait_for(reader.read(), 3) == b""
            writer.close()
        await made.stop()

    asyncio.run(scenario())


def test_a_request_that_is_not_readable_or_fails_writes_no_text_of_it(caplog: pytest.LogCaptureFixture,
                                                                    capfd: pytest.CaptureFixture[str]) -> None:
    async def scenario() -> None:
        made, port = server(), free_port()
        await made.start(addresses=["127.0.0.1"], port=port)
        head = b"POST /echo HTTP/1.1\r\nHost: x\r\n"
        for _ in range(10):
            await raw(port, head + b"Content-Length: 100\r\n\r\nhunter2")
            await raw(port, head + b"Content-Encoding: gzip\r\nContent-Length: 12\r\n\r\nhunter2horse")
            await raw(port, b"hunter2 horse\r\n\r\n")
            await raw(port, head + b"Content-Length: hunter2\r\n\r\n")
        answer = await raw(port, b"POST /broken HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
        assert answer.startswith(b"HTTP/1.1 500") and b"hunter2" not in answer
        await asyncio.sleep(0.3)
        await made.stop()

    asyncio.run(scenario())
    output = capfd.readouterr()
    text = caplog.text + output.out + output.err
    assert "hunter2" not in text and "Traceback" not in text
    assert "more refused logins" in text


def test_the_address_of_a_client_comes_only_from_a_trusted_proxy() -> None:
    async def scenario() -> None:
        for trusted, header, expected in (([], None, "127.0.0.1"), ([], "198.51.100.1", "None"),
                                          (["127.0.0.1"], "6.6.6.6, 198.51.100.1", "198.51.100.1"),
                                          (["127.0.0.1"], None, "None")):
            made, port = server(trusted=trusted), free_port()
            await made.start(addresses=["127.0.0.1"], port=port)
            async with aiohttp.ClientSession() as session:
                async with session.get(f"http://127.0.0.1:{port}/address",
                                       headers={"X-Forwarded-For": header} if header else {}) as response:
                    assert await response.text() == expected, (trusted, header)
            await made.stop()

    asyncio.run(scenario())
