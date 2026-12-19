"""CI tests of the language of the words of a sentence (REQ-154), with fake word frequencies."""
from collections.abc import Mapping

from gustav_voice_code_voice_client.multilingual import FOREIGN_MARGIN, Span, is_identifier, spans

LANGUAGES = {"en", "pl"}

# Zipf frequencies (en, pl). A missing word is unknown in both languages.
TABLE: Mapping[str, tuple[float, float]] = {
    "testy": (2.5, 4.4), "w": (5.2, 7.6), "github": (3.2, 2.4), "actions": (4.8, 2.3), "przeszły": (0.0, 4.1),
    "a": (7.4, 6.9), "pull": (4.8, 3.2), "request": (4.8, 2.7), "do": (6.4, 7.1), "main": (5.2, 3.5),
    "claude": (3.8, 3.7), "test": (5.2, 4.6), "the": (7.7, 5.7), "meeting": (5.2, 3.3), "with": (6.9, 4.5),
    "paweł": (1.5, 4.7), "is": (7.1, 4.8), "at": (6.7, 4.4), "łódź": (1.8, 4.7), "ma": (4.6, 6.5),
}


class FakeWords:
    def load(self) -> None:
        pass

    def zipf(self, word: str, language: str) -> float:
        en, pl = TABLE.get(word.lower(), (0.0, 0.0))
        return en if language == "en" else pl


def test_neighbour_words_make_one_span_and_the_punctuation_stays_in_the_sentence() -> None:
    text = "Testy w GitHub Actions przeszły, a pull request do main."
    result = spans(text, "pl", LANGUAGES, FakeWords())
    assert result == [Span("pl", "Testy w "), Span("en", "GitHub Actions"), Span("pl", " przeszły, a "),
                      Span("en", "pull request"), Span("pl", " do "), Span("en", "main"), Span("pl", ".")]
    assert "".join(s.text for s in result) == text


def test_a_word_needs_the_margin_to_change_its_language() -> None:
    # claude: en 3.8, pl 3.7; test: en 5.2, pl 4.6. Both differences are below FOREIGN_MARGIN.
    assert FOREIGN_MARGIN == 1.0
    assert spans("Claude test.", "pl", LANGUAGES, FakeWords()) == [Span("pl", "Claude test.")]


def test_polish_names_in_an_english_sentence() -> None:
    result = spans("The meeting with Paweł is at Łódź.", "en", LANGUAGES, FakeWords())
    assert [s for s in result if s.language == "pl"] == [Span("pl", "Paweł"), Span("pl", "Łódź")]


def test_identifiers_are_english_and_unknown_words_numbers_and_one_letter_keep_the_sentence_language() -> None:
    assert all(is_identifier(w) for w in ("gustav_voice_code", "GitHub", "config.yaml", "src/app", "v2"))
    assert not any(is_identifier(w) for w in ("README", "push", "2026", "don't"))
    result = spans("Plik config.yaml ma 3 linie, zmergowany w gustav_voice_code.", "pl", LANGUAGES, FakeWords())
    assert [s.text for s in result if s.language == "en"] == ["config.yaml", "gustav_voice_code"]
    # "w" is more frequent in Polish, but it has one letter; "ma" is Polish by its frequency.
    english = spans("A w ma.", "en", LANGUAGES, FakeWords())
    assert [s.text for s in english if s.language == "pl"] == ["ma"]


def test_one_language_or_no_other_language_gives_one_span() -> None:
    assert spans("GitHub Actions", "en", LANGUAGES, FakeWords()) == [Span("en", "GitHub Actions")]
    assert spans("Testy w GitHub", "pl", {"pl"}, FakeWords()) == [Span("pl", "Testy w GitHub")]
    assert spans("", "pl", LANGUAGES, FakeWords()) == []
