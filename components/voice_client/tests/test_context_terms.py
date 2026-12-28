"""CI tests of the context terms of the prompt: the score of a word and the selection of the terms of a reply."""
from gustav_voice_code_voice_client.context_terms import TermRules, context_terms, score

RULES = TermRules(score_min=1.0, terms_max=10)
LANGUAGES = ("en", "pl")


class Frequencies:
    """Word frequencies of the test: the listed words with their Zipf frequency in English, the other words are
    unknown. Polish knows only ``dobrze``."""

    ENGLISH = {"the": 7.7, "change": 5.5, "reply": 4.9, "tests": 4.6, "fallback": 2.7, "android": 3.5,
               "whisper": 3.6, "ssh": 3.0, "run": 5.9, "and": 7.5, "see": 6.3, "with": 7.2}

    def load(self) -> None:
        pass

    def zipf(self, word: str, language: str) -> float:
        if language == "pl":
            return 5.0 if word.lower() == "dobrze" else 0.0
        return self.ENGLISH.get(word.lower(), 0.0)


WORDS = Frequencies()


def test_the_score_adds_the_rarity_the_code_shape_and_the_name_shape() -> None:
    def of(word: str, start: bool = False) -> float:
        return round(score(word=word, sentence_start=start, languages=LANGUAGES, words=WORDS), 2)

    assert of("change") == 0.0                          # a common word
    assert of("fallback") == 1.3                        # 4 minus its Zipf frequency
    assert of("dobrze") == 0.0                          # the highest frequency of the languages counts
    assert of("vaultkeeper") == 4.0                     # no language knows it
    assert of("maya_auth") == 6.0                       # an underscore
    assert of("speechTiming") == 6.0                    # camel case
    assert of("config.yaml") == 6.0                     # a dot
    assert of("nuc15") == 6.0                           # digits together with letters
    assert of("speech_timing.py") == 8.0                # both code shapes
    assert of("maya-auth") == 4.0                       # a hyphen is no code shape
    assert of("SSH") == 2.0 and of("SSH", start=True) == 2.0    # an acronym, also at the start of a sentence
    assert of("Android") == 1.5                         # a capital letter in the middle of a sentence
    assert of("Android", start=True) == 0.5


def test_the_terms_with_the_highest_scores_come_last_and_common_words_are_no_terms() -> None:
    reply = "Run the tests with maya_auth and see Android. Whisper and SSH, see the change."
    assert context_terms(reply=reply, vocabulary=[], languages=LANGUAGES, words=WORDS, rules=RULES) == [
        "Android", "SSH", "maya_auth"]
    # "Whisper" starts a sentence: 0.4 is less than the minimum. "Android" in the middle of a sentence: 1.5.


def test_the_limits_of_the_selection() -> None:
    reply = "Use vaultkeeper, then gizmo_one and gizmo_two and gizmo_three. Use VAULTKEEPER again."
    terms = context_terms(reply=reply, vocabulary=[], languages=LANGUAGES, words=WORDS,
                          rules=TermRules(score_min=1.0, terms_max=2))
    assert terms == ["gizmo_two", "gizmo_one"]          # the same score: the earlier term of the reply is kept first
    every = context_terms(reply=reply, vocabulary=[], languages=LANGUAGES, words=WORDS, rules=RULES)
    assert every.count("vaultkeeper") == 1 and "VAULTKEEPER" not in every    # each term counts once
    assert every[-3:] == ["gizmo_three", "gizmo_two", "gizmo_one"]
    assert context_terms(reply=reply, vocabulary=[], languages=LANGUAGES, words=WORDS,
                         rules=TermRules(score_min=10.0, terms_max=10)) == []
    assert context_terms(reply=reply, vocabulary=[], languages=LANGUAGES, words=WORDS,
                         rules=TermRules(score_min=1.0, terms_max=0)) == []


def test_short_words_numbers_and_the_terms_of_the_vocabulary_are_no_terms() -> None:
    reply = "Set qx to 4711 in Cowork and GitHub Actions with zorblat."
    terms = context_terms(reply=reply, vocabulary=["Cowork", "GitHub Actions"], languages=LANGUAGES, words=WORDS,
                          rules=RULES)
    assert terms == ["zorblat", "Set"]
    # "qx" is short, 4711 is a number, "Cowork", "GitHub" and "Actions" are words of the vocabulary. The test
    # frequencies do not know "Set".
