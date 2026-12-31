"""The configuration of discord_bot: the section discord, in its default file and its own local file discord.yaml."""
from __future__ import annotations

from pathlib import Path

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.credentials import SecretRef, secret_ref
from gustav_voice_code_voice_client.jsontypes import JsonValue

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
NAME = "discord"
# The configuration key of the secret reference of the bot token.
BOT_TOKEN_KEY = "discord.bot_token"
# The configuration key of DISCORD_USER: the username that the bot logs in. Its account needs the Discord flag.
USER_KEY = "discord.user"

# The configuration keys of the Discord IDs: only the host gives them.
ID_KEYS = ("discord.guild_id", "discord.voice_channel_id", "discord.text_channel_id", "discord.log_channel_id",
           "discord.command_channel_id")
ALLOWED_USERS_KEY = "discord.allowed_user_ids"
# The configuration key of DISCORD_GUARD_ENABLED: the guard of the Discord conversation on or off.
GUARD_ENABLED_KEY = "discord.guard_enabled"
HEARTBEAT_KEY = "discord.watchdog.heartbeat_s"
VOICE_REJOIN_KEY = "discord.watchdog.voice_rejoin_s"
TEXT_GAP_KEY = "discord.outputs.text.gap_s"      # OUTPUT_GAP (text): the gap of the text channel

# A change of these keys applies at once.
LIVE_PREFIXES = (
    "discord.text_channel_id",
    "discord.command_channel_id",
    "discord.allowed_user_ids",
    "discord.typed_mode",
    GUARD_ENABLED_KEY,
    "discord.watchdog.",
    "discord.outputs.",
)


def bot_token(conf: cfg.ConfigFile) -> SecretRef:
    """The secret reference of the bot token."""
    return secret_ref(conf.get(BOT_TOKEN_KEY))


def username(conf: cfg.ConfigFile) -> str:
    """DISCORD_USER. Raise ConfigError for an empty value and for a value that is not a username."""
    return voice_settings.username(key=USER_KEY, value=conf.get_str(USER_KEY), local_path=conf.local_path or conf.path)


def check_front_end(conf: cfg.ConfigFile) -> None:
    """The values without which the bot cannot start: DISCORD_USER, each Discord ID and the allowed Discord users.
    Raise ConfigError."""
    username(conf=conf)
    missing = [key for key in ID_KEYS if not conf.get_int(key)]
    if not conf.get_list(ALLOWED_USERS_KEY):
        missing.append(ALLOWED_USERS_KEY)
    if missing:
        raise cfg.ConfigError(f"{', '.join(missing)}: no value; give it in {conf.local_path or conf.path}")


def applies_at_restart(key: str) -> bool:
    """A key that is not live applies only after a restart."""
    return not any(key == p or key.startswith(p) for p in LIVE_PREFIXES)


def _user_ids(value: JsonValue) -> None:
    if not isinstance(value, list):
        raise cfg.ConfigError('give a list of Discord user IDs, or "*"')
    for item in value:
        if str(item) != "*" and not str(item).isdigit():
            raise cfg.ConfigError(f"'{item}' is not a Discord user ID")


def _flag(value: JsonValue) -> None:
    if not isinstance(value, bool):
        raise cfg.ConfigError("give true or false")


def _discord_id(value: JsonValue) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise cfg.ConfigError("give a Discord ID (a number)")


VALIDATORS: dict[str, cfg.Validator] = {
    "discord.guild_id": _discord_id,
    "discord.voice_channel_id": _discord_id,
    "discord.text_channel_id": _discord_id,
    "discord.log_channel_id": _discord_id,
    "discord.command_channel_id": _discord_id,
    ALLOWED_USERS_KEY: _user_ids,
    "discord.typed_mode": cfg.one_of("text", "voice"),
    "discord.bot_token": cfg.secret_ref,
    "discord.user": voice_settings.empty_or_username,
    GUARD_ENABLED_KEY: _flag,
    HEARTBEAT_KEY: cfg.number_range(1),
    VOICE_REJOIN_KEY: cfg.number_range(1),
    TEXT_GAP_KEY: cfg.number_range(0, 10),
}


def config(local_path: Path | None, path: Path = CONFIG_FILE) -> cfg.ComponentConfig:
    """The configuration of discord_bot: its default file and its local file, with its rule for a restart. The
    process adds the check for the start."""
    return cfg.ComponentConfig(name=NAME, conf=cfg.ConfigFile(path, VALIDATORS, local_path=local_path),
                               at_restart=applies_at_restart)


def user_allowed(conf_value: list[JsonValue], user_id: int | str) -> bool:
    values = [str(v) for v in conf_value]
    return "*" in values or str(user_id) in values
