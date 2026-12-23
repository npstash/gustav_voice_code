"""The language settings of the voice client: languages, voices, prompts, filter words, phrases and spoken messages.

The default file ``config/languages.yaml`` holds each setting, grouped by kind, with an entry for each language.
A file ``languages.yaml`` in the configuration folder of the machine overrides single values: a mapping merges
by key, each other value replaces the default. The voice client reads both files only at the start.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.multilingual import METHODS, SplitRules

log = logs.get("feedback")

# The keys of the messages that the voice client speaks.
KEYS = ("unreachable", "stopped", "busy", "refused", "retrying", "delivery_failed",
        "session_gone", "empty_reply", "error")
# The keys of the phrases that the speech filters put into a spoken text.
PHRASE_KEYS = ("code_omitted",)
# The kinds with an entry for each language.
_BY_LANGUAGE = ("voices", "sentences", "vocabulary_prompt", "hallucinations", "fillers", "numbers")
_TOP_KEYS = frozenset({"languages", "default", "identifier_language", "foreign_margin", "own_common_min", "messages",
                       "phrases", *_BY_LANGUAGE})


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


@dataclass(frozen=True)
class SentenceVoices:
    """For a sentence language: the method for parts in other languages and the voice of each part language."""

    method: str
    voices: Mapping[str, str]


@dataclass(frozen=True)
class LanguageSettings:
    languages: tuple[str, ...]                      # SUPPORTED_LANGUAGES
    default: str                                    # DEFAULT_LANGUAGE
    split: SplitRules                               # IDENTIFIER_LANGUAGE, FOREIGN_MARGIN, OWN_COMMON_MIN
    voices: Mapping[str, list[str]]
    sentences: Mapping[str, SentenceVoices]
    vocabulary_prompt: Mapping[str, str]
    hallucinations: Mapping[str, list[str]]
    fillers: Mapping[str, list[str]]
    numbers: Mapping[str, list[str]]
    messages: Messages
    phrases: Messages                               # the phrases of the speech filters, by key

    def prompt(self) -> str:
        """The prompt for the audio service: the prompts of all languages together."""
        return " ".join(text.strip() for text in (self.vocabulary_prompt[lang] for lang in self.languages)
                        if text.strip())

    def all_fillers(self) -> frozenset[str]:
        """The filler words of all languages."""
        return frozenset(word for language in self.languages for word in self.fillers[language])

    def prompt_terms(self) -> list[str]:
        """The terms of the prompts of all languages. A comma separates the terms of the prompt of a language."""
        return [term.strip() for language in self.languages for term in self.vocabulary_prompt[language].split(",")
                if term.strip()]


def _read(path: Path) -> JsonObject:
    try:
        data: object = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except (OSError, YAMLError) as exc:
        raise cfg.ConfigError(f"{path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise cfg.ConfigError(f"{path}: give a mapping of setting kinds")
    return {str(key): cfg.plain(value) for key, value in data.items()}


def _merge(base: JsonObject, override: JsonObject) -> JsonObject:
    merged: JsonObject = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        merged[key] = _merge(current, value) if isinstance(current, dict) and isinstance(value, dict) else value
    return merged


def _mapping(where: str, key: str, value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise cfg.ConfigError(f"{where}: {key}: give a mapping")
    return value


def _str_list(where: str, key: str, value: JsonValue) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise cfg.ConfigError(f"{where}: {key}: give a list of texts")
    return [str(item) for item in value]


def _text(where: str, key: str, value: JsonValue) -> str:
    if not isinstance(value, str):
        raise cfg.ConfigError(f"{where}: {key}: give a text")
    return value


def _number(where: str, key: str, value: JsonValue) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise cfg.ConfigError(f"{where}: {key}: give a number of 0 or more")
    return float(value)


def _by_language(where: str, data: JsonObject, kind: str, languages: tuple[str, ...],
                 name: str | None = None) -> dict[str, JsonValue]:
    """The entries of a kind for each language. ``name``: the name of the kind in an error, if not ``kind``."""
    label = name or kind
    entries = _mapping(where=where, key=label, value=data.get(kind))
    missing = [language for language in languages if language not in entries]
    if missing:
        raise cfg.ConfigError(f"{where}: {label}: no entry for {', '.join(missing)}")
    unknown = sorted(set(entries) - set(languages))
    if unknown:
        raise cfg.ConfigError(f"{where}: {label}: {', '.join(unknown)} is not in languages")
    return entries


def _sentences(where: str, data: JsonObject, languages: tuple[str, ...],
               voices: Mapping[str, list[str]]) -> dict[str, SentenceVoices]:
    result: dict[str, SentenceVoices] = {}
    for sentence, value in _by_language(where=where, data=data, kind="sentences", languages=languages).items():
        entry = _mapping(where=where, key=f"sentences.{sentence}", value=value)
        method = _text(where=where, key=f"sentences.{sentence}.method", value=entry.get("method"))
        if method not in METHODS:
            raise cfg.ConfigError(f"{where}: sentences.{sentence}.method: give one of {', '.join(METHODS)}")
        parts = _mapping(where=where, key=f"sentences.{sentence}.voices", value=entry.get("voices"))
        chosen: dict[str, str] = {}
        for part in languages:
            key = f"sentences.{sentence}.voices.{part}"
            name = _text(where=where, key=key, value=parts.get(part))
            if name not in voices[part]:
                raise cfg.ConfigError(f"{where}: {key}: the voice '{name}' is not in voices.{part}")
            chosen[part] = name
        result[sentence] = SentenceVoices(method=method, voices=chosen)
    return result


def _messages(where: str, data: JsonObject, languages: tuple[str, ...], kind: str = "messages",
              keys: tuple[str, ...] = KEYS) -> Messages:
    """The texts of a kind with a text in each language for each key: the messages or the phrases."""
    entries = _mapping(where=where, key=kind, value=data.get(kind))
    texts: dict[str, dict[str, str]] = {}
    for key, value in entries.items():
        if key not in keys:
            log.warning("Languages: the %s key %s in %s is not a %s key: it is ignored", kind[:-1], key, where,
                        kind[:-1])
            continue
        by_language = _by_language(where=where, data=entries, kind=key, languages=languages, name=f"{kind}.{key}")
        texts[key] = {language: _text(where=where, key=f"{kind}.{key}.{language}", value=text)
                      for language, text in by_language.items()}
    missing = [key for key in keys if key not in texts]
    if missing:
        raise cfg.ConfigError(f"{where}: {kind}: no text for {', '.join(missing)}")
    for key in keys:
        for language, text in sorted(texts[key].items()):
            if not text.strip():
                log.warning("Languages: the %s %s in %s is empty: it is not spoken", kind[:-1], key, language)
    return Messages(texts=texts)


def load(*, default_path: Path, host_path: Path) -> LanguageSettings:
    """Read the default file, then the file of the machine if it exists, and merge them by key.

    Raise ConfigError when a value has a wrong form, or when a kind has no entry for a language.
    """
    data = _read(path=default_path)
    paths = [default_path]
    if host_path.is_file():
        paths.append(host_path)
        data = _merge(base=data, override=_read(path=host_path))
    where = " and ".join(str(p) for p in paths)
    unknown = sorted(set(data) - _TOP_KEYS)
    if unknown:
        raise cfg.ConfigError(f"{where}: unknown keys: {', '.join(unknown)}")
    languages = tuple(_str_list(where=where, key="languages", value=data.get("languages")))
    if not languages:
        raise cfg.ConfigError(f"{where}: languages: give at least one language")
    if len(set(languages)) != len(languages):
        raise cfg.ConfigError(f"{where}: languages: give each language one time")
    default = _text(where=where, key="default", value=data.get("default"))
    identifier = _text(where=where, key="identifier_language", value=data.get("identifier_language"))
    for key, value in (("default", default), ("identifier_language", identifier)):
        if value not in languages:
            raise cfg.ConfigError(f"{where}: {key}: '{value}' is not in languages")
    voices = {language: _str_list(where=where, key=f"voices.{language}", value=value)
              for language, value in _by_language(where=where, data=data, kind="voices", languages=languages).items()}

    def lists(kind: str) -> dict[str, list[str]]:
        entries = _by_language(where=where, data=data, kind=kind, languages=languages)
        return {language: [] if value == [] else _str_list(where=where, key=f"{kind}.{language}", value=value)
                for language, value in entries.items()}

    return LanguageSettings(
        languages=languages,
        default=default,
        split=SplitRules(identifier_language=identifier,
                         foreign_margin=_number(where=where, key="foreign_margin", value=data.get("foreign_margin")),
                         own_common_min=_number(where=where, key="own_common_min", value=data.get("own_common_min"))),
        voices=voices,
        sentences=_sentences(where=where, data=data, languages=languages, voices=voices),
        vocabulary_prompt={language: _text(where=where, key=f"vocabulary_prompt.{language}", value=value)
                           for language, value in _by_language(where=where, data=data, kind="vocabulary_prompt",
                                                               languages=languages).items()},
        hallucinations=lists(kind="hallucinations"),
        fillers=lists(kind="fillers"),
        numbers=lists(kind="numbers"),
        messages=_messages(where=where, data=data, languages=languages),
        phrases=_messages(where=where, data=data, languages=languages, kind="phrases", keys=PHRASE_KEYS))


__all__ = ["KEYS", "LanguageSettings", "Messages", "PHRASE_KEYS", "SentenceVoices", "load"]
