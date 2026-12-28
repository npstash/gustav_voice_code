"""The transcriber: the speech to text of each utterance by the audio service, over HTTP.

The request is POST /v1/audio/transcriptions with a multipart form: the utterance as WAV, 16 kHz
mono, the model TRANSCRIPTION_MODEL, the prompt, priority and audio preprocessing.
This module loads no audio library and no model.
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import time
import wave
from dataclasses import dataclass
from typing import Protocol

import aiohttp

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.pcm import MODEL_RATE

log = logs.get("transcription")

PATH = "/v1/audio/transcriptions"
TIMEOUT_S = 30.0           # DELIVERY_TIMEOUT: the longest time of one transcription, with the tries after 429
RETRY_AFTER_S = 1.0        # the wait after 429 without the header Retry-After


@dataclass(frozen=True)
class ModelText:
    """The text of one model of the audio service for an utterance."""

    model: str
    text: str


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None       # the detected language (ISO 639-1), or None
    models: tuple[ModelText, ...] = ()      # the text of each model, if the audio service gives them

    def models_agree(self) -> bool:
        """True if each model gave the same words. Letter case and punctuation do not count."""
        return len({tuple(_WORD.findall(item.text.lower())) for item in self.models}) <= 1


_WORD = re.compile(r"\w+")


class TranscriptionError(RuntimeError):
    """The audio service is not reachable or answered with an error."""


class Transcriber(Protocol):
    """Speech to text. AudioServiceTranscriber implements it; tests give a fake."""

    def load(self) -> None: ...

    async def transcribe(self, pcm16k: bytes, prompt: str) -> Transcript: ...

    async def close(self) -> None: ...


def wav(pcm16k: bytes) -> bytes:
    """16 kHz mono 16-bit PCM as a WAV file. The audio service reads it with no decode."""
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(MODEL_RATE)
        handle.writeframes(pcm16k)
    return out.getvalue()


def _error_text(status: int, body: str) -> str:
    """The message of an error answer in the OpenAI error form, or the status."""
    try:
        answer: JsonValue = json.loads(body)
    except json.JSONDecodeError:
        return f"the audio service answered {status}"
    if isinstance(answer, dict):
        error = answer.get("error")
        if isinstance(error, dict):
            return f"{status} {error.get('code') or error.get('type') or ''}: {error.get('message', '')}".strip()
    return f"the audio service answered {status}"


def _retry_after(value: str | None) -> float:
    try:
        return max(0.0, float(value)) if value else RETRY_AFTER_S
    except ValueError:
        return RETRY_AFTER_S


class AudioServiceTranscriber:
    """The transcriber of the audio service at ``url``, e.g. AUDIO_SERVICE_URL (``http://gustav_audio_service:38445``)."""

    def __init__(self, url: str, model: str, *, timeout_s: float = TIMEOUT_S):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self._http: aiohttp.ClientSession | None = None

    def load(self) -> None:
        """The transcriber loads no model."""

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
            self._http = None

    def _form(self, pcm16k: bytes, prompt: str) -> aiohttp.FormData:
        form = aiohttp.FormData()
        form.add_field("file", wav(pcm16k), filename="utterance.wav", content_type="audio/wav")
        form.add_field("model", self.model)
        if prompt:
            form.add_field("prompt", prompt)
        form.add_field("priority", "true")
        form.add_field("audio_preprocessing", "true")
        form.add_field("response_format", "verbose_json")
        return form

    async def transcribe(self, pcm16k: bytes, prompt: str) -> Transcript:
        """Give the text of the utterance. The audio service gets ``prompt``, if it is not empty. After 429, try
        again until the timeout ends.

        Raise TranscriptionError when the audio service is not reachable, answers with an
        error, or still answers 429 at the end of the timeout.
        """
        if self._http is None:
            self._http = aiohttp.ClientSession()
        deadline = time.monotonic() + self.timeout_s
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TranscriptionError("the audio service is busy: 429 until the timeout")
            try:
                async with self._http.post(self.url + PATH, data=self._form(pcm16k=pcm16k, prompt=prompt),
                                           timeout=aiohttp.ClientTimeout(total=left)) as response:
                    body = await response.text()
                    if response.status == 429:
                        wait = _retry_after(response.headers.get("Retry-After"))
                        log.info("The audio service is busy; try again in %.1f s", wait)
                        await asyncio.sleep(min(wait, max(0.0, deadline - time.monotonic())))
                        continue
                    if response.status != 200:
                        raise TranscriptionError(_error_text(response.status, body))
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise TranscriptionError(f"the audio service is not reachable: {exc or type(exc).__name__}") from None
            return self._result(body)

    @staticmethod
    def _result(body: str) -> Transcript:
        try:
            answer: JsonValue = json.loads(body)
        except json.JSONDecodeError:
            raise TranscriptionError("the answer of the audio service is not JSON") from None
        if not isinstance(answer, dict) or not isinstance(answer.get("text"), str):
            raise TranscriptionError("the answer of the audio service has no text")
        language = answer.get("language")
        warnings = answer.get("warnings")
        if isinstance(warnings, list) and warnings:
            log.debug("Warnings of the audio service: %s", json.dumps(warnings, ensure_ascii=False))
        models = tuple(
            ModelText(model=str(item["model"]), text=str(item["text"]))
            for item in _items(answer.get("transcriptions"))
            if isinstance(item.get("model"), str) and isinstance(item.get("text"), str))
        return Transcript(str(answer["text"]), language if isinstance(language, str) and language else None, models)


def _items(value: JsonValue) -> list[JsonObject]:
    """The objects of a list of the answer; an answer of an older audio service has no such list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
