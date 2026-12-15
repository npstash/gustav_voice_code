"""The front end start of livekit_bot, and the running front end: the login endpoint and the room link."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.client import VoiceClient
from gustaw_voice_code_voice_client.credentials import CredentialStore, Credentials, SecretRef
from gustaw_voice_code_voice_client.frontend import RunningFrontEnd

from . import settings as bot_settings
from .connection import Connection
from .sdk import RoomServer
from .users import UserStore

log = logs.get("watchdog")

NAME = "livekit"
RESTART = 3


class LivekitBot:
    """The front end of the app. ``server`` is the room server; ``users`` is the user store. ``alone``: no other
    front end runs in the process."""

    def __init__(self, client: VoiceClient, creds: Credentials, store: CredentialStore, *,
                 server: RoomServer | None = None, users: UserStore | None = None, alone: bool = False):
        # The token library and the SDK load only here: the command-line mode does not need them.
        from .login import LoginEndpoint, LoginLimit
        from .rooms import RoomLink
        from .tokens import TokenMaker
        from .users import make_store

        self.client = client
        self._alone = alone
        conf, values = client.conf, client.values
        key, secret = bot_settings.api_key(conf), bot_settings.api_secret(conf)
        self.tokens = TokenMaker(api_key=store.get_secret(vault=creds.vault, system=key.system, key=key.key),
                                 api_secret=store.get_secret(vault=creds.vault, system=secret.system, key=secret.key),
                                 ttl_s=values.get_float("livekit.token_ttl_s"))
        if server is None:
            from .livekit_sdk import LivekitServer
            server = LivekitServer()
        self.users = users if users is not None else make_store(provider=values.get_str("users.provider"),
                                                                file=bot_settings.users_file(conf))
        self._connections: dict[str, Connection] = {}
        self.rooms = RoomLink(server=server, tokens=self.tokens, url=values.get_str("livekit.url"),
                              connection_of=self.connection_of, rejoin_s=values.get_float("livekit.rejoin_s"),
                              room_keep_s=values.get_float("livekit.room_keep_s"))
        self.endpoint = LoginEndpoint(
            users=self.users, tokens=self.tokens, public_url=values.get_str(bot_settings.PUBLIC_URL_KEY),
            limit=LoginLimit(attempts_max=values.get_int("login.attempts_max"),
                             block_s=values.get_float("login.block_min") * 60,
                             user_attempts_max=values.get_int("login.user_attempts_max"),
                             known=lambda user: self.endpoint.known(user=user)),
            join=self.rooms.join, trusted_proxies=bot_settings.trusted_proxies(conf=conf))
        self._listen = [str(address) for address in values.get_list("login.listen")]
        self._port = values.get_int("login.port")
        self._ended: asyncio.Future[int] | None = None
        self._removals: set[asyncio.Task[None]] = set()

    def connection_of(self, user: str) -> Connection:
        """The one connection object of a user. It stays for the life of the process."""
        if user not in self._connections:
            values = self.client.values
            self._connections[user] = Connection(
                user=user, client=self.client, history_load=values.get_int("history.load"),
                report_timeout_s=values.get_float("livekit.playback_report_timeout_s"),
                touch=lambda: self.rooms.touch(user=user), on_restart=self._restart,
                find_user=lambda: self.users.find(user=user), on_removed=lambda: self._remove(user=user))
        return self._connections[user]

    def _remove(self, user: str) -> None:
        """The user does not exist any more: leave its room. The task is not one of the connection, which ends."""
        task = asyncio.get_running_loop().create_task(self.rooms.remove(user=user))
        self._removals.add(task)
        task.add_done_callback(self._removals.discard)

    def _end(self, code: int) -> None:
        if self._ended is not None and not self._ended.done():
            self._ended.set_result(code)

    def _restart(self) -> None:
        """Restart bot ran in a conversation of the app, and its answer is sent."""
        log.info("Restart of the bot")
        self._end(code=RESTART)

    async def run(self) -> int:
        """Run the login endpoint and the room link until the front end stops. Return the exit code."""
        self._ended = asyncio.get_running_loop().create_future()
        try:
            await self.endpoint.start(addresses=self._listen, port=self._port, needed=self._alone)
            self.rooms.start()
            return await self._ended
        finally:
            await self.endpoint.stop()
            await self.rooms.close()

    async def stop(self) -> None:
        self._end(code=0)


class LivekitStart:
    """The front end start of the front end of the app."""

    name = NAME
    config_file: Path = bot_settings.CONFIG_FILE
    validators: Mapping[str, cfg.Validator] = bot_settings.VALIDATORS

    def applies_at_restart(self, key: str) -> bool | None:
        return True if bot_settings.own_key(key=key) else None

    def secret_refs(self, conf: cfg.ConfigFile) -> Sequence[SecretRef]:
        return [bot_settings.api_key(conf), bot_settings.api_secret(conf)]

    def check(self, conf: cfg.ConfigFile) -> None:
        bot_settings.check(conf=conf)

    def open(self, client: VoiceClient, creds: Credentials, store: CredentialStore, *,
             alone: bool) -> RunningFrontEnd:
        return LivekitBot(client, creds, store, alone=alone)


__all__ = ["LivekitBot", "LivekitStart", "NAME"]
