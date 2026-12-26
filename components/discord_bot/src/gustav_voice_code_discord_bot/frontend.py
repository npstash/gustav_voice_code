"""The front end start of discord_bot: the entry of the Discord front end for the start of the process."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.credentials import CredentialStore, Credentials, SecretRef
from gustav_voice_code_voice_client.frontend import RunningFrontEnd

from . import settings as bot_settings
from .logchannel import ChannelLogHandler

NAME = "discord"


class DiscordFrontEnd:
    """The running Discord front end. The log lines of the process wait in ``channel_log`` from the start.
    ``run`` makes the bot: the bot opens its conversation only then, after the models are in memory."""

    def __init__(self, client: VoiceClient, creds: Credentials, store: CredentialStore):
        self._client = client
        self._creds = creds
        self._store = store
        self.channel_log = ChannelLogHandler()
        self._bot: RunningFrontEnd | None = None
        self._stopped = False

    async def run(self) -> int:
        if self._stopped:
            return 0                             # the stop came first: the bot is not made
        # The Discord and audio libraries load only here: a process without this front end does not load them.
        from .bot import VoiceBot

        self._bot = VoiceBot(client=self._client, creds=self._creds, store=self._store,
                             channel_log=self.channel_log)
        return await self._bot.run()

    async def stop(self) -> None:
        self._stopped = True
        if self._bot is not None:
            await self._bot.stop()


class DiscordStart:
    """The front end start of the Discord front end."""

    name = NAME
    config_file: Path = bot_settings.CONFIG_FILE
    validators: Mapping[str, cfg.Validator] = bot_settings.VALIDATORS

    def applies_at_restart(self, key: str) -> bool | None:
        return bot_settings.applies_at_restart(key) if bot_settings.own_key(key=key) else None

    def secret_refs(self, conf: cfg.ConfigFile) -> Sequence[SecretRef]:
        return [bot_settings.bot_token(conf)]

    def check(self, conf: cfg.ConfigFile) -> None:
        """An empty DISCORD_USER, or one that is not a user ID of the Agent Broker, stops the start."""
        bot_settings.user(conf=conf)

    def open(self, client: VoiceClient, creds: Credentials, store: CredentialStore, *,
             alone: bool) -> RunningFrontEnd:
        front = DiscordFrontEnd(client=client, creds=creds, store=store)
        # The log lines of the process go also to the log channel, at the levels of their components.
        logs.add_handler(handler=front.channel_log, by_level=True)
        return front


__all__ = ["DiscordFrontEnd", "DiscordStart", "NAME"]
