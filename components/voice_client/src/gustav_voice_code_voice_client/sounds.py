"""The three sounds of the voice client, made in code: mono PCM at SOUND_RATE.

Sound 1: the bot starts to listen. Two rising tones.
Sound 2: the bot ends the utterance and starts to work. One low falling tone.
Sound 3: the bot sent the spoken command to the server. Two short high tones at the same pitch.
"""
from __future__ import annotations

import numpy as np

from .pcm import SOUND_RATE, Pcm, from_float


def _tone(start_hz: float, end_hz: float, ms: int, volume: float = 0.25) -> np.ndarray:
    count = SOUND_RATE * ms // 1000
    freq = np.linspace(start_hz, end_hz, count)
    phase = 2 * np.pi * np.cumsum(freq) / SOUND_RATE
    fade = min(count // 2, SOUND_RATE * 8 // 1000)
    envelope = np.ones(count)
    envelope[:fade] = np.linspace(0, 1, fade)
    envelope[-fade:] = np.linspace(1, 0, fade)
    return (np.sin(phase) * envelope * volume).astype(np.float32)


def _silence(ms: int) -> np.ndarray:
    return np.zeros(SOUND_RATE * ms // 1000, dtype=np.float32)


def listen_sound() -> Pcm:
    samples = np.concatenate([_tone(660, 660, 90), _silence(40), _tone(990, 990, 120)])
    return from_float(samples, SOUND_RATE)


def work_sound() -> Pcm:
    samples = _tone(520, 330, 220)
    return from_float(samples, SOUND_RATE)


def sent_sound() -> Pcm:
    samples = np.concatenate([_tone(1175, 1175, 50), _silence(45), _tone(1175, 1175, 50)])
    return from_float(samples, SOUND_RATE)
