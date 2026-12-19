"""The model engines: speech and voice activity detection.

Each engine is behind a small interface. All models load at start and stay in
memory. The libraries are imported only here.
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:   # the libraries load when an engine loads
    import onnxruntime as ort
    from piper import PiperVoice

from gustav_voice_code_voice_client import logs

from . import sounds
from .multilingual import Span, WordfreqFrequency
from .pcm import Pcm, from_float
from .speech import Engines, Part, VoiceSynthesizer, sentence_parts

feedback_log = logs.get("feedback")
segmenter_log = logs.get("segmenter")

VAD_RATE = 16000
VAD_FRAME = 512          # samples: 32 ms at 16 kHz
VAD_CONTEXT = 64         # samples of the frame before, that Silero needs


_PHONEME_END = ".,;:!?¡¿…"


class PiperVoices:
    """Piper voices, all in memory. Each sentence language has one voice for each part language.

    Each voice uses ``threads`` threads of onnxruntime (SPEECH_THREADS; 0: the default of onnxruntime).
    The threads do not spin while they wait. ``noise_w`` is SPEECH_NOISE_W for each voice; None: the value
    of the voice.
    """

    def __init__(self, threads: int = 0, noise_w: float | None = None) -> None:
        self._voices: dict[str, PiperVoice] = {}                 # by voice name
        self._roles: dict[str, dict[str, str]] = {}              # sentence language -> part language -> name
        self._lock = threading.Lock()
        self._threads = threads
        self._noise_w = noise_w

    def load(self, models: Mapping[str, Path], roles: Mapping[str, Mapping[str, str]]) -> None:
        import json

        import onnxruntime
        from piper import PiperVoice
        from piper.config import PiperConfig
        from piper.phonemize_espeak import ESPEAK_DATA_DIR

        for name, path in models.items():
            options = onnxruntime.SessionOptions()
            if self._threads:
                options.intra_op_num_threads = self._threads
                options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            config = PiperConfig.from_dict(json.loads(Path(f"{path}.json").read_text(encoding="utf-8")))
            session = onnxruntime.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
            self._voices[name] = PiperVoice(config=config, session=session, espeak_data_dir=Path(ESPEAK_DATA_DIR))
            feedback_log.info("Voice loaded: %s (%s threads)", path.name, self._threads or "default")
        self._roles = {sentence: dict(parts) for sentence, parts in roles.items()}
        for sentence, parts in self._roles.items():
            feedback_log.info("Voices of %s sentences: %s", sentence,
                              ", ".join(f"{part} {name}" for part, name in parts.items()))

    def languages(self) -> set[str]:
        return set(self._roles)

    def part_languages(self, language: str) -> set[str]:
        return set(self._roles[language])

    def _voice(self, language: str, part: str) -> PiperVoice:
        """The voice that a sentence of ``language`` has for the part language; else its own voice."""
        roles = self._roles[language]
        return self._voices[roles.get(part, roles[language])]

    def speak(self, text: str, language: str) -> Pcm:
        """Return mono PCM at the rate of the voice for the text (one sentence)."""
        with self._lock:
            samples, rate = self._synthesize(text, self._voice(language, language))
        return from_float(samples, rate)

    def speak_phonemes(self, spans: Sequence[Span], language: str) -> Pcm:
        with self._lock:
            samples, rate = self._synthesize(self._phoneme_text(spans, language), self._voice(language, language))
        return from_float(samples, rate)

    def speak_span(self, span: Span, language: str) -> Pcm:
        with self._lock:
            rate = int(self._voice(language, language).config.sample_rate)
            samples, span_rate = self._synthesize(span.text.strip(), self._voice(language, span.language))
        return from_float(_trim(_resample(samples, span_rate, rate), rate), rate)

    def _synthesize(self, text: str, voice: PiperVoice) -> tuple[np.ndarray, int]:
        """Float samples and the rate. Call it with the lock."""
        from piper.config import SynthesisConfig

        chunks = list(voice.synthesize(text, syn_config=SynthesisConfig(noise_w_scale=self._noise_w)))
        rate = int(voice.config.sample_rate)
        if not chunks:
            return np.zeros(0, dtype=np.float32), rate
        return np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32), rate

    def _phoneme_text(self, spans: Sequence[Span], language: str) -> str:
        """The sentence for the voice of ``language``: each span of another language as raw phonemes.

        The voice that the sentence language has for the span language makes the phonemes with its espeak
        rules. It makes no sound. Piper reads ``[[ phonemes ]]`` in a text as phonemes.
        """
        text = ""
        for span in spans:
            if span.language == language or span.language not in self._roles[language]:
                text += span.text
                continue
            voice = self._voice(language, span.language)
            phonemes = "".join("".join(sentence) for sentence in voice.phonemize(span.text))
            phonemes = phonemes.strip().strip(_PHONEME_END).strip()
            text += f"[[ {phonemes} ]]" if phonemes else span.text
        return text


SPLIT_SILENCE_LEVEL = 0.01    # samples below this level at the ends of a span are silence
SPLIT_PAD_S = 0.04            # silence kept at each end of a span


def _trim(samples: np.ndarray, rate: int) -> np.ndarray:
    """Cut the silence at the ends of a span to SPLIT_PAD_S, so that the spans join without long pauses."""
    loud = np.flatnonzero(np.abs(samples) >= SPLIT_SILENCE_LEVEL)
    if not len(loud):
        return samples
    pad = int(SPLIT_PAD_S * rate)
    return samples[max(0, int(loud[0]) - pad):min(len(samples), int(loud[-1]) + 1 + pad)]


def _resample(samples: np.ndarray, rate: int, target: int) -> np.ndarray:
    """Linear resampling of mono float samples. The voices of one system usually have one rate."""
    if rate == target or not len(samples):
        return samples
    count = max(1, round(len(samples) * target / rate))
    positions = np.linspace(0, len(samples) - 1, count)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


class SileroVad:
    """Silero VAD (ONNX) on the CPU. One model; ``stream()`` gives one state for each speaker."""

    def __init__(self, model_path: Path, threshold: float):
        self.model_path = Path(model_path)
        self.threshold = threshold
        self._session: ort.InferenceSession | None = None
        self._lock = threading.Lock()

    def load(self) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(str(self.model_path), options, providers=["CPUExecutionProvider"])
        segmenter_log.info("Voice activity detection loaded: %s", self.model_path.name)

    def stream(self) -> "VadStream":
        return VadStream(self)

    def run(self, frame: np.ndarray, state: np.ndarray) -> tuple[float, np.ndarray]:
        session = self._session
        if session is None:
            raise RuntimeError("the voice activity model is not loaded")
        with self._lock:
            out, state = session.run(None, {"input": frame, "state": state,
                                                   "sr": np.array(VAD_RATE, np.int64)})
        return float(out[0][0]), state


class VadStream:
    """The state of the voice activity detection for one speaker."""

    def __init__(self, vad: SileroVad):
        self.vad = vad
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), np.float32)
        self._context = np.zeros((1, VAD_CONTEXT), np.float32)
        self._last = 0.0

    @property
    def last_probability(self) -> float:
        return self._last

    def probability(self, frame_pcm16: bytes) -> float:
        samples = np.frombuffer(frame_pcm16, dtype=np.int16).astype(np.float32)[None, :] / 32768.0
        x = np.concatenate([self._context, samples], axis=1)
        prob, self._state = self.vad.run(x, self._state)
        self._context = x[:, -VAD_CONTEXT:]
        self._last = prob
        return prob

    def is_speech(self, frame_pcm16: bytes) -> bool:
        return self.probability(frame_pcm16) >= self.vad.threshold


def default_engines(threads: int, noise_w: float, languages: Sequence[str], vad_model: Path,
                    vad_threshold: float) -> Engines:
    """The engines of the service: Piper, the word frequencies of wordfreq, Silero and the sounds."""
    return Engines(voices=PiperVoices(threads=threads, noise_w=noise_w), words=WordfreqFrequency(languages),
                   vad=SileroVad(vad_model, vad_threshold),
                   sounds={1: sounds.listen_sound(), 2: sounds.work_sound()})


__all__ = ["Engines", "Part", "PiperVoices", "SileroVad", "VadStream", "VoiceSynthesizer", "default_engines",
           "sentence_parts"]
