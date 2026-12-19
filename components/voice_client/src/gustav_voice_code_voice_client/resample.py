"""The conversion of the audio of one output to the one sample rate of a front end.

The parts of an output come with the rate of their voice. A front end plays them with one rate.
Only this module and the module of the engines load the audio libraries.
"""
from __future__ import annotations

import numpy as np
import soxr

from gustav_voice_code_voice_client.pcm import Pcm


class OutputResampler:
    """Convert a stream of mono PCM parts to mono 16-bit PCM with the rate ``rate``. Keep one for each output.

    The resampler keeps its state between the parts: the parts join without a click or a gap.
    A part with another sample rate starts a new resampler, after the rest of the one before.
    """

    def __init__(self, rate: int) -> None:
        self._target = rate
        self._rate = 0
        self._stream: soxr.ResampleStream | None = None

    def feed(self, pcm: Pcm) -> bytes:
        out = b""
        if pcm.rate != self._rate:
            out = self.flush()
            self._rate = pcm.rate
            self._stream = soxr.ResampleStream(pcm.rate, self._target, 1, dtype="float32") \
                if pcm.rate != self._target else None
        data = np.frombuffer(pcm.data[: len(pcm.data) - len(pcm.data) % 2], dtype=np.int16).astype(np.float32) / 32768.0
        if self._stream is not None:
            data = self._stream.resample_chunk(data)
        return out + _pcm16(data)

    def flush(self) -> bytes:
        """The rest of the resampler. Call it at the end of the output."""
        stream, self._stream = self._stream, None
        self._rate = 0
        return _pcm16(stream.resample_chunk(np.zeros(0, dtype=np.float32), last=True)) if stream is not None else b""


def _pcm16(samples: np.ndarray) -> bytes:
    return bytes(np.clip(samples * 32767.0, -32768, 32767).astype(np.int16).tobytes())


__all__ = ["OutputResampler"]
