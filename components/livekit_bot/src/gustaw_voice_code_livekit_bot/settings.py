"""The configuration of livekit_bot: the sections livekit, login and users.

The process merges config/config.yaml of this component with the default files of the other components.
One local file holds the local values of all.
"""
from __future__ import annotations

from pathlib import Path

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import settings as voice_settings
from gustaw_voice_code_voice_client.credentials import SecretRef, secret_ref
from gustaw_voice_code_voice_client.jsontypes import JsonValue

from .addresses import TRUSTED_PROXIES_KEY, Network, networks
from .users import PROVIDERS

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
SECTIONS = ("livekit.", "login.", "users.")
PUBLIC_URL_KEY = "livekit.public_url"
# The configuration keys of the secret references of the LiveKit server.
API_KEY_KEY = "livekit.api_key"
API_SECRET_KEY = "livekit.api_secret"


def own_key(key: str) -> bool:
    """True for a key of this component."""
    return key.startswith(SECTIONS)


def _ws_url(value: JsonValue) -> None:
    if not isinstance(value, str) or not value.startswith(("ws://", "wss://")):
        raise cfg.ConfigError("give a ws or wss URL")


def _empty_or_ws_url(value: JsonValue) -> None:
    if value != "":
        _ws_url(value)


def _addresses(value: JsonValue) -> None:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
        raise cfg.ConfigError("give a list of addresses, e.g. 127.0.0.1")


def _networks(value: JsonValue) -> None:
    try:
        if not isinstance(value, list) or not all(isinstance(text, str) for text in value):
            raise ValueError
        networks(values=[str(text) for text in value])
    except ValueError:
        raise cfg.ConfigError("give a list of addresses or networks, e.g. 172.18.0.0/16; the list can be empty; "
                              "a prefix length of 0 is not allowed") from None


def _file_name(value: JsonValue) -> None:
    if not isinstance(value, str) or not value.strip():
        raise cfg.ConfigError("give a file name")


VALIDATORS: dict[str, cfg.Validator] = {
    "livekit.url": _ws_url,
    PUBLIC_URL_KEY: _empty_or_ws_url,
    "livekit.token_ttl_s": cfg.number_range(10, 3600),
    "livekit.room_keep_s": cfg.number_range(1),
    "livekit.rejoin_s": cfg.number_range(0.1),
    "livekit.playback_report_timeout_s": cfg.number_range(1),
    API_KEY_KEY: cfg.secret_ref,
    API_SECRET_KEY: cfg.secret_ref,
    "login.listen": _addresses,
    "login.port": cfg.number_range(1, 65535),
    "login.attempts_max": cfg.number_range(1),
    "login.block_min": cfg.number_range(0.1),
    "login.user_attempts_max": cfg.number_range(1),
    TRUSTED_PROXIES_KEY: _networks,
    "users.provider": cfg.one_of(*PROVIDERS),
    "users.file": _file_name,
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


def trusted_proxies(conf: cfg.ConfigFile) -> list[Network]:
    """LOGIN_TRUSTED_PROXIES: the networks of the proxies whose X-Forwarded-For gives the address of a login."""
    return networks(values=[str(value) for value in conf.get_list(TRUSTED_PROXIES_KEY)])


def users_file(conf: cfg.ConfigFile) -> Path:
    """USERS_FILE. A relative path starts at the configuration folder."""
    return voice_settings.resolve(conf.get_str("users.file"))
