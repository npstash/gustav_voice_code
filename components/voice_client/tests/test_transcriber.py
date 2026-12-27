"""CI tests of the transcriber with a fake of the audio service (POST /v1/audio/transcriptions)."""
import asyncio
import io
import socket
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import pytest
from aiohttp import web

from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.transcriber import (PATH, AudioServiceTranscriber, ModelText, Transcript,
                                                        TranscriptionError,
                                                       wav)

PCM = b"\x01\x00" * 16000          # 1 s of 16 kHz mono audio

# One answer of the fake: (status, JSON body, headers).
type Answer = tuple[int, JsonValue, dict[str, str]]


@dataclass
class FakeAudioService:
    answers: list[Answer] = field(default_factory=list)
    forms: list[dict[str, str | bytes]] = field(default_factory=list)
    port: int = 0
    _runner: web.AppRunner | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def _transcriptions(self, request: web.Request) -> web.Response:
        form: dict[str, str | bytes] = {}
        for key, value in (await request.post()).items():
            form[key] = value.file.read() if isinstance(value, web.FileField) else str(value)
        self.forms.append(form)
        status, body, headers = self.answers.pop(0) if self.answers else (200, {"text": "ok"}, {})
        return web.json_response(body, status=status, headers=headers)

    async def start(self) -> None:
        app = web.Application()
        app.add_routes([web.post(PATH, self._transcriptions)])
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        self._runner = web.AppRunner(app, shutdown_timeout=0.5)
        await self._runner.setup()
        await web.SockSite(self._runner, sock).start()

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()


def run(scenario: Callable[[FakeAudioService], Awaitable[None]], *answers: Answer) -> FakeAudioService:
    service = FakeAudioService(list(answers))

    async def main() -> None:
        await service.start()
        try:
            await scenario(service)
        finally:
            await service.stop()

    asyncio.run(main())
    return service


def error(code: str, message: str) -> JsonValue:
    return {"error": {"message": message, "type": "invalid_request_error", "code": code, "param": None}}


def test_wav_is_16_khz_mono_16_bit() -> None:
    with wave.open(io.BytesIO(wav(PCM))) as handle:
        assert (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) == (16000, 1, 2)
        assert handle.readframes(handle.getnframes()) == PCM


def test_request_fields_and_result() -> None:
    async def scenario(service: FakeAudioService) -> None:
        transcriber = AudioServiceTranscriber(service.url, "whisper-turbo-parakeet-combo")
        try:
            result = await transcriber.transcribe(pcm16k=PCM, prompt="Claude, GitHub")
        finally:
            await transcriber.close()
        assert result == Transcript("git push the branch", "en", (ModelText("a", "git push the branch"),
                                                                 ModelText("b", "Git push, the branch.")))
        assert result.models_agree()                     # letter case and punctuation do not count
        assert not Transcript("Thanks, bye boy.", "en", (ModelText("a", "Thanks, bye boy."),
                                                         ModelText("b", "Tak, spróbuj."))).models_agree()
        assert Transcript("x", "en").models_agree()      # an older audio service: no text of each model

    service = run(scenario, (200, {"text": "git push the branch", "language": "en", "duration": 1.0,
                                   "segments": [], "warnings": [{"code": "prompt_ignored", "message": "x"}],
                                   "transcriptions": [{"model": "a", "text": "git push the branch", "language": "en"},
                                                      {"model": "b", "text": "Git push, the branch.",
                                                       "language": None}]}, {}))
    form = service.forms[0]
    assert form["file"] == wav(PCM)
    assert {k: v for k, v in form.items() if k != "file"} == {
        "model": "whisper-turbo-parakeet-combo", "prompt": "Claude, GitHub", "priority": "true",
        "audio_preprocessing": "true", "response_format": "verbose_json"}


def test_no_prompt_field_without_a_prompt_and_no_language() -> None:
    async def scenario(service: FakeAudioService) -> None:
        transcriber = AudioServiceTranscriber(service.url, "default")
        try:
            assert await transcriber.transcribe(pcm16k=PCM, prompt="") == Transcript("x", None)
        finally:
            await transcriber.close()

    service = run(scenario, (200, {"text": "x", "language": None}, {}))
    assert "prompt" not in service.forms[0]


def test_429_waits_retry_after_and_tries_again() -> None:
    async def scenario(service: FakeAudioService) -> None:
        transcriber = AudioServiceTranscriber(service.url, "default")
        try:
            assert (await transcriber.transcribe(pcm16k=PCM, prompt="")).text == "after the wait"
        finally:
            await transcriber.close()

    service = run(scenario, (429, error("busy", "the request list is full"), {"Retry-After": "0.1"}),
                  (200, {"text": "after the wait", "language": "en"}, {}))
    assert len(service.forms) == 2


def test_429_until_the_timeout_fails() -> None:
    async def scenario(service: FakeAudioService) -> None:
        transcriber = AudioServiceTranscriber(service.url, "default", timeout_s=0.5)
        try:
            with pytest.raises(TranscriptionError, match="429"):
                await transcriber.transcribe(pcm16k=PCM, prompt="")
        finally:
            await transcriber.close()

    busy: Answer = (429, error("busy", "full"), {"Retry-After": "0.2"})
    service = run(scenario, *[busy] * 10)
    assert 2 <= len(service.forms) <= 4


def test_error_answer_fails_with_its_code() -> None:
    async def scenario(service: FakeAudioService) -> None:
        transcriber = AudioServiceTranscriber(service.url, "auto")
        try:
            with pytest.raises(TranscriptionError, match="404 model_not_found: no model auto"):
                await transcriber.transcribe(pcm16k=PCM, prompt="")
            with pytest.raises(TranscriptionError, match="the answer of the audio service has no text"):
                await transcriber.transcribe(pcm16k=PCM, prompt="")
        finally:
            await transcriber.close()

    run(scenario, (404, error("model_not_found", "no model auto"), {}), (200, {"language": "en"}, {}))


def test_unreachable_service_fails() -> None:
    async def scenario(service: FakeAudioService) -> None:
        url = service.url
        await service.stop()
        transcriber = AudioServiceTranscriber(url, "default")
        try:
            with pytest.raises(TranscriptionError, match="not reachable"):
                await transcriber.transcribe(pcm16k=PCM, prompt="")
        finally:
            await transcriber.close()

    run(scenario)
