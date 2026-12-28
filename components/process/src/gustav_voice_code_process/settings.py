"""The configuration of the process: the section frontends, and the default files of all components.

The process merges its own default file with the default file of voice_client, of admin_console and of each front end. One local
file holds the local values of all. The key ``frontends.<name>`` turns a front end on or off.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from gustav_voice_code_admin_console import settings as console_settings
from gustav_voice_code_discord_bot.frontend import DiscordStart
from gustav_voice_code_livekit_bot.frontend import LivekitStart
from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.credentials import SecretRef
from gustav_voice_code_voice_client.frontend import FrontEndStart
from gustav_voice_code_voice_client.jsontypes import JsonValue

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
SECTION = "frontends"

# The front end start of each front end of the process.
FRONT_ENDS: tuple[FrontEndStart, ...] = (DiscordStart(), LivekitStart())


def _switch(value: JsonValue) -> None:
    if not isinstance(value, bool):
        raise cfg.ConfigError("give true or false")


VALIDATORS: dict[str, cfg.Validator] = {f"{SECTION}.{front.name}": _switch for front in FRONT_ENDS}


def load(local_path: Path | None = voice_settings.LOCAL_CONFIG) -> cfg.ConfigFile:
    """Load the default values of all components and the local values of this machine."""
    validators: dict[str, cfg.Validator] = {**VALIDATORS, **console_settings.VALIDATORS}
    for front in FRONT_ENDS:
        validators.update(front.validators)
    files = [CONFIG_FILE, console_settings.CONFIG_FILE, *(front.config_file for front in FRONT_ENDS)]
    return voice_settings.load(local_path=local_path, extra_paths=files, extra_validators=validators)


def enabled(conf: cfg.ConfigFile) -> list[FrontEndStart]:
    """The front ends that the configuration turns on."""
    return [front for front in FRONT_ENDS if conf.get_bool(f"{SECTION}.{front.name}")]


def applies_at_restart(key: str) -> bool:
    """The keys of all components: a key that is not live applies only after a restart."""
    if key.startswith(f"{SECTION}."):
        return True
    for front in FRONT_ENDS:
        answer = front.applies_at_restart(key)
        if answer is not None:
            return answer
    return voice_settings.applies_at_restart(key)


def needs_web_server(conf: cfg.ConfigFile) -> bool:
    """Each front end that is on needs the web server: without it, no front end can work."""
    return all(front.needs_web_server for front in enabled(conf=conf))


def check(conf: cfg.ConfigFile) -> None:
    """The checks of a configuration for the start: a front end is on, the models, and the checks of each
    front end that is on. Raise ConfigError."""
    fronts = enabled(conf=conf)
    if not fronts:
        names = ", ".join(f"{SECTION}.{front.name}" for front in FRONT_ENDS)
        raise cfg.ConfigError(f"no front end is on: set one of {names} to true in {voice_settings.LOCAL_CONFIG}")
    voice_settings.check_models(conf=conf)
    for front in fronts:
        front.check(conf)


def load_for_start(local_path: Path | None = voice_settings.LOCAL_CONFIG) -> cfg.ConfigFile:
    """Load the configuration of this machine for the start. A configuration that stops the start raises
    ConfigError."""
    conf = load(local_path=local_path)
    check(conf=conf)
    return conf


def secret_refs(conf: cfg.ConfigFile) -> Sequence[SecretRef]:
    """The secrets of each front end that is on."""
    return [ref for front in enabled(conf=conf) for ref in front.secret_refs(conf)]
