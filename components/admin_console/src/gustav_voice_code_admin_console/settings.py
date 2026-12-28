"""The configuration of admin_console: the section console."""
from __future__ import annotations

from pathlib import Path

from gustav_voice_code_voice_client import config as cfg

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
IDLE_KEY = "console.idle_min"
SESSION_MAX_KEY = "console.session_max_h"

VALIDATORS: dict[str, cfg.Validator] = {
    IDLE_KEY: cfg.number_range(1),
    SESSION_MAX_KEY: cfg.number_range(0.1),
}
