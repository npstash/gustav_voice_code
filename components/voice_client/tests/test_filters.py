"""The filters of a transcript: each rule drops a made-up text and keeps a real command."""
from __future__ import annotations

from gustav_voice_code_voice_client.filters import FilterValues, prompt_echo, reject_reason, repeated, word_ratio
from gustav_voice_code_voice_client.transcriber import ModelText, Transcript

VALUES = FilterValues(agree_below_ms=1300, agree_min_ratio=0.5, hallucinations=["thank you", "dziękuję"],
                      languages=("en", "pl"), vocabulary_prompt="Claude, GitHub, issue, YAML, JSON, API, SDK.")


def two(first: str, second: str, language: str | None = "en") -> Transcript:
    return Transcript(text=first, language=language,
                      models=(ModelText(model="whisper", text=first), ModelText(model="parakeet", text=second)))


def test_a_text_with_no_words_is_dropped() -> None:
    assert reject_reason(transcript=two(first=" . ", second=""), speech_ms=3000, values=VALUES) == "no text"


def test_a_model_with_no_words_drops_the_utterance_at_each_length() -> None:
    for speech_ms in (400, 5000):
        reason = reject_reason(transcript=two(first="Thank you.", second=""), speech_ms=speech_ms, values=VALUES)
        assert reason == "a model gives no text"


def test_a_language_that_the_system_does_not_support_is_dropped() -> None:
    reason = reject_reason(transcript=two(first="Gracias amigo.", second="Gracias amigo.", language="es"),
                           speech_ms=3000, values=VALUES)
    assert reason == "the language es is not supported"
    assert reject_reason(transcript=two(first="Tak, zrób to.", second="Tak, zrób to.", language="pl"),
                         speech_ms=3000, values=VALUES) is None


def test_repeated_words_and_an_echo_of_the_prompt_are_dropped() -> None:
    assert repeated(text="Cine che ha tre? Cine che ha tre? Cine che ha tre? Cine che ha tre?")
    assert repeated(text="PARTICIP, PARTICIP, PARTICIP, PARTICIP")
    assert not repeated(text="no no no, I mean the other branch")
    assert prompt_echo(text="YAML, JSON, API, PARTICIP", prompt=VALUES.vocabulary_prompt)
    assert not prompt_echo(text="Open the issue in GitHub", prompt=VALUES.vocabulary_prompt)
    reason = reject_reason(transcript=two(first="YAML, JSON, API, SDK", second="YAML JSON API SDK"), speech_ms=3000,
                           values=VALUES)
    assert reason == "terms of the vocabulary prompt"


def test_a_short_utterance_goes_on_only_if_the_models_agree() -> None:
    assert reject_reason(transcript=two(first="Thank you.", second="Okay."), speech_ms=1200,
                         values=VALUES) == "1200 ms of speech and the models do not agree"
    assert reject_reason(transcript=two(first="Yes.", second="yes"), speech_ms=400, values=VALUES) is None


def test_a_known_made_up_phrase_goes_on_only_if_the_models_agree_at_each_length() -> None:
    reason = reject_reason(transcript=two(first="Dziękuję.", second="Yeah, okay.", language="pl"), speech_ms=5000,
                           values=VALUES)
    assert reason == "a known made-up phrase and the models do not agree"
    assert reject_reason(transcript=two(first="Thank you.", second="Thank you."), speech_ms=400, values=VALUES) is None


def test_a_long_utterance_goes_on_only_if_the_models_agree_in_enough_words() -> None:
    assert reject_reason(transcript=two(first="Skąd to się nie hipoteta, że upaną?",
                                        second="Skąd właściwie hipoteza żółtoną?", language="pl"),
                         speech_ms=1760, values=VALUES) == "the models agree in 0.18 of the words"
    # Fillers and numbers do not count: one model writes digits, the other words.
    assert word_ratio(first="Count from 1 to 20.", second="Uh count from one to twenty.") == 1.0
    assert reject_reason(transcript=two(first="Ah, but the guard phrase is disabled.",
                                        second="Ah, but the guard praise is disabled."),
                         speech_ms=2400, values=VALUES) is None


def test_an_audio_service_with_one_text_gives_only_the_checks_of_the_text() -> None:
    assert reject_reason(transcript=Transcript(text="Thank you.", language="en"), speech_ms=400, values=VALUES) is None
    assert reject_reason(transcript=Transcript(text="", language=None), speech_ms=400, values=VALUES) == "no text"
