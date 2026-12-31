"""The front end start of livekit_bot, and the running front end: the login endpoint and the room link."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.credentials import CredentialStore, Credentials, SecretRef
from gustav_voice_code_voice_client.frontend import RunningFrontEnd
from maya_hostops_client import AsyncHostOps, async_hostops_client

from . import settings as bot_settings
from .addresses import Resolver, resolve
from .connection import Connection
from .sdk import RoomError, RoomServer

log = logs.get("watchdog")

NAME = "livekit"


class LivekitBot:
    """The front end of the app. ``server`` is the room server. ``hostops`` restarts its
    container, and ``resolver`` gives the addresses of a host name."""

    def __init__(self, client: VoiceClient, creds: Credentials, store: CredentialStore, *,
                 server: RoomServer | None = None, hostops: AsyncHostOps | None = None,
                 resolver: Resolver = resolve):
        # The token library and the SDK load only here: a process without this front end does not load them.
        from .login import LoginEndpoint
        from .rooms import RoomLink
        from .server_restart import ServerRestart
        from .tokens import TokenMaker

        self.client = client
        conf, values = client.conf, client.values
        key, secret = bot_settings.api_key(conf), bot_settings.api_secret(conf)
        self.tokens = TokenMaker(api_key=store.get_secret(vault=creds.vault, system=key.system, key=key.key),
                                 api_secret=store.get_secret(vault=creds.vault, system=secret.system, key=secret.key),
                                 ttl_s=values.get_float("livekit.token_ttl_s"))
        if server is None:
            from .livekit_sdk import LivekitServer
            server = LivekitServer()
        self._connections: dict[str, Connection] = {}
        self.rooms = RoomLink(server=server, tokens=self.tokens, url=values.get_str("livekit.url"),
                              connection_of=self.connection_of, rejoin_s=values.get_float("livekit.rejoin_s"),
                              room_keep_s=values.get_float("livekit.room_keep_s"))
        self.restart: ServerRestart | None = None
        if values.get_bool(bot_settings.RESTART_KEY):
            self.restart = ServerRestart(
                rooms=self.rooms,
                hostops=hostops or async_hostops_client(socket_path=values.get_str(bot_settings.HOSTOPS_KEY)),
                container=values.get_str(bot_settings.CONTAINER_KEY),
                public_url=values.get_str(bot_settings.PUBLIC_URL_KEY),
                interval_s=values.get_float(bot_settings.RESTART_INTERVAL_KEY), resolver=resolver)
        self.endpoint = LoginEndpoint(server=client.web, users=client.users, tokens=self.tokens,
                                      public_url=values.get_str(bot_settings.PUBLIC_URL_KEY), join=self._join)
        self._ended: asyncio.Future[int] | None = None
        self._removals: set[asyncio.Task[None]] = set()

    def connection_of(self, user_id: str) -> Connection:
        """The one connection object of a user. It stays for the life of the process."""
        if user_id not in self._connections:
            self._connections[user_id] = Connection(
                user_id=user_id, client=self.client, history_load=self.client.values.get_int("history.load"),
                touch=lambda: self.rooms.touch(user_id=user_id), on_session_lost=lambda: self._remove(user_id=user_id))
        return self._connections[user_id]

    async def _join(self, user_id: str) -> None:
        """Be in the room of a user, for a login. Raise RoomError when that fails or when the server restarts."""
        if self.restart is None:
            await self.rooms.join(user_id=user_id)
            return
        if not self.restart.running:
            await self.rooms.join(user_id=user_id)
            if not await self.restart.start_if_needed(user_id=user_id):
                return
        raise RoomError("the LiveKit server restarts")

    def _remove(self, user_id: str) -> None:
        """The session of the user ended: leave its room. The task is not one of the connection, which ends."""
        task = asyncio.get_running_loop().create_task(self.rooms.remove(user_id=user_id))
        self._removals.add(task)
        task.add_done_callback(self._removals.discard)

    async def run(self) -> int:
        """Run the room link until the front end stops. Return the exit code."""
        self._ended = asyncio.get_running_loop().create_future()
        try:
            self.rooms.start()
            return await self._ended
        finally:
            if self.restart is not None:
                await self.restart.close()
            await self.rooms.close()

    async def stop(self) -> None:
        if self._ended is not None and not self._ended.done():
            self._ended.set_result(0)


class LivekitStart:
    """The front end start of the front end of the app."""

    name = NAME
    config_file: Path = bot_settings.CONFIG_FILE
    needs_web_server = True
    validators: Mapping[str, cfg.Validator] = bot_settings.VALIDATORS

    def applies_at_restart(self, key: str) -> bool | None:
        return True if bot_settings.own_key(key=key) else None

    def secret_refs(self, conf: cfg.ConfigFile) -> Sequence[SecretRef]:
        return [bot_settings.api_key(conf), bot_settings.api_secret(conf)]

    def check(self, conf: cfg.ConfigFile) -> None:
        bot_settings.check(conf=conf)

    def open(self, client: VoiceClient, creds: Credentials, store: CredentialStore) -> RunningFrontEnd:
        return LivekitBot(client, creds, store)


__all__ = ["LivekitBot", "LivekitStart", "NAME"]
