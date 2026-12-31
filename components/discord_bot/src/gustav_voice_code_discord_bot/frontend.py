"""The front end start of discord_bot: the entry of the Discord front end for the start of the process."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.credentials import CredentialStore, SecretRef

from . import settings as bot_settings
from .logchannel import ChannelLogHandler

NAME = bot_settings.NAME


class _Running(Protocol):
    async def run(self) -> int: ...

    async def stop(self) -> None: ...


class DiscordFrontEnd:
    """The running Discord front end. The log lines of the process wait in ``channel_log`` from the start.
    ``run`` makes the bot: the bot logs in its user only then, after the models are in memory."""

    def __init__(self, client: VoiceClient, config: cfg.ComponentConfig, store: CredentialStore, vault: str):
        self._client = client
        self._config = config
        self._store = store
        self._vault = vault
        self.channel_log = ChannelLogHandler()
        self._bot: _Running | None = None
        self._stopped = False

    async def run(self) -> int:
        if self._stopped:
            return 0                             # the stop came first: the bot is not made
        # The Discord and audio libraries load only here: a process without this front end does not load them.
        from .bot import VoiceBot

        self._bot = VoiceBot(client=self._client, config=self._config, store=self._store, vault=self._vault,
                             channel_log=self.channel_log)
        return await self._bot.run()

    async def stop(self) -> None:
        self._stopped = True
        if self._bot is not None:
            await self._bot.stop()


class DiscordStart:
    """The front end start of the Discord front end."""

    name = NAME
    needs_web_server = False

    def config(self, local_path: Path | None) -> cfg.ComponentConfig:
        return bot_settings.config(local_path=local_path)

    def secret_refs(self, conf: cfg.ConfigFile) -> Sequence[SecretRef]:
        return [bot_settings.bot_token(conf)]

    def check(self, conf: cfg.ConfigFile) -> None:
        """A missing DISCORD_USER, Discord ID or allowed Discord user stops the start."""
        bot_settings.check_front_end(conf=conf)

    def open(self, client: VoiceClient, config: cfg.ComponentConfig, web: object, store: CredentialStore,
             vault: str) -> DiscordFrontEnd:
        """discord_bot does not use the web server."""
        front = DiscordFrontEnd(client=client, config=config, store=store, vault=vault)
        # The log lines of the process go also to the log channel, at the levels of their components.
        logs.add_handler(handler=front.channel_log, by_level=True)
        return front


__all__ = ["DiscordFrontEnd", "DiscordStart", "NAME"]
