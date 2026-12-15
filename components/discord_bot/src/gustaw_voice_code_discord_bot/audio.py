"""The audio formats of Discord.

Discord gives and takes 48 kHz stereo 16-bit PCM. voice_client takes 16 kHz mono and gives mono
PCM with its sample rate.
"""
from __future__ import annotations

import numpy as np
import soxr

from gustaw_voice_code_voice_client.pcm import MODEL_RATE, Pcm
from gustaw_voice_code_voice_client.resample import OutputResampler

DISCORD_RATE = 48000
FRAME_BYTES_20MS = DISCORD_RATE // 50 * 2 * 2


class Downmixer:
    """Convert a stream of 48 kHz stereo chunks to 16 kHz mono. Keep one for each speaker."""

    def __init__(self) -> None:
        self._stream = soxr.ResampleStream(DISCORD_RATE, MODEL_RATE, 1, dtype="int16")

    def feed(self, pcm: bytes) -> bytes:
        samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % 4], dtype=np.int16)
        if samples.size == 0:
            return b""
        stereo = samples.reshape(-1, 2).astype(np.int32)
        mono = ((stereo[:, 0] + stereo[:, 1]) // 2).astype(np.int16)
        return bytes(self._stream.resample_chunk(mono).tobytes())

    def flush(self) -> bytes:
        return bytes(self._stream.resample_chunk(np.zeros(0, dtype=np.int16), last=True).tobytes())


class Upmixer:
    """Convert a stream of mono PCM parts to 48 kHz stereo 16-bit PCM. Keep one for each output."""

    def __init__(self) -> None:
        self._resampler = OutputResampler(rate=DISCORD_RATE)

    def feed(self, pcm: Pcm) -> bytes:
        return _stereo(self._resampler.feed(pcm))

    def flush(self) -> bytes:
        """The rest of the resampler. Call it at the end of the output."""
        return _stereo(self._resampler.flush())


def _stereo(mono: bytes) -> bytes:
    return bytes(np.repeat(np.frombuffer(mono, dtype=np.int16), 2).tobytes())
