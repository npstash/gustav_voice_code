"""CI tests of the times of the spoken words: the word times of a text, and the channel voice that
gives the times of each sentence and of the whole speech."""
import asyncio
from collections.abc import AsyncIterator, Sequence

from gustav_voice_code_voice_client.feedback import Sentence, SpeechChannel, sentence_positions, sentences
from gustav_voice_code_voice_client.outputs import Output, OutputKind, Outputs
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.speech import Speech
from gustav_voice_code_voice_client.speech_filters import DEFAULT_NAMES, FilterContext, SpeechFilters
from gustav_voice_code_voice_client.timing import (SpokenWord, WordTime, estimate, timed, word_spans, words_json,
                                                  words_of_json)

RATE = 1000             # 1 sample is 1 ms: 2 bytes of PCM


def test_the_words_of_a_text_are_its_runs_without_white_space() -> None:
    assert word_spans("  Two words, here.\nNext ") == [(2, 5), (6, 12), (13, 18), (19, 23)]
    assert word_spans("") == [] and word_spans("   ") == []


def test_estimated_times_split_the_time_over_the_words_by_their_character_counts() -> None:
    words = estimate(text="ab cd efgh", start_ms=100, end_ms=900)         # 8 characters in 800 ms
    assert words == [WordTime(0, 2, 100, 300), WordTime(3, 5, 300, 500), WordTime(6, 10, 500, 900)]
    assert estimate(text="", start_ms=0, end_ms=500) == []
    assert estimate(text="one", start_ms=200, end_ms=100) == [WordTime(0, 3, 200, 200)]       # no negative time


def test_measured_times_go_to_the_words_in_order_or_are_estimated_when_the_counts_differ() -> None:
    assert timed(text="one two", times_ms=[(10, 200), (250, 400)]) == [WordTime(0, 3, 10, 200),
                                                                        WordTime(4, 7, 250, 400)]
    # Three measured times for two words: the words share the time from the first start to the last end.
    assert timed(text="one two", times_ms=[(10, 100), (100, 200), (200, 400)]) == [
        WordTime(0, 3, 10, 205), WordTime(4, 7, 205, 400)]
    assert timed(text="one two", times_ms=[]) == [WordTime(0, 3, 0, 0), WordTime(4, 7, 0, 0)]


def test_the_positions_of_a_word_exclude_its_punctuation_and_a_run_without_a_letter_is_no_word() -> None:
    # "—" has a measured time but no letter or digit: it is no spoken word.
    assert timed(text="(Yes), — \"done.\"", times_ms=[(0, 100), (100, 150), (150, 400)]) == [
        WordTime(1, 4, 0, 100), WordTime(10, 14, 150, 400)]
    assert estimate(text="Hi, you!", start_ms=0, end_ms=700) == [WordTime(0, 2, 0, 300), WordTime(4, 7, 300, 700)]


def test_the_words_go_to_json_and_back() -> None:
    words = (SpokenWord(start=0, end=3, text_start=2, text_end=5, start_ms=10, end_ms=200),
             SpokenWord(start=4, end=7, text_start=8, text_end=20, start_ms=250, end_ms=400))
    text = words_json(words)
    assert text == ('[{"start":0,"end":3,"text_start":2,"text_end":5,"start_ms":10,"end_ms":200},'
                    '{"start":4,"end":7,"text_start":8,"text_end":20,"start_ms":250,"end_ms":400}]')
    assert words_of_json(text) == words
    assert words_of_json("[]") == ()
    assert words_of_json(None) is None
    for bad in ("not json", "{}", '[{"start": 1}]', '[{"start":"a","end":3,"start_ms":1,"end_ms":2}]', "[1]",
                '[{"start":0,"end":3,"start_ms":10,"end_ms":200}]',               # a word without the text positions
                '[{"start":0,"end":3,"text_start":true,"text_end":5,"start_ms":10,"end_ms":200}]'):
        assert words_of_json(bad) is None
    assert WordTime(0, 3, 10, 200).shifted(characters=5, ms=1000) == WordTime(5, 8, 1010, 1200)


def test_each_sentence_has_the_position_of_its_first_character() -> None:
    text = "One. Two words!\n\n  Three? Four"
    assert sentence_positions(text) == [Sentence(0, "One."), Sentence(5, "Two words!"), Sentence(19, "Three?"),
                                        Sentence(26, "Four")]
    assert sentences(text) == ["One.", "Two words!", "Three?", "Four"]
    assert sentence_positions("") == [] and sentence_positions("  ") == []
    assert all(text[s.start:s.start + len(s.text)] == s.text for s in sentence_positions(text))


