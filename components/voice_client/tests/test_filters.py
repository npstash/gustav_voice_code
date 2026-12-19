"""The filters of a transcript: each rule drops a made-up text and keeps a real command."""
from __future__ import annotations

from gustav_voice_code_voice_client.filters import FilterValues, prompt_echo, reject_reason, repeated, word_ratio
from gustav_voice_code_voice_client.transcriber import ModelText, Transcript

VALUES = FilterValues(agree_below_ms=1300, agree_min_ratio=0.5, short_speech_min=0.78, repeat_max=4, repeat_group_max=4,
                      prompt_echo_terms=3, hallucinations={"en": ["thank you"], "pl": ["dziękuję"]},
                      fillers={"en": ["uh"], "pl": ["yyy"]}, numbers={"en": ["one", "twenty"], "pl": ["dwa"]},
                      languages=("en", "pl"), prompt_terms=("Claude", "GitHub", "issue", "YAML", "JSON", "API", "SDK."),
                      fallback_language="en")


def two(first: str, second: str, language: str | None = "en") -> Transcript:
    return Transcript(text=first, language=language,
                      models=(ModelText(model="whisper", text=first), ModelText(model="parakeet", text=second)))


def test_a_text_with_no_words_is_dropped() -> None:
    assert reject_reason(transcript=two(first=" . ", second=""), speech_ms=3000, speech_score=1.0, values=VALUES) == "no text"


def test_a_model_with_no_words_drops_the_utterance_at_each_length() -> None:
    for speech_ms in (400, 5000):
        reason = reject_reason(transcript=two(first="Thank you.", second=""), speech_ms=speech_ms, speech_score=1.0, values=VALUES)
        assert reason == "a model gives no text"


def test_a_language_that_the_system_does_not_support_is_dropped() -> None:
    reason = reject_reason(transcript=two(first="Gracias amigo.", second="Gracias amigo.", language="es"),
                           speech_ms=3000, speech_score=1.0, values=VALUES)
    assert reason == "the language es is not supported"
    assert reject_reason(transcript=two(first="Tak, zrób to.", second="Tak, zrób to.", language="pl"),
                         speech_ms=3000, speech_score=1.0, values=VALUES) is None


def test_repeated_words_and_an_echo_of_the_prompt_are_dropped() -> None:
    assert repeated(text="Cine che ha tre? Cine che ha tre? Cine che ha tre? Cine che ha tre?", count=4, group_max=4)
    assert repeated(text="PARTICIP, PARTICIP, PARTICIP, PARTICIP", count=4, group_max=4)
    assert not repeated(text="no no no, I mean the other branch", count=4, group_max=4)
    assert prompt_echo(text="YAML, JSON, API, PARTICIP", terms=VALUES.prompt_terms, terms_min=3)
    assert not prompt_echo(text="Open the issue in GitHub", terms=VALUES.prompt_terms, terms_min=3)
    reason = reject_reason(transcript=two(first="YAML, JSON, API, SDK", second="Thanks for watching."),
                           speech_ms=3000, speech_score=1.0, values=VALUES)
    assert reason == "terms of the vocabulary prompt"
    # A real command with prompt terms in a row: both models give the same words, so it goes on.
    assert reject_reason(transcript=two(first="Open the YAML, JSON, API docs.", second="open the yaml json api docs"),
                         speech_ms=3000, speech_score=1.0, values=VALUES) is None


def test_a_short_utterance_goes_on_only_if_the_models_agree() -> None:
    assert reject_reason(transcript=two(first="Thank you.", second="Okay."), speech_ms=1200, speech_score=1.0,
                         values=VALUES) == "1200 ms of speech and the models do not agree"
    assert reject_reason(transcript=two(first="Yes.", second="yes"), speech_ms=400, speech_score=1.0, values=VALUES) is None


def test_a_known_made_up_phrase_goes_on_only_if_the_models_agree_at_each_length() -> None:
    reason = reject_reason(transcript=two(first="Dziękuję.", second="Yeah, okay.", language="pl"), speech_ms=5000, speech_score=1.0,
                           values=VALUES)
    assert reason == "a known made-up phrase and the models do not agree"
    assert reject_reason(transcript=two(first="Thank you.", second="Thank you."), speech_ms=400, speech_score=1.0, values=VALUES) is None


def test_a_long_utterance_goes_on_only_if_the_models_agree_in_enough_words() -> None:
    assert reject_reason(transcript=two(first="Skąd to się nie hipoteta, że upaną?",
                                        second="Skąd właściwie hipoteza żółtoną?", language="pl"),
                         speech_ms=1760, speech_score=1.0, values=VALUES) == "the models agree in 0.18 of the words"
    # Fillers and numbers do not count: one model writes digits, the other words.
    assert word_ratio(first="Count from 1 to 20.", second="Uh count from one to twenty.",
                      ignored=frozenset({"uh", "one", "twenty"})) == 1.0
    assert reject_reason(transcript=two(first="Ah, but the guard phrase is disabled.",
                                        second="Ah, but the guard praise is disabled."),
                         speech_ms=2400, speech_score=1.0, values=VALUES) is None


def test_an_audio_service_with_one_text_gives_only_the_checks_of_the_text() -> None:
    assert reject_reason(transcript=Transcript(text="Thank you.", language="en"), speech_ms=400, speech_score=1.0, values=VALUES) is None
    assert reject_reason(transcript=Transcript(text="", language=None), speech_ms=400, speech_score=1.0, values=VALUES) == "no text"
    assert reject_reason(transcript=Transcript(text="YAML, JSON, API, SDK", language="en"), speech_ms=3000,
                         speech_score=1.0, values=VALUES) is None           # no echo check with one text


def test_a_short_utterance_needs_the_minimum_speech_score() -> None:
    transcript = two(first="Yes.", second="Yes.")
    assert reject_reason(transcript=transcript, speech_ms=480, speech_score=0.6,
                         values=VALUES) == "480 ms of speech with the speech score 0.60"
    assert reject_reason(transcript=transcript, speech_ms=480, speech_score=0.85, values=VALUES) is None
    assert reject_reason(transcript=transcript, speech_ms=2000, speech_score=0.6, values=VALUES) is None   # long


def test_the_lists_of_the_detected_language_apply_to_the_text_of_each_model() -> None:
    # The Polish phrase is not made up in an English transcript, and the English phrase is made up in it.
    assert reject_reason(transcript=two(first="Wait.", second="Dziękuję.", language="en"), speech_ms=3000,
                         speech_score=1.0, values=VALUES) == "the models agree in 0.00 of the words"
    assert reject_reason(transcript=two(first="Wait.", second="Thank you.", language="en"), speech_ms=3000,
                         speech_score=1.0, values=VALUES) == "a known made-up phrase and the models do not agree"
