"""Which models the configuration uses, and where their files are."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gustav_voice_code_voice_client.config import ConfigError, as_str
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.languages import LanguageSettings


def all_models(conf_get: Callable[[str], JsonValue]) -> JsonObject:
    """The models of the section models and the models of this machine in the section host_models."""
    found: JsonObject = {}
    for section in ("models", "host_models"):
        models = conf_get(section)
        if not isinstance(models, dict):
            raise ConfigError(f"the section {section} is no mapping")
        twice = sorted(found.keys() & models.keys())
        if twice:
            raise ConfigError(f"the section {section} has a model of the section models: {', '.join(twice)}")
        found.update(models)
    return found


class ModelPlan:
    """The models of each stage and language."""

    def __init__(self, conf_get: Callable[[str], JsonValue], models_dir: Path, languages: LanguageSettings):
        self.get = conf_get
        self.languages = languages
        self.models: JsonObject = all_models(conf_get=conf_get)
        self.dir = Path(models_dir)

    def _str(self, key: str) -> str:
        return as_str(key, self.get(key))

    def voice_names(self, language: str) -> list[str]:
        """The voices that exist for a language. Each of them is downloaded or copied."""
        return list(self.languages.voices[language])

    def voice_roles(self) -> dict[str, dict[str, str]]:
        """For each sentence language: the voice of each part language."""
        return {sentence: dict(voices.voices) for sentence, voices in self.languages.sentences.items()}

    def used_voices(self) -> list[str]:
        """The voices that a sentence language uses. Only these load into memory."""
        return list(dict.fromkeys(name for roles in self.voice_roles().values() for name in roles.values()))

    def vad_name(self) -> str:
        return self._str("vad.model")

    def names(self) -> list[str]:
        """All models that the configuration uses."""
        voices = (name for lang in self.languages.languages for name in self.voice_names(language=lang))
        names = [*voices, self.vad_name()]
        return list(dict.fromkeys(names))

    def folder(self, name: str) -> Path:
        return self.dir / name

    def file(self, name: str, suffix: str) -> Path:
        """The first file of a model with the suffix, from the configured files of the model."""
        entry = self.models[name]
        files = entry.get("files") if isinstance(entry, dict) else None
        for item in files if isinstance(files, list) else []:
            if isinstance(item, str):
                rel = item
            elif isinstance(item, dict) and isinstance(item.get("path"), str):
                rel = Path(str(item["path"])).name
            elif isinstance(item, dict) and isinstance(item.get("url"), str):
                rel = Path(str(item["url"])).name
            else:
                continue
            if rel.endswith(suffix):
                return self.folder(name) / rel
        for path in sorted(self.folder(name).rglob(f"*{suffix}")):
            return path
        raise FileNotFoundError(f"the model {name} has no file *{suffix}")
