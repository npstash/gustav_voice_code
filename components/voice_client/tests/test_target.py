"""Tests with the real models and the real audio service.

Run them in the container of the voice client: run.sh qas. They need the model files
(the first start of the bot downloads them). The time tests also need the target machine. The test
of the time from speech to command also needs the audio service at AUDIO_SERVICE_URL. They use no Discord
and no Agent Broker.
Each test writes its measured values to qas/report.json in the state folder. A time test repeats
the measure and compares the median with the limit; the report also gives the maximum.
"""
from __future__ import annotations

import asyncio
import json
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = [pytest.mark.target, pytest.mark.target_models]
pytest.importorskip("numpy")           # CI has no audio libraries

import numpy as np  # noqa: E402
from gustav_voice_code_voice_client.config import ConfigFile  # noqa: E402
from gustav_voice_code_voice_client.jsontypes import JsonValue  # noqa: E402

from gustav_voice_code_voice_client import settings  # noqa: E402
from gustav_voice_code_voice_client.engines import PiperVoices, SileroVad, sentence_parts  # noqa: E402
from gustav_voice_code_voice_client.feedback import PREBUFFER_S, duration_s, sentences  # noqa: E402
from gustav_voice_code_voice_client.multilingual import WordfreqFrequency, spans  # noqa: E402
from gustav_voice_code_voice_client.plan import ModelPlan  # noqa: E402

LANGUAGE_SETTINGS = settings.load_languages()
LANGUAGES = LANGUAGE_SETTINGS.languages
from gustav_voice_code_voice_client.segmenter import FRAME_BYTES, Segmenter, Utterance  # noqa: E402
from gustav_voice_code_voice_client.transcriber import AudioServiceTranscriber, Transcript  # noqa: E402

AUDIO = Path(__file__).parent / "fixtures" / "audio"
REPORT = settings.STATE_DIR / "qas" / "report.json"
RATE = 16000

# The default values of the limits
SPEECH_TO_COMMAND_MAX = 1.0
SPEECH_TO_COMMAND_LONG_MAX = 2.0
SAMPLE_SPEECH_SHORT = 10.0
SAMPLE_SPEECH_LENGTH = 30.0
REPLY_TO_SPEECH_MAX = 0.25
NOISE_SPEECH_MAX = 0.01
SAMPLE_PAUSE = 1.0
END_TOLERANCE = 0.5

REPLY = {
    "en": ("I changed the configuration loader so that it keeps the comments of the file when a menu writes a value. "
           "The tests pass, and I added two new tests for the comment handling. There is one open point. "
           "The validator of the server port accepts the value zero, which the operating system treats as any free port. "
           "I think that we should refuse it, because the voice client needs a fixed port to connect. "
           "I did not change it yet, because it changes the behaviour for existing configuration files. "
           "Next, I looked at the reconnect logic of the event stream. When the server restarts, the client now waits "
           "five seconds and then connects again. It speaks the message about the unreachable server only one time. "
           "I also found a small problem in the log channel. Similar lines were merged only when the numbers were at "
           "the end of the line. Now the comparison ignores all numbers, so the merge works for lines like the health "
           "line. Do you want me to commit these changes and open a pull request, or do you want to review the port "
           "validator first?"),
    "pl": ("Zmieniłem moduł konfiguracji tak, aby zachowywał komentarze w pliku, kiedy menu zapisuje nową wartość. "
           "Testy przechodzą, a do tego dodałem dwa nowe testy obsługi komentarzy. Jest jedna otwarta kwestia. "
           "Walidator portu serwera przyjmuje wartość zero, którą system operacyjny traktuje jako dowolny wolny port. "
           "Uważam, że powinniśmy ją odrzucać, ponieważ klient głosowy potrzebuje stałego portu do połączenia. "
           "Jeszcze tego nie zmieniłem, bo to zmienia zachowanie dla istniejących plików konfiguracji. "
           "Następnie przejrzałem logikę ponownego łączenia ze strumieniem zdarzeń. Kiedy serwer się restartuje, "
           "klient czeka teraz pięć sekund i łączy się ponownie. Komunikat o niedostępnym serwerze wypowiada tylko "
           "jeden raz. Znalazłem też drobny problem w kanale logów. Podobne linie były łączone tylko wtedy, gdy liczby "
           "były na końcu linii. Teraz porównanie pomija wszystkie liczby, więc łączenie działa także dla linii "
           "stanu zdrowia. Sprawdziłem też, czy pobieranie modeli wznawia przerwany plik, i to działa poprawnie. "
           "Czy mam zatwierdzić te zmiany i otworzyć pull request, czy wolisz najpierw przejrzeć walidator portu?"),
}


def read(name: str) -> np.ndarray:
    with wave.open(str(AUDIO / name)) as handle:
        assert handle.getframerate() == RATE and handle.getnchannels() == 1
        return np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def clips(language: str) -> list[tuple[np.ndarray, str]]:
    index = json.loads((AUDIO / "fleurs.json").read_text(encoding="utf-8"))
    return [(read(c["file"]), c["text"]) for c in index if c["language"] == language]


