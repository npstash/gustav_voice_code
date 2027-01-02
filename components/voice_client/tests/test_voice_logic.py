"""Tests of the voice processing logic, with fakes for the models and the VAD. They need no audio library."""
import asyncio
import time
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest

from gustav_voice_code_voice_client import guard
from gustav_voice_code_voice_client.feedback import Feedback, SpeechChannel, sentences
from gustav_voice_code_voice_client.outputs import Delivery, Output, OutputKind, Outputs
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.segmenter import FRAME_BYTES, Segmenter, Utterance
from gustav_voice_code_voice_client.speech import Speech

FRAME = FRAME_BYTES  # 32 ms of 16 kHz mono 16-bit
STEP = 0.032
SPEECH = b"\x01" * FRAME
SILENCE = b"\x00" * FRAME


def segmenter(*, silence_timeout_ms: int = 1500, max_utterance_ms: int = 90000) -> Segmenter:
    return Segmenter(lambda frame: frame[0] == 1, silence_timeout_ms=silence_timeout_ms, post_speech_ms=150,
                     min_utterance_ms=500, max_utterance_ms=max_utterance_ms)


def feed(seg: Segmenter, frames: list[bytes], start: float = 0.0) -> tuple[Utterance | None, float]:
    t = start
    for frame in frames:
        out = seg.feed(frame, t)
        t += STEP
        if out is not None:
            return out, t
    return None, t


# --- segmenter ---------------------------------------------------------------------------

def test_speech_pause_ends_utterance_and_cuts_after_the_last_speech() -> None:
    seg = segmenter()
    utterance, t = feed(seg, [SILENCE] * 5 + [SPEECH] * 40 + [SILENCE] * 100)
    assert utterance is not None
    assert utterance.reason == "pause"
    assert utterance.speech_ms == 40 * 32
    post = 16000 * 150 // 1000 * 2
    assert len(utterance.audio) == (5 + 40) * FRAME + post   # pre-roll, speech, 150 ms after it
    assert 0.0 <= t - (45 * STEP + 1.5) <= 2 * STEP          # the end comes SILENCE_TIMEOUT (1.5 s) after the last speech
    assert not seg.active


def test_pauses_shorter_than_the_silence_time_stay_inside() -> None:
    seg = segmenter()
    pause = int(1.0 / STEP)                                    # SAMPLE_PAUSE (1.0 s)
    utterance, _ = feed(seg, [SPEECH] * 20 + [SILENCE] * pause + [SPEECH] * 20 + [SILENCE] * 100)
    assert utterance is not None
    assert utterance.speech_ms == 40 * 32                      # one utterance with both parts


def test_packet_gap_counts_as_silence() -> None:
    seg = segmenter()
    _, t = feed(seg, [SPEECH] * 30)
    last_speech = t - STEP
    assert seg.check(last_speech + 1.49) is None              # just before SILENCE_TIMEOUT (1.5 s)
    utterance = seg.check(last_speech + 2.1)
    assert utterance is not None
    assert utterance.reason == "pause" and utterance.speech_ms == 30 * 32


def test_noise_is_discarded() -> None:
    seg = segmenter()
    dropped: list[Utterance] = []
    seg.on_noise = dropped.append
    utterance, _ = feed(seg, [SPEECH] * 10 + [SILENCE] * 100)
    assert utterance is None and not seg.active
    assert [(d.speech_ms, d.reason) for d in dropped] == [(320, "pause")] and dropped[0].audio.startswith(SPEECH)


def test_maximum_length_and_timer_start_at_first_speech() -> None:
    seg = segmenter(max_utterance_ms=1000)
    utterance, t = feed(seg, [SILENCE] * 100 + [SPEECH] * 200)
    assert utterance is not None
    assert utterance.reason == "max"
    assert 0.98 <= t - 100 * STEP <= 1.1     # the timer starts at the first speech, not at the silence
    again, _ = feed(seg, [SPEECH] * 30, start=t)
    assert again is None and seg.active      # a new utterance with a new timer


def test_frames_split_over_packets() -> None:
    seg = segmenter()
    data = (SPEECH * 30) + (SILENCE * 100)
    out = None
    t = 0.0
    for i in range(0, len(data), 640):                           # 20 ms packets
        out = seg.feed(data[i:i + 640], t) or out
        t += 0.02
    assert out is not None and out.speech_ms == 30 * 32


