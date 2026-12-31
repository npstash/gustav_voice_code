"""The configuration of livekit_bot: the section livekit.

The process merges config/config.yaml of this component with the default files of the other components.
One local file holds the local values of all.
"""
from __future__ import annotations

from pathlib import Path

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.credentials import SecretRef, secret_ref
from gustav_voice_code_voice_client.jsontypes import JsonValue

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
SECTION = "livekit."
PUBLIC_URL_KEY = "livekit.public_url"
# The configuration keys of the restart of the LiveKit server after a change of its public address.
RESTART_KEY = "livekit.restart_on_address_change"
CONTAINER_KEY = "livekit.container"
HOSTOPS_KEY = "livekit.hostops"
RESTART_INTERVAL_KEY = "livekit.restart_interval_s"
# The configuration keys of the secret references of the LiveKit server.
API_KEY_KEY = "livekit.api_key"
API_SECRET_KEY = "livekit.api_secret"


def own_key(key: str) -> bool:
    """True for a key of this component."""
    return key.startswith(SECTION)


def _ws_url(value: JsonValue) -> None:
    if not isinstance(value, str) or not value.startswith(("ws://", "wss://")):
        raise cfg.ConfigError("give a ws or wss URL")


def _empty_or_ws_url(value: JsonValue) -> None:
    if value != "":
        _ws_url(value)


def _not_empty(value: JsonValue) -> None:
    if not isinstance(value, str) or not value.strip():
        raise cfg.ConfigError("give a text that is not empty")


VALIDATORS: dict[str, cfg.Validator] = {
    "livekit.url": _ws_url,
    PUBLIC_URL_KEY: _empty_or_ws_url,
    "livekit.token_ttl_s": cfg.number_range(10, 3600),
    "livekit.room_keep_s": cfg.number_range(1),
    "livekit.rejoin_s": cfg.number_range(0.1),
    CONTAINER_KEY: _not_empty,
    HOSTOPS_KEY: _not_empty,
    RESTART_INTERVAL_KEY: cfg.number_range(10),
    API_KEY_KEY: cfg.secret_ref,
    API_SECRET_KEY: cfg.secret_ref,
}


def api_key(conf: cfg.ConfigFile) -> SecretRef:
    """The secret reference of the API key of the LiveKit server."""
    return secret_ref(conf.get(API_KEY_KEY))


def api_secret(conf: cfg.ConfigFile) -> SecretRef:
    """The secret reference of the API secret of the LiveKit server."""
    return secret_ref(conf.get(API_SECRET_KEY))


def check(conf: cfg.ConfigFile) -> None:
    """The checks of a configuration for the start of livekit_bot. Raise ConfigError."""
    public_url = conf.get_str(PUBLIC_URL_KEY)
    if not public_url:
        raise cfg.ConfigError(f"{PUBLIC_URL_KEY} is empty: give the address of the LiveKit server for the app in "
                              f"{voice_settings.LOCAL_CONFIG}")
    if not public_url.startswith("wss://"):
        raise cfg.ConfigError(f"{PUBLIC_URL_KEY}: '{public_url}' is not a wss URL: the app accepts only wss")
