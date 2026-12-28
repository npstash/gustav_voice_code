"""The configuration values as form fields: the list of the settings, and the change of the text of a form into a
value."""
from __future__ import annotations

import enum
import io
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs, settings
from gustav_voice_code_voice_client.jsontypes import JsonValue
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

LEVEL_PREFIX = "logging.levels."
SHOWN_MAX = 120                  # a longer value is cut in the list; the form shows all of it
# The console shows these sections and changes none of them: a wrong value can end the access to the console, or
# needs a file or a secret that only the deployment gives.
READ_ONLY_SECTIONS = frozenset({"credentials", "database", "web", "models", "host_models"})


class FieldKind(enum.StrEnum):
    """The form field of a value."""
    FLAG = "flag"
    LINE = "line"
    TEXT = "text"                # a text of more than one line
    LIST = "list"                # one item in each line
    MAPPING = "mapping"          # YAML


def kind_of(value: JsonValue) -> FieldKind:
    if isinstance(value, bool):
        return FieldKind.FLAG
    if isinstance(value, list):
        return FieldKind.LIST
    if isinstance(value, dict):
        return FieldKind.MAPPING
    return FieldKind.TEXT if isinstance(value, str) and "\n" in value else FieldKind.LINE


def _yaml() -> YAML:
    yaml = YAML(typ="safe")
    yaml.default_flow_style = False
    return yaml


def text_of(value: JsonValue) -> str:
    """The text of a value in its form field."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "\n".join(item if isinstance(item, str) else json.dumps(item) for item in value)
    if isinstance(value, dict):
        if not value:
            return ""
        out = io.StringIO()
        _yaml().dump(value, out)
        return out.getvalue()
    return "" if value is None else str(value)


def shown(value: JsonValue) -> str:
    """The value in one line of the list."""
    text = text_of(value=value)
    line = ", ".join(part for part in text.splitlines() if part.strip()) if text else "(empty)"
    return line if len(line) <= SHOWN_MAX else f"{line[:SHOWN_MAX]}…"


def value_of(text: str, current: JsonValue, default: JsonValue = None) -> JsonValue:
    """The value of the text of a form field, with the type of ``current``. ``default`` gives the type of the items
    of an empty list. Raise ConfigError."""
    text = text.replace("\r\n", "\n")
    if isinstance(current, dict):
        try:
            loaded: object = _yaml().load(text) if text.strip() else {}
        except (YAMLError, RecursionError, ValueError):
            raise cfg.ConfigError("the text is not valid YAML") from None
        value = cfg.plain(loaded)
        if not isinstance(value, dict):
            raise cfg.ConfigError("give a mapping: one 'name: value' in each line")
        return value
    if isinstance(current, list):
        items = current or (default if isinstance(default, list) else [])
        sample = items[0] if items else ""
        return [cfg.parse_value(text=line, current=sample) for line in text.split("\n") if line.strip()]
    if isinstance(current, str):
        return text
    return cfg.parse_value(text=text, current=current)


@dataclass(frozen=True)
class Setting:
    """A setting of the service in the list. ``waits``: the value applies only after the next restart."""
    key: str
    kind: FieldKind
    text: str
    shown: str
    default: str
    is_default: bool
    at_restart: bool
    waits: bool
    read_only: bool


@dataclass(frozen=True)
class Section:
    name: str
    settings: list[Setting]
    read_only: bool


class ServiceSettings:
    """The settings of the service: the configuration of the process with its default values.

    ``values``: the values with which the process runs. ``check(conf)`` raises ConfigError for a configuration that
    stops the next start.
    """

    def __init__(self, conf: cfg.ConfigFile, values: cfg.StartValues, at_restart: Callable[[str], bool],
                 check: Callable[[cfg.ConfigFile], None]):
        self._conf = conf
        self._values = values
        self._at_restart = at_restart
        self._check = check
        self._secret_keys = tuple(key for key, validator in conf.validators.items() if validator is cfg.secret_ref)

    def is_read_only(self, key: str) -> bool:
        return key.split(".")[0] in READ_ONLY_SECTIONS or any(
            key == secret or key.startswith(f"{secret}.") for secret in self._secret_keys)

    def sections(self) -> list[Section]:
        """Each setting, by section, in the order of the default files."""
        found: dict[str, list[Setting]] = {}
        for key, default in self._conf.default_items():
            found.setdefault(key.split(".")[0], []).append(self._setting(key=key, default=default))
        return [Section(name=name, settings=items, read_only=all(item.read_only for item in items))
                for name, items in found.items()]

    def _setting(self, key: str, default: JsonValue) -> Setting:
        value = self._conf.get(key)
        at_restart = self._at_restart(key)
        return Setting(key=key, kind=kind_of(value=value), text=text_of(value=value), shown=shown(value=value),
                       default=shown(value=default), is_default=value == default, at_restart=at_restart,
                       waits=at_restart and value != self._values.get(key), read_only=self.is_read_only(key=key))

    def _changeable(self, key: str) -> None:
        if key not in dict(self._conf.default_items()):
            raise cfg.ConfigError("there is no such setting")
        if self.is_read_only(key=key):
            raise cfg.ConfigError("the console cannot change this setting")

    def change(self, key: str, text: str) -> None:
        """Set a setting to the value of the text of its form. Raise ConfigError."""
        self._changeable(key=key)
        value = value_of(text=text, current=self._conf.get(key), default=self._conf.default(key))
        with self._conf.checked_change(check=self._check):
            self._conf.set(key, value, save=False)
        self._apply(keys=[key])

    def reset(self, key: str) -> None:
        """Set a setting back to its default value. Raise ConfigError."""
        self._changeable(key=key)
        with self._conf.checked_change(check=self._check):
            self._conf.reset(key, save=False)
        self._apply(keys=[key])

    def set_levels(self, components: Iterable[str], level: str) -> None:
        """Set the log level of components of the voice client. Raise ConfigError."""
        keys = [f"{LEVEL_PREFIX}{component}" for component in components]
        with self._conf.checked_change(check=self._check):
            for key in keys:
                self._conf.set(key, level, save=False)
        self._apply(keys=keys)

    def _apply(self, keys: Iterable[str]) -> None:
        """The log levels are not read from the configuration again."""
        for key in keys:
            if key.startswith(LEVEL_PREFIX):
                logs.set_level(component=key.removeprefix(LEVEL_PREFIX), level=self._conf.get_str(key))


COMPONENTS = settings.COMPONENTS

__all__ = ["COMPONENTS", "FieldKind", "Section", "ServiceSettings", "Setting", "kind_of", "shown", "text_of", "value_of"]