def test_reset_resets_the_vad_state() -> None:
    resets: list[int] = []
    seg = Segmenter(lambda frame: frame[0] == 1, silence_timeout_ms=2500, post_speech_ms=150,
                    min_utterance_ms=500, max_utterance_ms=90000, reset_vad=lambda: resets.append(1))
    feed(seg, [SPEECH] * 20 + [SILENCE] * 100)
    assert len(resets) >= 2                  # at start and at the end of the utterance


# --- guard ---------------------------------------------------------------------------------

GUARD = r"^gusta(v|w)(?P<command>.*)"
FILLERS = ("uh", "um", "mm", "hmm", "eh", "ah", "yyy", "eee", "mhm")


@pytest.mark.parametrize("raw,phrase,expected", [
    ("Gustav, fix the build.", GUARD, "fix the build"),
    ("gustaw napraw build", GUARD, "napraw build"),
    ("GUSTAV. Fix the build. Check it!", GUARD, "Fix the build. Check it"),
    ("Um, Gustav, uh, fix the build, hmm.", GUARD, "fix the build"),
    ("Gustav.", GUARD, ""),
    ("Fix the build.", GUARD, None),
    ("Fix the build, Gustav.", GUARD, None),
    ("Gustav, fix the build, check it.", r"^gusta(v|w)(?P<command>.*)check it$", "fix the build"),
    ("Gustav, fix the build, check, uh, it.", r"^gusta(v|w)(?P<command>.*)check it$", "fix the build"),
    ("Gustav, check it and fix the build", r"^gusta(v|w)(?P<command>.*)check it$", None),
    ("Fix the build, do it.", r"^do it\b|\bdo it$", "Fix the build"),
    ("Do it: fix the build.", r"^do it\b|\bdo it$", "fix the build"),
    ("Fix the build, um, do it.", r"^do it\b|\bdo it$", "Fix the build"),
    ("Can you do it differently", r"^do it\b|\bdo it$", None),
    ("Fix the bill, do its", r"^do it\b|\bdo it$", None),
    ("Napraw build, zrób to.", "zrób to$", "Napraw build"),
    ("Fix the build", "", "Fix the build"),
    ("Agent, run the tests.", "agent", "run the tests"),
    ("Um, AGENT, uh, run it. Check it!", "Agent", "run it. Check it"),
    ("Agents run the tests.", "agent", None),
    ("Ask the agent to run.", "agent", None),
    ("Let me think. Agent, run the tests.", "agent", None),
    ("Agent.", "agent", ""),
    ("Hey, agent: run the tests.", "hey agent", "run the tests"),
    ("Hey there", "hey agent", None),
])
def test_guard(raw: str, phrase: str, expected: str | None) -> None:
    assert guard.apply(raw=raw, phrase=phrase, fillers=FILLERS) == expected


@pytest.mark.parametrize(("raw", "phrase", "expected"), [
    ("agent um do it", "agent um", "do it"),                # a filler does not count in the phrase too
    ("um do it", "um", None),
    ("O’Neil do it", "o'neil", "do it"),
    ("o'neil do it", "O’Neil", "do it"),
    ("'Agent' open it", "agent", "open it"),
    ("żółw otwórz", unicodedata.normalize("NFD", "żółw"), "otwórz"),
])
def test_a_plain_guard_phrase_matches_each_form_of_its_words(raw: str, phrase: str, expected: str | None) -> None:
    assert guard.apply(raw=raw, phrase=phrase, fillers=["um"]) == expected


# --- sentences ------------------------------------------------------------------------------

def test_sentences() -> None:
    assert sentences("First one. Second one? Third!\nFourth line") == ["First one.", "Second one?", "Third!", "Fourth line"]
    assert sentences("Version 1.5 is out. Done.") == ["Version 1.5 is out.", "Done."]
    assert sentences("  ") == []


# --- status cues ------------------------------------------------------------------------------

class Recorder:
    def __init__(self) -> None:
        self.played: list[str | tuple[str, str]] = []
        self.clock = 0.0

    async def play(self, pcm: Pcm) -> None:
        self.played.append(pcm.data.decode())
        await asyncio.sleep(0.01)

    async def speak(self, text: str, language: str) -> Pcm:
        return Pcm(f"{language}:{text}".encode(), 22050)