def joined(language: str, seconds: float) -> np.ndarray:
    """Speech samples of the language, joined with 0.4 s pauses: as close to the length as they fit."""
    parts, total = [], 0.0
    for audio, _ in sorted(clips(language) * 3, key=lambda c: -len(c[0])):
        if total + len(audio) / RATE + 0.4 <= seconds:
            parts += [audio, np.zeros(int(0.4 * RATE), np.float32)]
            total += len(audio) / RATE + 0.4
    assert total >= 0.6 * seconds, f"the samples give only {total:.1f} s"
    return np.concatenate(parts)


def pcm(audio: np.ndarray) -> bytes:
    return bytes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


def record(key: str, value: JsonValue) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.is_file() else {}
    data[key] = value
    REPORT.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    print(key, value)


@dataclass
class Engines:
    conf: ConfigFile
    transcriber: AudioServiceTranscriber
    voices: PiperVoices
    vad: SileroVad


@pytest.fixture(scope="module")
def engines() -> Engines:
    """Load all models as the bot does."""
    conf = settings.load()
    plan = ModelPlan(conf_get=conf.get, models_dir=settings.MODELS_DIR, languages=LANGUAGE_SETTINGS)
    missing = [name for name in plan.names() if not plan.folder(name).is_dir()]
    if missing:
        pytest.skip(f"the model files are not downloaded: {', '.join(missing)}; start the bot one time")
    transcriber = AudioServiceTranscriber(conf.get_str("transcription.service_url"),
                                          conf.get_str("transcription.model"))
    voices = PiperVoices(threads=conf.get_int("feedback.speech_threads"),
                         noise_w=conf.get_float("feedback.speech_noise_w"))
    vad = SileroVad(plan.file(plan.vad_name(), ".onnx"), conf.get_float("segmenter.vad_threshold"))
    transcriber.load()
    voices.load({name: plan.file(name, ".onnx") for name in plan.used_voices()})
    vad.load()
    return Engines(conf, transcriber, voices, vad)


@pytest.mark.target_machine
@pytest.mark.target_audio
@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("seconds", [SAMPLE_SPEECH_SHORT, SAMPLE_SPEECH_LENGTH])
def test_speech_to_command_time(engines: Engines, language: str, seconds: float) -> None:
    """The call to the audio service with TRANSCRIPTION_MODEL: the main part of the time from speech to command."""
    transcriber = engines.transcriber
    audio = pcm(joined(language, seconds))

    async def measure() -> tuple[list[float], Transcript]:
        await transcriber.transcribe(pcm16k=audio, prompt=LANGUAGE_SETTINGS.prompt())   # warm-up
        times: list[float] = []
        result = Transcript("", None)
        for _ in range(3):
            started = time.monotonic()
            result = await transcriber.transcribe(pcm16k=audio, prompt=LANGUAGE_SETTINGS.prompt())
            times.append(time.monotonic() - started)
        await transcriber.close()
        return times, result

    times, result = asyncio.run(measure())
    median = sorted(times)[1]
    limit = SPEECH_TO_COMMAND_MAX if seconds <= SAMPLE_SPEECH_SHORT else SPEECH_TO_COMMAND_LONG_MAX
    record(f"speech to command {language} {seconds:.0f}s", {"audio_s": round(len(audio) / 2 / RATE, 1),
                                                            "max_s": round(max(times), 3), "median_s": round(median, 3),
                                                            "detected": result.language, "model": transcriber.model})
    assert result.text.strip()
    assert median <= limit


@pytest.mark.target_machine
@pytest.mark.parametrize("language", LANGUAGES)
def test_reply_to_speech_time(engines: Engines, language: str) -> None:
    voices = engines.voices
    first = sentences(REPLY[language])[0]
    assert len(first.split()) <= 30 and len(REPLY[language].split()) >= 150
    pair = LANGUAGE_SETTINGS.voice_pairs[language].pair(name=None)
    voices.speak("Start.", pair)                          # warm-up
    times: list[float] = []
    for _ in range(5):
        started = time.monotonic()
        voices.speak(sentences(REPLY[language])[0], pair)
        times.append(time.monotonic() - started)
    median = sorted(times)[2]
    record(f"reply to speech {language}", {"first_sentence_words": len(first.split()), "median_s": round(median, 3),
                                           "max_s": round(max(times), 3)})
    assert median <= REPLY_TO_SPEECH_MAX


# A first sentence with parts in the other language.
MIXED = {
    "en": "I sent the summary to Paweł Wiśniewski, and the meeting is at Plac Grzybowski in Łódź on Monday.",
    "pl": ("Testy w GitHub Actions przeszły, a pull request jest zmergowany do main, "
           "więc plik README i konfiguracja Docker Compose są gotowe."),
}


