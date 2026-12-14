"""The configuration of discord_bot: the sections discord and watchdog.

The process merges config/config.yaml of this component with the default file of voice_client.
One local file holds the local values of both.
"""
from __future__ import annotations

from pathlib import Path

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import settings as voice_settings
from gustaw_voice_code_voice_client.credentials import SecretRef, secret_ref
from gustaw_voice_code_voice_client.jsontypes import JsonValue

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
# The configuration key of the secret reference of the bot token.
BOT_TOKEN_KEY = "discord.bot_token"
# The configuration key of DISCORD_USER: the user of the Discord front end at the Agent Broker.
USER_KEY = "discord.user"

# A change of these keys from the configuration menu applies at once.
LIVE_PREFIXES = (
    "discord.text_channel_id",
    "discord.command_channel_id",
    "discord.allowed_user_ids",
    "discord.typed_mode",
    "watchdog.",
)


def bot_token(conf: cfg.ConfigFile) -> SecretRef:
    """The secret reference of the bot token."""
    return secret_ref(conf.get(BOT_TOKEN_KEY))


def user(conf: cfg.ConfigFile) -> str:
    """DISCORD_USER. Raise ConfigError for an empty value and for a value that is not a user ID."""
    return voice_settings.user_id(key=USER_KEY, value=conf.get_str(USER_KEY))


def check(conf: cfg.ConfigFile) -> None:
    """The checks of a configuration for the start: the models and DISCORD_USER. Raise ConfigError."""
    voice_settings.check_models(conf=conf)
    user(conf=conf)


def applies_at_restart(key: str) -> bool:
    """The keys of both components: a key that is not live applies only after Restart bot."""
    if key.startswith(("discord.", "watchdog.")):
        return not any(key == p or key.startswith(p) for p in LIVE_PREFIXES)
    return voice_settings.applies_at_restart(key)


def _user_ids(value: JsonValue) -> None:
    if not isinstance(value, list) or not value:
        raise cfg.ConfigError('give a list of user IDs, or "*"')
    for item in value:
        if str(item) != "*" and not str(item).isdigit():
            raise cfg.ConfigError(f"'{item}' is not a user ID")


def _discord_id(value: JsonValue) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise cfg.ConfigError("give a Discord ID (a number)")


VALIDATORS: dict[str, cfg.Validator] = {
    "discord.guild_id": _discord_id,
    "discord.voice_channel_id": _discord_id,
    "discord.text_channel_id": _discord_id,
    "discord.log_channel_id": _discord_id,
    "discord.command_channel_id": _discord_id,
    "discord.allowed_user_ids": _user_ids,
    "discord.typed_mode": cfg.one_of("text", "voice"),
    "discord.bot_token": cfg.secret_ref,
    "discord.user": voice_settings.empty_or_user_id,
    "watchdog.heartbeat_s": cfg.number_range(1),
    "watchdog.voice_rejoin_s": cfg.number_range(1),
}


def load(path: Path = voice_settings.CONFIG_FILE, local_path: Path | None = voice_settings.LOCAL_CONFIG,
         bot_path: Path = CONFIG_FILE) -> cfg.ConfigFile:
    """Load the default values of both components and the local values of this machine."""
    return voice_settings.load(path, local_path, extra_paths=[bot_path], extra_validators=VALIDATORS)


def load_for_start(local_path: Path | None = voice_settings.LOCAL_CONFIG) -> cfg.ConfigFile:
    """Load the configuration of this machine for the start. An empty or invalid DISCORD_USER raises ConfigError."""
    conf = load(local_path=local_path)
    user(conf=conf)
    return conf


def user_allowed(conf_value: list[JsonValue], user_id: int | str) -> bool:
    values = [str(v) for v in conf_value]
    return "*" in values or str(user_id) in values