def speech(play: Callable[[Pcm], Awaitable[None]], speak: Callable[[str, str], Awaitable[Pcm]],
           gaps: dict[str, float] | None = None, prebuffer_s: float = 0.0) -> Outputs:
    """The outputs with the channel voice. ``gaps``: the gap of each channel ID; the default is 0.

    ``play`` plays one part; ``speak`` makes the speech of a sentence as one part.
    """
    async def stream(parts: AsyncIterator[Pcm]) -> None:
        async for pcm in parts:
            await play(pcm)

    async def one_part(text: str, language: str) -> AsyncIterator[Speech]:
        yield Speech(pcm=await speak(text, language))

    outputs = Outputs(lambda channel, default: (gaps or {}).get(channel, default))
    outputs.add(SpeechChannel(stream, one_part, prebuffer_s))
    return outputs


def make_feedback(rec: Recorder, interval: float = 0.1, cooldown: float = 0.05) -> Feedback:
    return Feedback(speech(rec.play, rec.speak), first_s=lambda: interval, interval_s=lambda: interval,
                    cooldown_s=lambda: cooldown, clock=lambda: rec.clock)


def test_automatic_cues_speak_only_the_latest_status() -> None:
    async def scenario() -> list[str | tuple[str, str]]:
        rec = Recorder()
        fb = make_feedback(rec)
        fb.working(True)
        fb.on_status({"kind": "activity", "text": "reading a"})
        fb.on_status({"kind": "activity", "text": "editing b"})
        await asyncio.sleep(0.15)
        fb.on_status({"kind": "error", "text": "the API failed"})
        await asyncio.sleep(0.1)
        fb.working(False)
        await asyncio.sleep(0.15)
        return rec.played

    played = asyncio.run(scenario())
    assert played == ["en:editing b", "en:the API failed"]


def test_first_cue_has_its_own_delay() -> None:
    async def scenario() -> tuple[int, int, int]:
        rec = Recorder()
        fb = Feedback(speech(rec.play, rec.speak), first_s=lambda: 0.05, interval_s=lambda: 0.3,
                      cooldown_s=lambda: 0.0)
        fb.working(True)
        fb.on_status({"kind": "activity", "text": "running tests"})
        await asyncio.sleep(0.15)
        after_first = len(rec.played)
        await asyncio.sleep(0.1)               # 0.25 s: the interval after the first cue is not over
        before_second = len(rec.played)
        await asyncio.sleep(0.25)
        fb.working(False)
        return after_first, before_second, len(rec.played)

    assert asyncio.run(scenario()) == (1, 1, 2)


def test_first_status_after_the_first_delay_is_spoken_when_it_comes() -> None:
    async def scenario() -> tuple[int, int]:
        rec = Recorder()
        fb = Feedback(speech(rec.play, rec.speak), first_s=lambda: 0.02, interval_s=lambda: 10.0,
                      cooldown_s=lambda: 0.0)
        fb.working(True)
        await asyncio.sleep(0.1)
        before = len(rec.played)
        fb.on_status({"kind": "activity", "text": "running tests"})
        await asyncio.sleep(0.05)
        fb.working(False)
        return before, len(rec.played)

    assert asyncio.run(scenario()) == (0, 1)


def test_a_cue_is_spoken_in_the_language_of_its_status() -> None:
    async def scenario() -> list[str | tuple[str, str]]:
        rec = Recorder()
        fb = make_feedback(rec)
        fb.working(True)
        fb.on_status({"kind": "activity", "text": "Sprawdzam testy", "language": "pl"})
        await asyncio.sleep(0.15)
        fb.on_status({"kind": "error", "text": "the API failed"})     # no language: the current language
        await asyncio.sleep(0.1)
        fb.working(False)
        await asyncio.sleep(0.15)
        return rec.played

    assert asyncio.run(scenario()) == ["pl:Sprawdzam testy", "en:the API failed"]


def test_on_demand_cue_has_a_cooldown_and_resets_the_timer() -> None:
    async def scenario() -> tuple[bool, bool, list[str | tuple[str, str]], list[str | tuple[str, str]]]:
        rec = Recorder()
        fb = make_feedback(rec, interval=0.2, cooldown=10)
        fb.working(True)
        fb.on_status({"kind": "activity", "text": "running tests"})
        await asyncio.sleep(0.15)
        first = await fb.on_demand()
        rec.clock += 1
        second = await fb.on_demand()          # in the cooldown
        await asyncio.sleep(0.1)               # the old timer would fire at 0.2 s
        early = list(rec.played)
        await asyncio.sleep(0.15)              # a full interval after the cue
        fb.working(False)
        return first, second, early, rec.played

    first, second, early, played = asyncio.run(scenario())
    assert first is True and second is False
    assert early == ["en:running tests"]
    assert played == ["en:running tests", "en:running tests"]


