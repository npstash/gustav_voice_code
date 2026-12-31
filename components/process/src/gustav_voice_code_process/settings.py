"""The configuration of the process, and the configurations of all components of the process.

Each component has its own default file and its own local file in the configuration folder: process.yaml,
voice_client.yaml, web.yaml, console.yaml, discord.yaml and livekit.yaml. A component reads and writes only its own
files. The process owns the front ends (``frontends``), the log levels (``logging.levels``) and the credential store
(``credentials.vault``, ``credentials.socket``).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from gustav_voice_code_admin_console import settings as console_settings
from gustav_voice_code_discord_bot.frontend import DiscordStart
from gustav_voice_code_livekit_bot.frontend import LivekitStart
from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import credentials
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.credentials import SecretRef
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_web import settings as web_settings

from .frontends import FrontEndStart

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
NAME = "process"
LOCAL_FILE = f"{NAME}.yaml"
CONFIG_DIR = voice_settings.CONFIG_DIR             # the folder of the local file of each component
LOG_FILE = voice_settings.STATE_DIR / "logs" / "gustav_voice_code.log"
SECTION = "frontends"
LEVELS = "logging.levels"
VAULT_KEY, SOCKET_KEY = "credentials.vault", "credentials.socket"

# The front end start of each front end of the process.
FRONT_ENDS: tuple[FrontEndStart, ...] = (DiscordStart(), LivekitStart())


def _switch(value: JsonValue) -> None:
    if not isinstance(value, bool):
        raise cfg.ConfigError("give true or false")


def _text(value: JsonValue) -> None:
    if not isinstance(value, str):
        raise cfg.ConfigError("give a text")


def _socket(value: JsonValue) -> None:
    if not isinstance(value, str) or (value and not Path(value).is_absolute()):
        raise cfg.ConfigError("give an absolute socket path, or an empty text")


VALIDATORS: dict[str, cfg.Validator] = {
    **{f"{SECTION}.{front.name}": _switch for front in FRONT_ENDS},
    **{f"{LEVELS}.{component}": cfg.log_level for component in voice_settings.COMPONENTS},
    VAULT_KEY: _text,
    SOCKET_KEY: _socket,
}


def applies_at_restart(key: str) -> bool:
    """The log levels apply at once; each other key of the process applies only after a restart."""
    return not key.startswith(f"{LEVELS}.")


@dataclass(frozen=True)
class Configurations:
    """The configuration of each component of the process. ``fronts``: the front ends, by name."""
    process: cfg.ComponentConfig
    service: cfg.ComponentConfig
    web: cfg.ComponentConfig
    console: cfg.ComponentConfig
    fronts: dict[str, cfg.ComponentConfig]

    def all(self) -> list[cfg.ComponentConfig]:
        """Each configuration, in the order of the console."""
        return [self.process, self.service, self.web, self.console, *self.fronts.values()]

    def enabled(self) -> list[FrontEndStart]:
        """The front ends that the configuration of the process turns on."""
        return [front for front in FRONT_ENDS if self.process.conf.get_bool(f"{SECTION}.{front.name}")]

    @property
    def vault(self) -> str:
        return self.process.values.get_str(VAULT_KEY)

    def check(self) -> None:
        """The checks of each component for the start. Raise ConfigError."""
        for config in self.all():
            config.check()


def _local(folder: Path | None, name: str) -> Path | None:
    return folder / name if folder is not None else None


def load(folder: Path | None = CONFIG_DIR) -> Configurations:
    """Load the configuration of each component: its default file and its local file in ``folder``. None: no local
    files. A configuration that a component refuses raises ConfigError."""
    fronts: dict[str, cfg.ComponentConfig] = {}
    process_conf = cfg.ConfigFile(path=CONFIG_FILE, validators=VALIDATORS, local_path=_local(folder=folder, name=LOCAL_FILE))

    def check_process(conf: cfg.ConfigFile) -> None:
        """A front end is on, and each front end that is on can start."""
        turned_on = [front for front in FRONT_ENDS if conf.get_bool(f"{SECTION}.{front.name}")]
        if not turned_on:
            names = ", ".join(f"{SECTION}.{front.name}" for front in FRONT_ENDS)
            raise cfg.ConfigError(f"no front end is on: set one of {names} to true in {conf.shown_path}")
        for front in turned_on:
            front.check(conf=fronts[front.name].conf)

    for front in FRONT_ENDS:
        own = front.config(local_path=_local(folder=folder, name=f"{front.name}.yaml"))
        fronts[front.name] = cfg.ComponentConfig(name=own.name, conf=own.conf, at_restart=own.at_restart,
                                                 check=_front_check(front=front, process=process_conf))
    return Configurations(
        process=cfg.ComponentConfig(name=NAME, conf=process_conf, at_restart=applies_at_restart, check=check_process),
        service=voice_settings.config(local_path=_local(folder=folder, name=voice_settings.LOCAL_CONFIG.name)),
        web=web_settings.config(local_path=_local(folder=folder, name=web_settings.LOCAL_FILE)),
        console=console_settings.config(local_path=_local(folder=folder, name=console_settings.LOCAL_FILE)),
        fronts=fronts)


def _front_check(front: FrontEndStart, process: cfg.ConfigFile) -> Callable[[cfg.ConfigFile], None]:
    """The check of the configuration of a front end: only a front end that is on must be able to start."""
    def check(conf: cfg.ConfigFile) -> None:
        if process.get_bool(f"{SECTION}.{front.name}"):
            front.check(conf=conf)
    return check


def load_for_start(folder: Path | None = CONFIG_DIR) -> Configurations:
    """Load the configuration of each component for the start. A configuration that stops the start raises
    ConfigError."""
    configs = load(folder=folder)
    configs.check()
    return configs


def needs_web_server(configs: Configurations) -> bool:
    """Each front end that is on needs the web server: without it, no front end can work."""
    return all(front.needs_web_server for front in configs.enabled())


def secret_refs(configs: Configurations) -> list[SecretRef]:
    """The secrets of voice_client and of each front end that is on."""
    service = credentials.from_config(conf=configs.service.conf, vault=configs.vault)
    fronts = [ref for front in configs.enabled() for ref in front.secret_refs(conf=configs.fronts[front.name].conf)]
    return [*service.refs(), *fronts]


__all__ = ["CONFIG_FILE", "Configurations", "FRONT_ENDS", "LOCAL_FILE", "LOG_FILE", "NAME", "VALIDATORS",
           "applies_at_restart", "load", "load_for_start", "needs_web_server", "secret_refs"]
