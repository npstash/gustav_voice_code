"""The spoken messages: the default file, the file of the machine, and the checks at the start."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import logs, settings, spoken_messages


class Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def load(host: Path, languages: tuple[str, ...] = ("en", "pl")) -> spoken_messages.Messages:
    return spoken_messages.load(default_path=settings.DEFAULT_MESSAGES_FILE, host_path=host, languages=languages)


def test_the_default_file_has_each_key_in_english_and_polish(tmp_path: Path) -> None:
    handler = Warnings()
    logs.add_handler(handler)
    messages = load(host=tmp_path / "none.yaml")
    assert messages.languages() == {"en", "pl"}
    assert messages.text("unreachable", "en") == "Server not reachable."
    assert messages.text("unreachable", "pl") == "Serwer jest niedostępny."
    assert all(messages.text(key, language).strip() for key in spoken_messages.KEYS for language in ("en", "pl"))
    assert handler.lines == []


def test_the_file_of_the_machine_overrides_texts_and_adds_a_language(tmp_path: Path) -> None:
    host = tmp_path / "messages.yaml"
    lines = [f"{key}:\n  de: \"{key} de\"" for key in spoken_messages.KEYS]
    lines[spoken_messages.KEYS.index("error")] = "error:\n  en: Failure.\n  de: Fehler."
    host.write_text("\n".join(lines) + "\n", encoding="utf-8")
    messages = load(host=host)
    assert messages.languages() == {"en", "pl", "de"}
    assert messages.text("error", "en") == "Failure."
    assert messages.text("error", "pl") == "Błąd."
    assert (messages.text("error", "de"), messages.text("busy", "de")) == ("Fehler.", "busy de")


def test_a_language_without_a_key_or_without_messages_stops_the_start(tmp_path: Path) -> None:
    host = tmp_path / "messages.yaml"
    host.write_text("error:\n  de: Fehler.\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="the language de has no text for incomplete"):
        load(host=host)
    with pytest.raises(cfg.ConfigError, match="the languages fr of the voices have no messages"):
        load(host=tmp_path / "none.yaml", languages=("en", "fr"))


def test_a_wrong_value_stops_the_start(tmp_path: Path) -> None:
    host = tmp_path / "messages.yaml"
    for text, error in (("error:\n  en: [a]\n", "error.en: give a text"),
                        ("error: Failure.\n", "error: give a mapping of languages"),
                        ("- error\n", "give a mapping of message keys"),
                        ("error: {en: \"a\"\n", str(host))):
        host.write_text(text, encoding="utf-8")
        with pytest.raises(cfg.ConfigError, match=error.replace("[", r"\[").replace(".", r"\.")):
            load(host=host)


def test_an_unknown_key_and_an_empty_text_give_a_warning(tmp_path: Path) -> None:
    handler = Warnings()
    logs.add_handler(handler)
    host = tmp_path / "messages.yaml"
    host.write_text("old_key:\n  en: Old.\nbusy:\n  pl: \"\"\n", encoding="utf-8")
    messages = load(host=host)
    assert messages.text("busy", "pl") == "" and messages.text("busy", "en") == "The agent is busy."
    assert any("old_key" in line and "ignored" in line for line in handler.lines)
    assert any("busy in pl is empty" in line for line in handler.lines)
    with pytest.raises(KeyError):
        messages.text("old_key", "en")
