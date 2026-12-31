"""The restart of the LiveKit server after a change of the public address of the host.

The LiveKit server finds its public address only at its start. After a change it announces the old address, and no
app outside of the local network gets a media connection. The address of the host name of the public URL follows the
change. Thus a difference of the two addresses at a login shows that the server needs a restart.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from gustav_voice_code_voice_client import logs
from maya_hostops_client import AsyncHostOps, HostOpsError

from .addresses import Resolver, public, resolve
from .rooms import RoomLink

log = logs.get("watchdog")

ADDRESS_WAIT_S = 2.0         # LIVEKIT_ADDRESS_WAIT: the longest wait for each of the two addresses


class ServerRestart:
    """The check of the public address at each login, and the restart of the container of the LiveKit server."""

    def __init__(self, rooms: RoomLink, hostops: AsyncHostOps, *, container: str, public_url: str, interval_s: float,
                 resolver: Resolver = resolve, clock: Callable[[], float] = time.monotonic):
        self._rooms = rooms
        self._hostops = hostops
        self._container = container
        self._host = urlsplit(public_url).hostname or ""
        self._interval_s = interval_s
        self._resolver = resolver
        self._clock = clock
        self._last: float | None = None                 # the start of the last restart, also of one that failed
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        """A restart runs now."""
        return self._task is not None and not self._task.done()

    async def start_if_needed(self, user_id: str) -> bool:
        """Start a restart if the server announces an old public address. livekit_bot is in the room of the user.
        True: a restart runs, and the user cannot use the server now."""
        announced = public(addresses=await self._announced(user_id=user_id))
        if not announced:
            return self.running
        current = public(addresses=await self._current())
        # Another login can start a restart during the waits above. No wait follows until the task exists.
        if self.running:
            return True
        if not current or announced & current:
            return False
        change = f"it announces {', '.join(sorted(announced))}, but {self._host} is {', '.join(sorted(current))}"
        if self._rooms.other_present(user_id=user_id):
            log.warning("LiveKit: no restart of the server, the app of another user is connected: %s", change)
            return False
        now = self._clock()
        if self._last is not None and now - self._last < self._interval_s:
            log.warning("LiveKit: no restart of the server, the last one was %.0f s ago: %s", now - self._last, change)
            return False
        self._last = now
        log.warning("LiveKit: the server restarts: %s", change)
        self._task = asyncio.get_running_loop().create_task(self._restart())
        return True

    async def _announced(self, user_id: str) -> frozenset[str]:
        try:
            return await asyncio.wait_for(self._rooms.server_addresses(user_id=user_id), timeout=ADDRESS_WAIT_S)
        except Exception as exc:  # noqa: BLE001 - the SDK raises its own errors; the login goes on without the check
            log.warning("LiveKit: the address that the server announces is not known: %r", exc)
            return frozenset()

    async def _current(self) -> frozenset[str]:
        try:
            return await asyncio.wait_for(self._resolver(self._host), timeout=ADDRESS_WAIT_S)
        except (OSError, UnicodeError) as exc:          # TimeoutError is an OSError
            log.warning("LiveKit: the address of %s is not known: %r", self._host, exc)
            return frozenset()

    async def _restart(self) -> None:
        try:
            # The server waits for its participants before it stops.
            await self._rooms.leave_all()
            await self._hostops.containers_control(container=self._container, action="restart")
        except HostOpsError as exc:
            log.error("LiveKit: the restart of the container %s failed: %s", self._container, exc)
        except Exception:  # noqa: BLE001 - nothing waits for the task: its failure goes to the log
            log.exception("LiveKit: the restart of the container %s failed", self._container)
        else:
            log.info("LiveKit: the container %s restarted", self._container)

    async def close(self) -> None:
        """Stop to wait for a restart. hostops ends a restart that it started."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


__all__ = ["ADDRESS_WAIT_S", "ServerRestart"]
