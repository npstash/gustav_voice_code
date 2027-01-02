# System Test Report (STR) — gustav_voice_code

**SDD template version:** 2

## 1. Test run

| Item | Value |
| --- | --- |
| Commit | 7ccf5f622d10 + changes |
| Version of the image gustav_voice_code | 0.8.2 |
| Date of the test run | 2027-01-02 |

## 2. Results

| Test framework | Tests passed |
| --- | --- |
| pytest | 553 |

### 2.3 Skipped tests

| Test | Reason |
| --- | --- |
| `components/voice_client/tests/test_client_flow.py`: each test of the file (26) | Mark `voice`. The runtime of the tests has no numpy. |
| `components/voice_client/tests/test_target.py`: each test of the file (4 test functions) | Marks `target`, `target_models`: the target machine, the model files and the audio service were not available. The runtime of the tests has no numpy. |
| `components/discord_bot/tests/test_bot_flow.py`: each test of the file (14) | Mark `voice`. The runtime of the tests has no Pycord and no audio library. |
| `components/livekit_bot/tests/test_livekit_server.py`: each test of the file (4) | Marks `target`, `target_livekit`: the LiveKit server binary and the LiveKit SDK were not available. |

## 3. Line coverage

The values are the union of the test runs of the six components.

| Scope | Line coverage |
| --- | --- |
| Project | 86 % |
| `components/admin_console/` | 98 % |
| `components/admin_console/src/gustav_voice_code_admin_console/` | 98 % |
| `components/discord_bot/` | 16 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/` | 16 % |
| `components/livekit_bot/` | 90 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/` | 90 % |
| `components/process/` | 90 % |
| `components/process/src/gustav_voice_code_process/` | 90 % |
| `components/voice_client/` | 90 % |
| `components/voice_client/src/gustav_voice_code_voice_client/` | 90 % |
| `components/web/` | 99 % |
| `components/web/src/gustav_voice_code_web/` | 99 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/` | 99 % |
| `components/admin_console/src/gustav_voice_code_admin_console/__init__.py` | 100 % |
| `components/admin_console/src/gustav_voice_code_admin_console/console.py` | 98 % |
| `components/admin_console/src/gustav_voice_code_admin_console/loglines.py` | 97 % |
| `components/admin_console/src/gustav_voice_code_admin_console/sessions.py` | 97 % |
| `components/admin_console/src/gustav_voice_code_admin_console/settings.py` | 100 % |
| `components/admin_console/src/gustav_voice_code_admin_console/values.py` | 99 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/__init__.py` | 100 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/audio.py` | 0 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` | 0 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/capture.py` | 0 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/frontend.py` | 90 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/install_pycord.py` | 0 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/messages.py` | 100 % |
| `components/discord_bot/src/gustav_voice_code_discord_bot/settings.py` | 94 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/__init__.py` | 100 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/addresses.py` | 100 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` | 94 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/frontend.py` | 85 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/livekit_sdk.py` | 60 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/login.py` | 95 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/messages.py` | 100 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/rooms.py` | 98 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/sdk.py` | 100 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/server_restart.py` | 96 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/settings.py` | 98 % |
| `components/livekit_bot/src/gustav_voice_code_livekit_bot/tokens.py` | 100 % |
| `components/process/src/gustav_voice_code_process/__init__.py` | 100 % |
| `components/process/src/gustav_voice_code_process/__main__.py` | 0 % |
| `components/process/src/gustav_voice_code_process/frontends.py` | 100 % |
| `components/process/src/gustav_voice_code_process/settings.py` | 99 % |
| `components/process/src/gustav_voice_code_process/start.py` | 88 % |
| `components/voice_client/src/gustav_voice_code_voice_client/__init__.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/accounts.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` | 91 % |
| `components/voice_client/src/gustav_voice_code_voice_client/client.py` | 86 % |
| `components/voice_client/src/gustav_voice_code_voice_client/commands.py` | 98 % |
| `components/voice_client/src/gustav_voice_code_voice_client/config.py` | 92 % |
| `components/voice_client/src/gustav_voice_code_voice_client/context_terms.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` | 93 % |
| `components/voice_client/src/gustav_voice_code_voice_client/credentials.py` | 91 % |
| `components/voice_client/src/gustav_voice_code_voice_client/database.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/downloader.py` | 92 % |
| `components/voice_client/src/gustav_voice_code_voice_client/engines.py` | 0 % |
| `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` | 96 % |
| `components/voice_client/src/gustav_voice_code_voice_client/filters.py` | 97 % |
| `components/voice_client/src/gustav_voice_code_voice_client/gitinfo.py` | 82 % |
| `components/voice_client/src/gustav_voice_code_voice_client/guard.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/history.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/jsontypes.py` | 75 % |
| `components/voice_client/src/gustav_voice_code_voice_client/languages.py` | 96 % |
| `components/voice_client/src/gustav_voice_code_voice_client/logs.py` | 98 % |
| `components/voice_client/src/gustav_voice_code_voice_client/multilingual.py` | 91 % |
| `components/voice_client/src/gustav_voice_code_voice_client/outputs.py` | 97 % |
| `components/voice_client/src/gustav_voice_code_voice_client/passwords.py` | 99 % |
| `components/voice_client/src/gustav_voice_code_voice_client/pcm.py` | 64 % |
| `components/voice_client/src/gustav_voice_code_voice_client/plan.py` | 91 % |
| `components/voice_client/src/gustav_voice_code_voice_client/recording.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/resample.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/schema.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/segmenter.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/settings.py` | 93 % |
| `components/voice_client/src/gustav_voice_code_voice_client/shared.py` | 98 % |
| `components/voice_client/src/gustav_voice_code_voice_client/sounds.py` | 0 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech.py` | 79 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/__init__.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/hashes.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/markdown.py` | 99 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/parentheses.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/paths.py` | 96 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/symbols.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/speech_filters/urls.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/spoken_text.py` | 99 % |
| `components/voice_client/src/gustav_voice_code_voice_client/state.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/timing.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/tls.py` | 100 % |
| `components/voice_client/src/gustav_voice_code_voice_client/transcriber.py` | 94 % |
| `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` | 98 % |
| `components/voice_client/src/gustav_voice_code_voice_client/users.py` | 99 % |
| `components/web/src/gustav_voice_code_web/__init__.py` | 100 % |
| `components/web/src/gustav_voice_code_web/addresses.py` | 100 % |
| `components/web/src/gustav_voice_code_web/login_limit.py` | 100 % |
| `components/web/src/gustav_voice_code_web/logins.py` | 98 % |
| `components/web/src/gustav_voice_code_web/server.py` | 98 % |
| `components/web/src/gustav_voice_code_web/settings.py` | 98 % |
