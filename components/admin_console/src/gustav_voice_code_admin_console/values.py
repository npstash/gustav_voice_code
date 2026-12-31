"""The configuration values as form fields: the list of the settings, and the change of the text of a form into a
value."""
from __future__ import annotations

import enum
import io
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs, settings
from gustav_voice_code_voice_client.jsontypes import JsonValue
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

LEVEL_PREFIX = "logging.levels."
SHOWN_MAX = 120                  # a longer value is cut in the list; the form shows all of it
# The console shows these sections of each component and changes none of them: a wrong value can end the access to the
# console, or needs a file or a secret that only the deployment gives.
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
    """A setting of a component in the list. ``waits``: the value applies only after the next restart."""
    component: str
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
    """A section of the configuration of one component. ``file``: the local file of the component."""
    component: str
    file: str
    name: str
    settings: list[Setting]
    read_only: bool


class ServiceSettings:
    """The settings of the service: the configuration of each component of the process, with its default values.

    Each component gives its configuration with its checks and its rule for a restart. The console changes a copy and
    gives it back to the component: the component checks it and writes its own local file. ``levels`` is the
    configuration that owns the log levels: the one of the process.
    """

    def __init__(self, configs: Sequence[cfg.ComponentConfig], levels: cfg.ComponentConfig):
        self._configs = {config.name: config for config in configs}
        self._levels = levels

    def config(self, component: str) -> cfg.ComponentConfig:
        """The configuration of a component. Raise ConfigError for a name that is no component."""
        found = self._configs.get(component)
        if found is None:
            raise cfg.ConfigError("there is no such component")
        return found

    @staticmethod
    def _is_read_only(config: cfg.ComponentConfig, key: str) -> bool:
        secret_keys = [name for name, validator in config.conf.validators.items() if validator is cfg.secret_ref]
        return key.split(".")[0] in READ_ONLY_SECTIONS or any(
            key == secret or key.startswith(f"{secret}.") for secret in secret_keys)

    def is_read_only(self, component: str, key: str) -> bool:
        return self._is_read_only(config=self.config(component=component), key=key)

    def at_restart(self, component: str, key: str) -> bool:
        return self.config(component=component).at_restart(key)

    def sections(self) -> list[Section]:
        """Each setting, by component and section, in the order of the components and of their default files."""
        found: list[Section] = []
        for config in self._configs.values():
            by_section: dict[str, list[Setting]] = {}
            for key, default in config.conf.default_items():
                by_section.setdefault(key.split(".")[0], []).append(
                    self._setting(config=config, key=key, default=default))
            file = config.conf.local_path.name if config.conf.local_path is not None else f"{config.name}.yaml"
            found.extend(Section(component=config.name, file=file, name=name, settings=items,
                                 read_only=all(item.read_only for item in items))
                         for name, items in by_section.items())
        return found

    def _setting(self, config: cfg.ComponentConfig, key: str, default: JsonValue) -> Setting:
        value = config.conf.get(key)
        at_restart = config.at_restart(key)
        return Setting(component=config.name, key=key, kind=kind_of(value=value), text=text_of(value=value),
                       shown=shown(value=value), default=shown(value=default), is_default=value == default,
                       at_restart=at_restart, waits=at_restart and value != config.values.get(key),
                       read_only=self._is_read_only(config=config, key=key))

    def _changeable(self, component: str, key: str) -> cfg.ComponentConfig:
        config = self.config(component=component)
        if key not in dict(config.conf.default_items()):
            raise cfg.ConfigError("there is no such setting")
        if self._is_read_only(config=config, key=key):
            raise cfg.ConfigError("the console cannot change this setting")
        return config

    def change(self, component: str, key: str, text: str) -> None:
        """Set a setting of a component to the value of the text of its form. Raise ConfigError."""
        config = self._changeable(component=component, key=key)
        changed = config.copy()
        changed.set(key=key, value=value_of(text=text, current=changed.get(key), default=changed.default(key)), save=False)
        config.take(changed=changed)
        self._apply(config=config, keys=[key])

    def reset(self, component: str, key: str) -> None:
        """Set a setting of a component back to its default value. Raise ConfigError."""
        config = self._changeable(component=component, key=key)
        changed = config.copy()
        changed.reset(key=key, save=False)
        config.take(changed=changed)
        self._apply(config=config, keys=[key])

    def set_levels(self, components: Iterable[str], level: str) -> None:
        """Set the log level of components of the log lines, in the configuration of the process. Raise
        ConfigError."""
        keys = [f"{LEVEL_PREFIX}{component}" for component in components]
        changed = self._levels.copy()
        for key in keys:
            changed.set(key=key, value=level, save=False)
        self._levels.take(changed=changed)
        self._apply(config=self._levels, keys=keys)

    def _apply(self, config: cfg.ComponentConfig, keys: Iterable[str]) -> None:
        """The log levels are not read from the configuration again."""
        if config is not self._levels:
            return
        for key in keys:
            if key.startswith(LEVEL_PREFIX):
                logs.set_level(component=key.removeprefix(LEVEL_PREFIX), level=config.conf.get_str(key))


COMPONENTS = settings.COMPONENTS

__all__ = ["COMPONENTS", "FieldKind", "Section", "ServiceSettings", "Setting", "kind_of", "shown", "text_of", "value_of"]
