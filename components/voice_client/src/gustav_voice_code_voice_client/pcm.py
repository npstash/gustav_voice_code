"""The audio of the API of voice_client: mono 16-bit PCM with its sample rate.

An utterance comes in at MODEL_RATE (16 kHz). The speech and the sounds go out at the rate of
their source. The front end converts its own formats.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:   # numpy loads only with the audio code: the type Pcm needs no audio library
    import numpy as np

MODEL_RATE = 16000       # the rate of an utterance, of the segmenter and of the transcriber
SOUND_RATE = 48000       # the rate of the sounds


class Pcm(NamedTuple):
    """Mono 16-bit little-endian PCM and its sample rate."""
    data: bytes
    rate: int


def from_float(samples: np.ndarray, rate: int) -> Pcm:
    """Mono float samples (-1 to 1) as 16-bit PCM."""
    import numpy as np

    data = np.clip(np.asarray(samples, dtype=np.float32) * 32767.0, -32768, 32767).astype(np.int16)
    return Pcm(bytes(data.tobytes()), rate)


def to_float(pcm16: bytes) -> np.ndarray:
    import numpy as np

    return np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
