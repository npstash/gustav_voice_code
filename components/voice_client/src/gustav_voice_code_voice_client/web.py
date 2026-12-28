"""The web server of the process: one HTTP server for the login endpoint of the app and for the administration
console. The reverse proxy gives the public HTTPS.

The server is public: the size and the time of a request body and the log lines of bad requests have a limit.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Sequence
from pathlib import Path

from aiohttp import web

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.addresses import FORWARDED_FOR, Network, client_address
from gustav_voice_code_voice_client.login_limit import RefusedLoginLog

log = logs.get("watchdog")

BODY_MAX = 256 * 1024              # WEB_BODY_MAX: the most bytes of a request body
BODY_TIMEOUT_S = 5.0               # WEB_BODY_TIMEOUT: the longest time to get a request body
IDLE_TIMEOUT_S = 15.0              # WEB_IDLE_TIMEOUT: a connection with no complete request closes after it
LINGER_S = 1.0                     # then the connection of a body that is not complete closes after this time
LISTEN_RETRY_S = 30.0              # WEB_LISTEN_RETRY: the interval of the tries to open an address


class BodyRefusedError(Exception):
    """The body of a request is too large, not complete or not readable. The connection must close."""


async def read_body(request: web.Request, *, size_max: int = BODY_MAX, timeout_s: float = BODY_TIMEOUT_S) -> bytes:
    """The body of a request, at most ``size_max`` bytes in ``timeout_s``. Raise BodyRefusedError."""
    try:
        async with asyncio.timeout(timeout_s):
            return await request.clone(client_max_size=size_max).read()
    except TimeoutError:
        raise BodyRefusedError("is not complete") from None
    except web.HTTPRequestEntityTooLarge:
        raise BodyRefusedError("is too large") from None
    except (web.RequestPayloadError, ConnectionError):
        raise BodyRefusedError("is not readable") from None


class _ServerLogger(logging.Logger):
    """The logger of the HTTP server. The text and the traceback of its errors can hold a part of a request: the
    log gets only the class and the place of an error, counted as a refused login."""

    def __init__(self, refused: RefusedLoginLog):
        super().__init__(name="web_server", level=logging.WARNING)
        self._refused = refused

    def handle(self, record: logging.LogRecord) -> None:
        error = record.exc_info[1] if record.exc_info else None
        if error is None:
            self._refused.write(logging.WARNING, "Web server: the HTTP server gave a message")
            return
        trace = error.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        place = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}" if trace is not None else "unknown"
        self._refused.write(logging.WARNING, "Web server: a request failed: %s at %s", type(error).__name__, place)


class WebServer:
    """The HTTP server. Each part of the process adds its routes before ``start``.

    ``trusted_proxies``: the proxies whose X-Forwarded-For header gives the address of a client.
    """

    def __init__(self, *, trusted_proxies: Sequence[Network], refused: RefusedLoginLog,
                 idle_timeout_s: float = IDLE_TIMEOUT_S, listen_retry_s: float = LISTEN_RETRY_S):
        self._trusted = list(trusted_proxies)
        self._refused = refused
        self._idle_timeout_s = idle_timeout_s
        self._listen_retry_s = listen_retry_s
        self._retry: asyncio.Task[None] | None = None
        self._runner: web.AppRunner | None = None
        self.app = web.Application(client_max_size=BODY_MAX)

    def add_routes(self, routes: Iterable[web.AbstractRouteDef]) -> None:
        self.app.router.add_routes(routes)

    def address_of(self, request: web.Request) -> str | None:
        """The address that counts for a login; None when the address of the client is not known."""
        found = client_address(peer=request.remote, forwarded=request.headers.getall(FORWARDED_FOR, []),
                               trusted=self._trusted)
        if found.address is None:
            # The sender is a proxy of the host, not a client: its address helps to correct the configuration.
            self._refused.write(logging.WARNING, "Web server: the address of a login is not known: %s. The "
                                "block of an address does not apply to this login", found.problem)
        return found.address

    async def start(self, addresses: Sequence[str], port: int, *, needed: bool = False) -> None:
        """Listen on each address. An address that is not available gives an ERROR; the server tries it again every
        WEB_LISTEN_RETRY. The process goes on: discord_bot does not need the server.

        ``needed``: each front end needs the server. Then OSError comes when no address is available.
        """
        runner = self._runner = web.AppRunner(self.app, access_log=None, lingering_time=LINGER_S,
                                              keepalive_timeout=self._idle_timeout_s,
                                              logger=_ServerLogger(refused=self._refused))
        await runner.setup()
        if self._trusted:
            log.info("Web server: %s of the proxies %s gives the address of a login", FORWARDED_FOR,
                     ", ".join(str(network) for network in self._trusted))
        else:
            log.info("Web server: no trusted proxy; the sender of each connection is the address of its login")
        errors: dict[str, str] = {}
        closed = await self._open(runner=runner, addresses=addresses, port=port, errors=errors)
        if needed and len(closed) == len(addresses):
            raise OSError("the web server listens on no address: " + "; ".join(errors.values()))
        if closed:
            self._retry = asyncio.get_running_loop().create_task(
                self._open_later(runner=runner, addresses=closed, port=port, errors=errors))

    async def _open(self, runner: web.AppRunner, addresses: Sequence[str], port: int,
                    errors: dict[str, str]) -> list[str]:
        """Open the addresses. Return the ones that are not available. ``errors``: the last reason of each one;
        the log gets a reason one time."""
        closed: list[str] = []
        for address in addresses:
            try:
                await web.TCPSite(runner, address, port).start()
                log.info("Web server listens on %s:%d", address, port)
            except OSError as exc:
                closed.append(address)
                if errors.get(address) != str(exc):
                    errors[address] = str(exc)
                    log.error("Web server: no listen on %s:%d: %s; the next try comes in %.0f s", address, port,
                              exc, self._listen_retry_s)
        return closed

    async def _open_later(self, runner: web.AppRunner, addresses: Sequence[str], port: int,
                          errors: dict[str, str]) -> None:
        while addresses:
            await asyncio.sleep(self._listen_retry_s)
            addresses = await self._open(runner=runner, addresses=addresses, port=port, errors=errors)

    async def stop(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None


__all__ = ["BODY_MAX", "BodyRefusedError", "WebServer", "read_body"]