def pcm_ms(ms: int) -> Pcm:
    return Pcm(b"\x00\x00" * ms, RATE)


def test_the_channel_voice_gives_the_words_of_each_sentence_before_it_plays_and_all_words_at_the_end() -> None:
    """Each word takes 100 ms of its part; a part has 50 ms of silence at its end."""
    async def scenario() -> tuple[list[tuple[str, object]], Output]:
        events: list[tuple[str, object]] = []

        async def play(parts: AsyncIterator[Pcm]) -> None:
            async for pcm in parts:
                events.append(("play", len(pcm.data) // 2))

        async def parts(sentence: str, language: str) -> AsyncIterator[Speech]:
            spans = word_spans(sentence)
            words = tuple(WordTime(start, end, 100 * n, 100 * n + 100) for n, (start, end) in enumerate(spans))
            events.append(("make", sentence))
            yield Speech(pcm=pcm_ms(100 * len(spans) + 50), words=words)

        def on_sentence(output: Output, words: Sequence[SpokenWord]) -> None:
            events.append(("sentence", tuple(words)))

        def on_spoken(output: Output, words: Sequence[SpokenWord], complete: bool) -> None:
            events.append(("spoken", (tuple(words), complete)))

        outputs = Outputs(lambda channel, default: default)
        outputs.add(SpeechChannel(play, parts, 0.0, on_sentence=on_sentence, on_spoken=on_spoken))
        spoken = SpeechFilters.of(DEFAULT_NAMES).apply(text="**One** two. Three!",
                                                       context=FilterContext(language="en", code_omitted="code omitted"))
        output = Output(OutputKind.REPLY, "**One** two. Three!", "en", spoken=spoken)
        await outputs.send(output)
        return events, output

    events, output = asyncio.run(scenario())
    # The text positions are in the text of the entry: "**One** two. Three!".
    first = (SpokenWord(start=0, end=3, text_start=2, text_end=5, start_ms=0, end_ms=100),
             SpokenWord(start=4, end=8, text_start=8, text_end=12, start_ms=100, end_ms=200))
    second = (SpokenWord(start=9, end=15, text_start=13, text_end=19, start_ms=250, end_ms=350),)   # after 250 ms
    assert events == [("make", "One two."), ("sentence", first), ("play", 250), ("make", "Three!"),
                      ("sentence", second), ("play", 150), ("spoken", (first + second, True))] or \
        events == [("make", "One two."), ("sentence", first), ("make", "Three!"), ("sentence", second),
                   ("play", 250), ("play", 150), ("spoken", (first + second, True))]
    assert [output.speech_text[w.start:w.end] for w in first + second] == ["One", "two.", "Three!"]
    assert [output.text[w.text_start:w.text_end] for w in first + second] == ["One", "two.", "Three!"]
    assert events.index(("sentence", first)) < events.index(("play", 250))     # the words come before the playback


def test_a_cut_speech_gives_only_the_words_that_were_made() -> None:
    async def scenario() -> list[tuple[tuple[SpokenWord, ...], bool]]:
        spoken: list[tuple[tuple[SpokenWord, ...], bool]] = []
        channel: SpeechChannel | None = None

        async def play(parts: AsyncIterator[Pcm]) -> None:
            async for _ in parts:
                await asyncio.sleep(0.05)

        async def parts(sentence: str, language: str) -> AsyncIterator[Speech]:
            await asyncio.sleep(0.03)
            yield Speech(pcm=pcm_ms(100), words=(WordTime(0, len(sentence), 0, 100),))

        outputs = Outputs(lambda channel, default: default)
        channel = SpeechChannel(play, parts, 0.0, on_spoken=lambda o, w, c: spoken.append((tuple(w), c)))
        outputs.add(channel)
        sending = asyncio.ensure_future(outputs.send(Output(OutputKind.REPLY, "One. Two. Three. Four. Five.", "en")))
        await asyncio.sleep(0.1)
        channel.hold(active=True)                       # cuts the speech: the later sentences are not made
        await sending
        return spoken

    (words, complete), = asyncio.run(scenario())
    assert not complete and 1 <= len(words) < 5
    # An output without a spoken text: the text positions are the positions in the spoken text.
    assert words[0] == SpokenWord(start=0, end=4, text_start=0, text_end=4, start_ms=0, end_ms=100)
