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
    assert {language: (pairs.default, list(pairs.pairs)) for language, pairs in found.voice_pairs.items()} == {
        "en": ("en-1", ["en-1", "en-2", "en-3", "en-4"]), "pl": ("pl-1", ["pl-1", "pl-2", "pl-3", "pl-4"])}
    assert [pair.method for pair in found.voice_pairs["pl"].pairs.values()] == ["phonemes", "phonemes", "split", "split"]
    split = found.voice_pairs["en"].pair(name="en-4")
    assert (split.voice(part="en"), split.voice(part="pl")) == ("piper_en_us_amy_medium", "piper_pl_gosia_medium")
    assert found.voice_pairs["en"].pair(name=None).name == found.voice_pairs["en"].pair(name="removed").name == "en-1"
    assert "thank you" in found.hallucinations["en"] and "dziękuję" in found.hallucinations["pl"]
    assert "uh" in found.fillers["en"] and "ten" in found.numbers["en"] and "sto" in found.numbers["pl"]
    assert found.prompt().startswith("Claude, Claude Code") and found.vocabulary_prompt["pl"] == ""
    assert handler.lines == []


def test_the_file_of_the_machine_merges_by_key(tmp_path: Path) -> None:
    host = tmp_path / "languages.yaml"
    host.write_text("messages:\n  error:\n    en: Failure.\nvoice_pairs:\n  pl:\n    default: pl-5\n    pairs:\n"
                    "      pl-5: {title: Own, method: split, voices: {pl: piper_pl_gosia_medium, en: "
                    "piper_en_us_amy_medium}}\n      pl-1: {title: Changed}\n"
                    "vocabulary_prompt:\n  pl: \"Jira, Confluence.\"\nfillers:\n  en: [er]\n", encoding="utf-8")
    found = load(host=host)
    assert (found.messages.text(key="error", language="en"),
            found.messages.text(key="error", language="pl")) == ("Failure.", "Błąd.")
    polish = found.voice_pairs["pl"]
    assert polish.default == "pl-5" and polish.pair(name=None).title == "Own"      # a pair of the machine
    assert (polish.pairs["pl-1"].title, polish.pairs["pl-1"].method) == ("Changed", "phonemes")   # the rest stays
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
                    "voice_pairs:\n"
                    + "".join(f"  {language}:\n    pairs:\n" + "".join(
                        f"      {language}-{number}: {{voices: {{de: piper_de_thorsten_medium}}}}\n"
                        for number in range(1, 5)) for language in ("en", "pl"))
                    + "  de:\n    default: de-1\n    pairs:\n      de-1: {title: Thorsten, method: split, voices: "
                    "{en: piper_en_us_amy_medium, pl: piper_pl_gosia_medium, de: piper_de_thorsten_medium}}\n"
                    "vocabulary_prompt:\n  de: \"\"\nhallucinations:\n  de: []\nfillers:\n  de: []\nnumbers:\n  de: []\n",
                    encoding="utf-8")
    with pytest.raises(cfg.ConfigError, match=r"messages\.unreachable: no entry for de"):
        load(host=host)


def test_a_wrong_value_stops_the_start(tmp_path: Path) -> None:
    host = tmp_path / "languages.yaml"
    for text, error in (("messages:\n  error:\n    en: [a]\n", "messages.error.en: give a text"),
                        ("default: de\n", "default: 'de' is not in languages"),
                        ("voice_pairs:\n  pl:\n    pairs:\n      pl-1: {method: espeak}\n",
                         "voice_pairs.pl.pairs.pl-1.method: give one of"),
                        ("voice_pairs:\n  pl:\n    pairs:\n      pl-1: {voices: {pl: piper_en_us_amy_medium}}\n",
                         "is not in voices.pl"),
                        ("voice_pairs:\n  pl:\n    pairs:\n      pl-1: {title: \" \"}\n", "pl-1.title: give a text"),
                        ("voice_pairs:\n  pl:\n    default: en-1\n", "voice_pairs.pl.default: 'en-1' is not in"),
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