def test_reply_waits_for_the_cue() -> None:
    async def scenario() -> list[str | tuple[str, str]]:
        rec = Recorder()

        async def slow_play(pcm: Pcm) -> None:
            rec.played.append(("start", pcm.data.decode()))
            await asyncio.sleep(0.05)
            rec.played.append(("end", pcm.data.decode()))

        fb = Feedback(speech(slow_play, rec.speak), first_s=lambda: 0.02, interval_s=lambda: 0.02, cooldown_s=lambda: 0)
        fb.working(True)
        fb.on_status({"kind": "activity", "text": "cue"})
        await asyncio.sleep(0.03)              # the cue plays now
        fb.working(False)
        await fb.say("the reply", "pl")
        return rec.played

    played = asyncio.run(scenario())
    assert played == [("start", "en:cue"), ("end", "en:cue"), ("start", "pl:the reply"), ("end", "pl:the reply")]


def test_each_output_of_a_channel_waits_for_the_gap() -> None:
    async def scenario() -> tuple[float, float]:
        ends: dict[str, float] = {}
        starts: dict[str, float] = {}

        async def play(pcm: Pcm) -> None:
            text = pcm.data.decode()
            starts[text] = time.monotonic()
            await asyncio.sleep(0.05)
            ends[text] = time.monotonic()

        async def speak(text: str, language: str) -> Pcm:
            return Pcm(text.encode(), 22050)

        fb = Feedback(speech(play, speak, {"voice": 0.3}), first_s=lambda: 0.02, interval_s=lambda: 0.02, cooldown_s=lambda: 0)
        fb.working(True)
        fb.on_status({"kind": "activity", "text": "cue"})
        await asyncio.sleep(0.03)              # the cue plays now
        fb.working(False)
        await fb.say("the reply", "en", kind=OutputKind.REPLY)
        await fb.say("a notice", "en", kind=OutputKind.NOTICE)
        return starts["the reply"] - ends["cue"], starts["a notice"] - ends["the reply"]

    after_cue, after_reply = asyncio.run(scenario())
    assert after_cue >= 0.29 and after_reply >= 0.29


def test_the_first_output_has_no_gap() -> None:
    async def scenario() -> float:
        started: list[float] = []

        async def play(pcm: Pcm) -> None:
            started.append(time.monotonic())

        async def speak(text: str, language: str) -> Pcm:
            return Pcm(text.encode(), 22050)

        fb = Feedback(speech(play, speak, {"voice": 5}), first_s=lambda: 10, interval_s=lambda: 10, cooldown_s=lambda: 0)
        begin = time.monotonic()
        await fb.say("the reply", "en", kind=OutputKind.REPLY)
        return started[0] - begin

    assert asyncio.run(scenario()) < 0.5


class TextChannel:
    """A text channel of the test: it carries replies and notices, with no gap of its own."""

    id = "text"
    default_gap_s = 0.0

    def __init__(self, fail: bool = False) -> None:
        self.posted: list[tuple[str, float]] = []
        self.fail = fail

    def accepts(self, output: Output) -> bool:
        return output.kind in (OutputKind.REPLY, OutputKind.NOTICE)

    async def prepare(self, output: Output) -> Delivery:
        async def post() -> None:
            if self.fail:
                raise RuntimeError("the channel is gone")
            self.posted.append((output.text, time.monotonic()))
        return post


def test_each_channel_has_its_own_gap_and_its_own_kinds() -> None:
    async def scenario() -> tuple[list[str], list[str], float, float]:
        spoken: list[tuple[str, float]] = []

        async def play(pcm: Pcm) -> None:
            spoken.append((pcm.data.decode(), time.monotonic()))
            await asyncio.sleep(0.05)

        async def speak(text: str, language: str) -> Pcm:
            return Pcm(text.encode(), 22050)

        outputs = speech(play, speak, {"voice": 0.3})
        text = TextChannel()
        outputs.add(text)
        fb = Feedback(outputs, first_s=lambda: 10, interval_s=lambda: 10, cooldown_s=lambda: 0)
        await fb.say("The agent is busy.")                              # a message: voice only
        await fb.say("first reply", kind=OutputKind.REPLY)
        await fb.say("a result", kind=OutputKind.NOTICE)
        voice_gap = spoken[2][1] - spoken[1][1]
        text_gap = text.posted[1][1] - text.posted[0][1]
        return [s for s, _ in spoken], [s for s, _ in text.posted], voice_gap, text_gap

    spoken, posted, voice_gap, text_gap = asyncio.run(scenario())
    assert spoken == ["The agent is busy.", "first reply", "a result"]
    assert posted == ["first reply", "a result"]
    assert voice_gap >= 0.3 and text_gap >= 0.3         # each send waits for each channel that accepts it