@pytest.mark.target_machine
@pytest.mark.parametrize("language", LANGUAGES)
def test_mixed_reply_to_speech_time(engines: Engines, language: str) -> None:
    """The time to the start of the stream: the parts of the sentence are made one by one until PREBUFFER."""
    voices = engines.voices
    words = WordfreqFrequency(LANGUAGES)
    words.load()
    pair = LANGUAGE_SETTINGS.voice_pairs[language].pair(name=None)
    assert any(part.language != language
               for part in spans(text=MIXED[language], language=language, languages=set(pair.voices),
                                 words=words, rules=LANGUAGE_SETTINGS.split))

    def start_s() -> tuple[float, int]:
        started = time.monotonic()
        parts = sentence_parts(voices, words, MIXED[language], pair, LANGUAGE_SETTINGS.split)
        buffered = 0.0
        for make in parts:
            buffered += duration_s(make().pcm)
            if buffered >= PREBUFFER_S:
                break
        return time.monotonic() - started, len(parts)

    start_s()                                                           # warm-up
    times = [start_s()[0] for _ in range(5)]
    median = sorted(times)[2]
    record(f"mixed reply to speech {language}", {"pair": pair.name, "method": pair.method, "parts": start_s()[1], "median_s": round(median, 3),
                                                 "max_s": round(max(times), 3)})
    assert median <= REPLY_TO_SPEECH_MAX


def run_segmenter(vad: SileroVad, audio: np.ndarray, conf: ConfigFile) -> list[tuple[Utterance, float]]:
    """Feed 20 ms packets in real time steps; return the utterances and the end times."""
    stream = vad.stream()
    seg = Segmenter(stream.is_speech, silence_timeout_ms=conf.get_int("segmenter.silence_timeout_ms"),
                    post_speech_ms=conf.get_int("segmenter.post_speech_ms"),
                    min_utterance_ms=conf.get_int("segmenter.min_utterance_ms"),
                    max_utterance_ms=conf.get_int("segmenter.max_utterance_ms"), reset_vad=stream.reset)
    data = pcm(audio)
    out: list[tuple[Utterance, float]] = []
    t = 0.0
    for i in range(0, len(data), 640):
        utterance = seg.feed(data[i:i + 640], t) or seg.check(t)
        if utterance is not None:
            out.append((utterance, t))
        t += 0.02
    return out


def test_silence_detection_in_noise(engines: Engines) -> None:
    vad, conf = engines.vad, engines.conf
    noise = read("car_noise_prius.wav")
    # 1. Noise only: almost no speech frames and no utterance.
    long_noise = np.tile(noise, 4)
    stream = vad.stream()
    data = pcm(long_noise)
    frames = [stream.is_speech(data[i:i + FRAME_BYTES]) for i in range(0, len(data) - FRAME_BYTES + 1, FRAME_BYTES)]
    share = float(np.mean(frames))
    noise_utterances = run_segmenter(vad, long_noise, conf)
    # 2. Pauses up to SAMPLE_PAUSE inside one utterance, in car noise at 10 dB.
    speech = [a for a, _ in clips("en")[:2]]
    with_pause = np.concatenate([speech[0], np.zeros(int(SAMPLE_PAUSE * RATE), np.float32), speech[1],
                                 np.zeros(4 * RATE, np.float32)])
    noisy = with_pause + mix_noise(noise, with_pause, 10)
    pause_utterances = run_segmenter(vad, noisy, conf)
    # 3. The detected end of speech against the reference end, at 20, 10 and 5 dB.
    errors: dict[int, list[float | None]] = {}
    for snr in (20, 10, 5):
        for language in LANGUAGES:
            for audio, _ in clips(language)[:3]:
                lead, tail = np.zeros(RATE, np.float32), np.zeros(4 * RATE, np.float32)
                full = np.concatenate([lead, audio, tail])
                reference = speech_end(vad, full, conf)          # the end without noise
                detected = speech_end(vad, full + mix_noise(noise, full, snr), conf)
                errors.setdefault(snr, []).append(
                    None if reference is None or detected is None else round(detected - reference, 3))
    record("silence detection", {"noise_speech_share": round(share, 4), "noise_utterances": len(noise_utterances),
                                 "pause_utterances": len(pause_utterances), "end_error_s": {str(k): list(v) for k, v in errors.items()}})
    assert share <= NOISE_SPEECH_MAX and not noise_utterances
    assert len(pause_utterances) == 1
    for snr, values in errors.items():
        assert all(e is not None and abs(e) <= END_TOLERANCE for e in values), f"{snr} dB: {values}"


def mix_noise(noise: np.ndarray, speech: np.ndarray, snr_db: float) -> np.ndarray:
    level = np.sqrt(np.mean(speech[np.abs(speech) > 0.1 * np.abs(speech).max()] ** 2))
    tiled = np.tile(noise, int(np.ceil(len(speech) / len(noise))))[: len(speech)]
    return (tiled / np.sqrt(np.mean(tiled ** 2)) * level / 10 ** (snr_db / 20)).astype(np.float32)


def speech_end(vad: SileroVad, signal: np.ndarray, conf: ConfigFile) -> float | None:
    """The end of the last speech of the first utterance, in seconds of the signal, or None."""
    found = run_segmenter(vad, signal, conf)
    if not found:
        return None
    utterance, _ = found[0]
    post = conf.get_int("segmenter.post_speech_ms") / 1000
    start = pcm(signal).find(utterance.audio[:FRAME_BYTES]) / 2 / RATE   # the audio is a slice of the input
    return start + len(utterance.audio) / 2 / RATE - post
