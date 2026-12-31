"""The room link: livekit_bot as a participant of the room of each user.

It keeps the list of the rooms that it must be in. After the loss of a room it joins again every
LIVEKIT_REJOIN, with no limit: it does not depend on the reconnect of the SDK. It leaves a room ROOM_KEEP
after the last connection or login of the user.
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass

from gustav_voice_code_voice_client import logs

from .connection import Connection
from .sdk import RoomError, RoomServer
from .tokens import TokenMaker, room_of

log = logs.get("watchdog")

KEEP_CHECK_S = 1.0           # the interval of the check for rooms that are not needed


@dataclass
class _Room:
    connection: Connection
    lock: asyncio.Lock          # one lock for each user: two joins with one identity end each other
    needed_at: float = 0.0      # the last login, join or leave of the user


class RoomLink:
    """The rooms of livekit_bot. ``connection_of(user_id)`` gives the one connection object of a user."""

    def __init__(self, server: RoomServer, tokens: TokenMaker, url: str,
                 connection_of: Callable[[str], Connection], *, rejoin_s: float, room_keep_s: float,
                 clock: Callable[[], float] = time.monotonic):
        self._server = server
        self._tokens = tokens
        self._url = url
        self._connection_of = connection_of
        self._rejoin_s = rejoin_s
        self._room_keep_s = room_keep_s
        self._clock = clock
        self._rooms: dict[str, _Room] = {}
        self._locks: dict[str, asyncio.Lock] = {}              # a lock stays when its room leaves the list
        self._tasks: list[asyncio.Task[None]] = []

    def user_ids(self) -> list[str]:
        """The user IDs of the rooms that livekit_bot must be in."""
        return list(self._rooms)

    def joined(self, user_id: str) -> bool:
        room = self._rooms.get(user_id)
        return room is not None and room.connection.session is not None

    def other_present(self, user_id: str) -> bool:
        """The app of a user other than this one is in its room."""
        return any(room.connection.present for other, room in self._rooms.items() if other != user_id)

    async def server_addresses(self, user_id: str) -> frozenset[str]:
        """The addresses that the server announces in the room of a user. Empty: livekit_bot is not in the room."""
        room = self._rooms.get(user_id)
        session = room.connection.session if room is not None else None
        return await session.server_addresses() if session is not None else frozenset()

    def touch(self, user_id: str) -> None:
        """The room of the user is needed now: ROOM_KEEP starts again."""
        room = self._rooms.get(user_id)
        if room is not None:
            room.needed_at = self._clock()

    async def join(self, user_id: str) -> None:
        """Be in the room of a user, for a login. Raise RoomError when the join fails."""
        room = self._rooms.get(user_id)
        if room is None:
            room = self._rooms[user_id] = _Room(connection=self._connection_of(user_id),
                                                   lock=self._locks.setdefault(user_id, asyncio.Lock()))
        room.needed_at = self._clock()
        await self._join(user_id=user_id, room=room)

    async def _join(self, user_id: str, room: _Room) -> None:
        """Join the room. Raise RoomError when the join fails, or when the room left the list in the meantime."""
        async with room.lock:
            if room.connection.session is not None:
                return
            session = await self._server.join(self._url, self._tokens.bot_token(user_id=user_id), room.connection)
            if self._rooms.get(user_id) is not room:
                # ROOM_KEEP ended, or the room link closed, while the server answered.
                room.connection.disconnected()
                await session.leave()
                raise RoomError("the room is not needed any more")
            room.connection.attach(session=session)
            log.info("LiveKit: joined the room %s", room_of(user_id=user_id))

    def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(self._rejoin_loop()), loop.create_task(self._keep_loop())]

    async def _rejoin_loop(self) -> None:
        """Join again each room that was lost, every LIVEKIT_REJOIN, with no limit."""
        while True:
            await asyncio.sleep(self._rejoin_s)
            for user_id, room in list(self._rooms.items()):
                if room.connection.session is not None or self._rooms.get(user_id) is not room:
                    continue
                try:
                    await self._join(user_id=user_id, room=room)
                except RoomError as exc:
                    log.warning("LiveKit: no join of the room %s: %s; the next try comes in %s s",
                                room_of(user_id=user_id), exc, self._rejoin_s)
                except Exception:  # noqa: BLE001 - the tries have no limit: an error must not end the loop
                    log.exception("LiveKit: the join of the room %s failed", room_of(user_id=user_id))

    async def _keep_loop(self) -> None:
        """Leave a room ROOM_KEEP after the last connection or login of its user."""
        while True:
            await asyncio.sleep(min(KEEP_CHECK_S, self._room_keep_s))
            now = self._clock()
            for user_id, room in list(self._rooms.items()):
                if room.connection.present or now - room.needed_at < self._room_keep_s:
                    continue
                del self._rooms[user_id]
                await self._leave(user_id=user_id, room=room)

    async def remove(self, user_id: str) -> None:
        """Leave the room of a user at once: the session of the user ended. Its app sees the leave."""
        room = self._rooms.pop(user_id, None)
        if room is not None:
            async with room.lock:                   # a new login joins only after the leave
                session = room.connection.session
                room.connection.disconnected()
                room.connection.session = session
                await self._leave(user_id=user_id, room=room)

    async def leave_all(self) -> None:
        """Leave each room, and take it out of the list. The next login of a user joins its room again."""
        for user_id in list(self._rooms):
            await self.remove(user_id=user_id)

    async def _leave(self, user_id: str, room: _Room) -> None:
        session, room.connection.session = room.connection.session, None
        if session is not None:
            with contextlib.suppress(Exception):
                await session.leave()
            log.info("LiveKit: left the room %s", room_of(user_id=user_id))

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks = []
        for user_id, room in list(self._rooms.items()):
            room.connection.close()
            await self._leave(user_id=user_id, room=room)
        self._rooms.clear()


__all__ = ["RoomLink"]
