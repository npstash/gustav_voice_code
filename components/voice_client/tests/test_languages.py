"""The language settings: the default file, the file of the machine, and the checks at the start."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import languages, logs, settings


class Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def load(host: Path) -> languages.LanguageSettings:
    return languages.load(default_path=settings.DEFAULT_LANGUAGES_FILE, host_path=host)


def test_the_default_file_has_each_kind_for_english_and_polish(tmp_path: Path) -> None:
    handler = Warnings()
    logs.add_handler(handler)
    found = load(host=tmp_path / "none.yaml")
    assert (found.languages, found.default, found.split.identifier_language) == (("en", "pl"), "en", "en")
    assert (found.split.foreign_margin, found.split.own_common_min) == (1.0, 4.5)
    assert found.messages.text(key="unreachable", language="pl") == "Serwer jest niedostępny."
    assert all(found.messages.text(key=key, language=lang).strip() for key in languages.KEYS for lang in ("en", "pl"))
    assert (found.sentences["en"].method, found.sentences["pl"].method) == ("phonemes", "phonemes")
    assert "thank you" in found.hallucinations["en"] and "dziękuję" in found.hallucinations["pl"]
    assert "uh" in found.fillers["en"] and "ten" in found.numbers["en"] and "sto" in found.numbers["pl"]
    assert found.prompt().startswith("Claude, Claude Code") and found.vocabulary_prompt["pl"] == ""
    assert handler.lines == []


def test_the_file_of_the_machine_merges_by_key(tmp_path: Path) -> None:
    host = tmp_path / "languages.yaml"
    host.write_text("messages:\n  error:\n    en: Failure.\nsentences:\n  pl:\n    method: split\n"
                    "vocabulary_prompt:\n  pl: \"Jira, Confluence.\"\nfillers:\n  en: [er]\n", encoding="utf-8")
    found = load(host=host)
    assert (found.messages.text(key="error", language="en"),
            found.messages.text(key="error", language="pl")) == ("Failure.", "Błąd.")
    assert found.sentences["pl"].method == "split"
    assert found.sentences["pl"].voices["pl"] == "piper_pl_mc_speech_medium"      # the rest of the default stays
    assert found.prompt().endswith("SDK. Jira, Confluence.")
    assert found.prompt_terms()[-3:] == ["SDK.", "Jira", "Confluence."]           # no term of two languages
    assert found.fillers["en"] == ["er"]                                          # a list replaces the default


def test_a_new_language_needs_an_entry_of_each_kind(tmp_path: Path) -> None:
    host = tmp_path / "languages.yaml"
    host.write_text("languages: [en, pl, de]\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match="voices: no entry for de"):
        load(host=host)


def test_a_message_without_a_text_of_a_new_language_names_its_key(tmp_path: Path) -> None:
    host = tmp_path / "languages.yaml"
    host.write_text("languages: [en, pl, de]\n"
                    "voices:\n  de: [piper_de_thorsten_medium]\n"
                    "sentences:\n"
                    "  en:\n    voices:\n      de: piper_de_thorsten_medium\n"
                    "  pl:\n    voices:\n      de: piper_de_thorsten_medium\n"
                    "  de:\n    method: split\n    voices:\n      en: piper_en_us_amy_medium\n"
                    "      pl: piper_pl_gosia_medium\n      de: piper_de_thorsten_medium\n"
                    "vocabulary_prompt:\n  de: \"\"\nhallucinations:\n  de: []\nfillers:\n  de: []\nnumbers:\n  de: []\n",
                    encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match=r"messages\.unreachable: no entry for de"):
        load(host=host)


def test_a_wrong_value_stops_the_start(tmp_path: Path) -> None:
    host = tmp_path / "languages.yaml"
    for text, error in (("messages:\n  error:\n    en: [a]\n", "messages.error.en: give a text"),
                        ("default: de\n", "default: 'de' is not in languages"),
                        ("sentences:\n  pl:\n    method: espeak\n", "sentences.pl.method: give one of"),
                        ("sentences:\n  pl:\n    voices:\n      pl: piper_en_us_amy_medium\n",
                         "is not in voices.pl"),
                        ("own_common_min: high\n", "own_common_min: give a number"),
                        ("foreign_margin: -1\n", "foreign_margin: give a number of 0 or more"),
                        ("own_common_min: -0.5\n", "own_common_min: give a number of 0 or more"),
                        ("languages: [en, pl, en]\n", "languages: give each language one time"),
                        ("old_kind: 1\n", "unknown keys: old_kind"),
                        ("- error\n", "give a mapping of setting kinds"),
                        ("default: {en: \"a\"\n", str(host))):
        host.write_text(text, encoding="utf-8")
        with pytest.raises(cfg.ConfigError, match=error.replace("[", r"\[").replace(".", r"\.")):
            load(host=host)


def test_an_unknown_message_key_and_an_empty_text_give_a_warning(tmp_path: Path) -> None:
    handler = Warnings()
    logs.add_handler(handler)
    host = tmp_path / "languages.yaml"
    host.write_text("messages:\n  old_key:\n    en: Old.\n    pl: Stary.\n  busy:\n    pl: \"\"\n", encoding="utf-8")
    found = load(host=host)
    assert found.messages.text(key="busy", language="pl") == ""
    assert found.messages.text(key="busy", language="en") == "The agent is busy."
    assert any("old_key" in line and "ignored" in line for line in handler.lines)
    assert any("busy in pl is empty" in line for line in handler.lines)
    with pytest.raises(KeyError):
        found.messages.text(key="old_key", language="en")
