"""The messages that the voice client speaks to the user, e.g. "Server not reachable.".

The default file ``config/messages.yaml`` holds a text in each language for each message key. A file
``messages.yaml`` in the configuration folder of the machine overrides single texts or adds languages.
The voice client reads both files only at the start.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs

log = logs.get("feedback")

# The keys of the messages that the voice client speaks.
KEYS = ("incomplete", "no_command", "unreachable", "stopped", "busy", "refused", "retrying", "delivery_failed",
        "session_gone", "empty_reply", "error", "too_short")


class Messages:
    """The text of each message key in each language. An empty text is not spoken."""

    def __init__(self, texts: Mapping[str, Mapping[str, str]]):
        self._texts = {key: dict(by_language) for key, by_language in texts.items()}

    def languages(self) -> set[str]:
        """The languages of the texts. Each language has a text for each key."""
        return {language for by_language in self._texts.values() for language in by_language}

    def text(self, key: str, language: str) -> str:
        """The text of a message key in a language. Raise KeyError for an unknown key or language."""
        return self._texts[key][language]


def _read(path: Path) -> dict[str, dict[str, str]]:
    """The texts of one file, by key and language. Raise ConfigError for a file of a wrong form."""
    try:
        data: object = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise cfg.ConfigError(f"{path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise cfg.ConfigError(f"{path}: give a mapping of message keys to texts by language")
    texts: dict[str, dict[str, str]] = {}
    for key, by_language in data.items():
        if not isinstance(by_language, dict):
            raise cfg.ConfigError(f"{path}: {key}: give a mapping of languages to texts, e.g. {{en: Error.}}")
        for language, text in by_language.items():
            if not isinstance(text, str):
                raise cfg.ConfigError(f"{path}: {key}.{language}: give a text")
        texts[str(key)] = {str(language): text for language, text in by_language.items()}
    return texts


def load(*, default_path: Path, host_path: Path, languages: Iterable[str]) -> Messages:
    """Read the default file, then the file of the machine if it exists, and merge them by key and language.

    Raise ConfigError when a file has a wrong form, when a language of the files has no text for a key, or when a
    language of ``languages`` has no texts. An unknown key and an empty text give a WARNING.
    """
    texts = _read(path=default_path)
    paths = [default_path]
    if host_path.is_file():
        paths.append(host_path)
        for key, by_language in _read(path=host_path).items():
            texts.setdefault(key, {}).update(by_language)
    where = " and ".join(str(p) for p in paths)
    for key in sorted(set(texts) - set(KEYS)):
        log.warning("Messages: the key %s in %s is not a message key: it is ignored", key, where)
        del texts[key]
    found = {language for by_language in texts.values() for language in by_language}
    for language in sorted(found):
        missing = [key for key in KEYS if language not in texts.get(key, {})]
        if missing:
            raise cfg.ConfigError(f"{where}: the language {language} has no text for {', '.join(missing)}")
    without = sorted(set(languages) - found)
    if without:
        raise cfg.ConfigError(f"{where}: the languages {', '.join(without)} of the voices have no messages")
    for key in KEYS:
        for language, text in sorted(texts.get(key, {}).items()):
            if not text.strip():
                log.warning("Messages: the text of %s in %s is empty: it is not spoken", key, language)
    return Messages(texts)


__all__ = ["KEYS", "Messages", "load"]
