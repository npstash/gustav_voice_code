# System Test Report (STR) — gustav_voice_code

## 1. Test run

| Item | Value |
| --- | --- |
| Commit | 35dcf345bfcb + changes |
| Version of the image gustav_voice_code | 0.4.3 |
| Date of the test run | 2026-12-24 |

## 2. Results

Tests passed: 366

### 2.1 Failed tests

None.

### 2.2 Skipped tests

| Test | Reason |
| --- | --- |
| `components/voice_client/tests/test_voice_logic.py`: each test of the file (23) | Mark `voice`: `run.sh test` does not run these tests. |
| `components/voice_client/tests/test_client_flow.py`: each test of the file (25) | Mark `voice`: `run.sh test` does not run these tests. The runtime of the tests has no numpy. |
| `components/voice_client/tests/test_target.py`: each test of the file (4) | Mark `target`: the target machine, the model files and the audio service were not available. |
| `components/discord_bot/tests/test_bot_flow.py`: each test of the file (11) | Mark `voice`: `run.sh test` does not run these tests. The runtime of the tests has no Pycord and no audio library. |
| `components/livekit_bot/tests/test_livekit_server.py`: each test of the file (4) | Mark `target`: the LiveKit server binary and the LiveKit SDK were not available. |

## 3. Line coverage

| Scope | Line coverage |
| --- | --- |
| Project | 76 % |
| voice_client | 79 % |
| discord_bot | 28 % |
| livekit_bot | 92 % |
| process | 79 % |