def test_a_failed_channel_does_not_stop_the_others() -> None:
    async def scenario() -> list[str]:
        spoken: list[str] = []

        async def play(pcm: Pcm) -> None:
            spoken.append(pcm.data.decode())

        async def speak(text: str, language: str) -> Pcm:
            return Pcm(text.encode(), 22050)

        outputs = speech(play, speak)
        outputs.add(TextChannel(fail=True))
        await Feedback(outputs, first_s=lambda: 10, interval_s=lambda: 10, cooldown_s=lambda: 0).say("a reply", kind=OutputKind.REPLY)
        return spoken

    assert asyncio.run(scenario()) == ["a reply"]


def test_two_channels_with_one_id_are_refused() -> None:
    outputs = Outputs(lambda channel, default: default)
    outputs.add(TextChannel())
    with pytest.raises(ValueError):
        outputs.add(TextChannel())


def test_text_is_spoken_sentence_by_sentence_and_the_next_is_made_while_one_plays() -> None:
    async def scenario() -> list[tuple[str, str]]:
        events: list[tuple[str, str]] = []

        async def play(pcm: Pcm) -> None:
            events.append(("play", pcm.data.decode()))
            await asyncio.sleep(0.05)
            events.append(("played", pcm.data.decode()))

        async def speak(text: str, language: str) -> Pcm:
            events.append(("make", text))
            await asyncio.sleep(0.01)
            return Pcm(text.encode(), 22050)

        fb = Feedback(speech(play, speak), first_s=lambda: 10, interval_s=lambda: 10, cooldown_s=lambda: 0)
        await fb.say("One. Two. Three.", "en")
        return events

    events = asyncio.run(scenario())
    assert events[0] == ("make", "One.")
    assert events.index(("play", "One.")) < events.index(("make", "Three."))      # the playback starts before the end
    assert events.index(("make", "Three.")) < events.index(("played", "One."))    # made while One plays
    assert [e for e in events if e[0] == "play"] == [("play", "One."), ("play", "Two."), ("play", "Three.")]


def test_playback_starts_after_the_prebuffer_and_plays_one_stream() -> None:
    """Each sentence gives one part of 0.4 s; PREBUFFER is 1 s."""
    async def scenario(text: str) -> list[str]:
        events: list[str] = []

        async def play(parts: AsyncIterator[Pcm]) -> None:
            events.append("open")
            async for pcm in parts:
                events.append(f"play {pcm.data[:1].decode()}")
                await asyncio.sleep(0.02)
            events.append("close")

        async def parts(sentence: str, language: str) -> AsyncIterator[Speech]:
            await asyncio.sleep(0.005)
            events.append(f"make {sentence[0]}")
            yield Speech(pcm=Pcm(sentence[0].encode() * int(0.4 * 22050 * 2), 22050))

        outputs = Outputs(lambda channel, default: default)
        outputs.add(SpeechChannel(play, parts, 1.0))
        await outputs.send(Output(OutputKind.REPLY, text, "en"))
        return events

    long = asyncio.run(scenario("A. B. C. D. E."))
    assert long[:4] == ["make A", "make B", "make C", "open"]          # 1.2 s made before the start
    assert long.count("open") == 1 and [e for e in long if e.startswith("play")] == [
        "play A", "play B", "play C", "play D", "play E"]
    assert long.index("make E") < long.index("close")
    short = asyncio.run(scenario("A. B."))                              # 0.8 s: the start when all parts are made
    assert short == ["make A", "make B", "open", "play A", "play B", "close"]


def test_the_utterance_gets_the_mean_speech_probability_of_its_speech_frames() -> None:
    scores = iter([0.6, 1.0] * 20)
    seg = Segmenter(lambda frame: frame[0] == 1, silence_timeout_ms=1500, post_speech_ms=150, min_utterance_ms=500,
                    max_utterance_ms=90000, score=lambda: next(scores))
    utterance, _ = feed(seg, [SPEECH] * 40 + [SILENCE] * 100)
    assert utterance is not None
    assert abs(utterance.speech_score - 0.8) < 1e-9                  # only the speech frames count
