"""The front end start of discord_bot: the entry of the Discord front end for the start of the process."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.client import VoiceClient
from gustaw_voice_code_voice_client.credentials import CredentialStore, Credentials, SecretRef
from gustaw_voice_code_voice_client.frontend import RunningFrontEnd

from . import settings as bot_settings

NAME = "discord"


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
        # The Discord and audio libraries load only here: the command-line mode does not need them.
        from .bot import VoiceBot

        bot = VoiceBot(client, creds, store)
        # The log lines of the process go also to the log channel, at the levels of their components.
        logs.add_handler(bot.channel_log, by_level=True)
        return bot


__all__ = ["DiscordStart", "NAME"]
