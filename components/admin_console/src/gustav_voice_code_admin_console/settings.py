"""The configuration of admin_console: the section console, in its default file and its own local file console.yaml."""
from __future__ import annotations

from pathlib import Path

from gustav_voice_code_voice_client import config as cfg

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
NAME = "console"
LOCAL_FILE = f"{NAME}.yaml"
IDLE_KEY = "console.idle_min"
SESSION_MAX_KEY = "console.session_max_h"

VALIDATORS: dict[str, cfg.Validator] = {
    IDLE_KEY: cfg.number_range(1),
    SESSION_MAX_KEY: cfg.number_range(0.1),
}


def applies_at_restart(key: str) -> bool:
    """Each key of the console applies only after a restart."""
    return True


def config(local_path: Path | None, path: Path = CONFIG_FILE) -> cfg.ComponentConfig:
    """The configuration of admin_console, with its rule for a restart."""
    return cfg.ComponentConfig(name=NAME, conf=cfg.ConfigFile(path=path, validators=VALIDATORS, local_path=local_path),
                               at_restart=applies_at_restart)
