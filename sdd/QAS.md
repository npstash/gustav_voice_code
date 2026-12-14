# Quality Attribute Scenarios — Voice Code

Quality attribute scenarios in the ADD (SEI) format. Each scenario is measurable and testable. The artifacts are the containers and components of [DESIGN.md](DESIGN.md).

Values are uppercase names. Their defaults are in [Default values](#default-values), in [SRS.md](SRS.md#default-values), in [DESIGN.md](DESIGN.md#12-default-values), or in the design of the project that defines them.

Tests on the target machine: tests that the owner runs on the target machine, in the container of the voice client (`run.sh qas`). They run without Discord, with the committed sample files in `components/discord_bot/tests/fixtures/audio/`.

---

## QAS-001 — Time from speech to command

- **Quality attribute:** Performance
- **Source of stimulus:** The user
- **Stimulus:** Ends a spoken command of SAMPLE_SPEECH_SHORT (10 s) or SAMPLE_SPEECH_LENGTH (30 s) of speech. The voice client detects the end of the utterance.
- **Environment:** Normal operation on the target machine. The audio service runs and its models are loaded. The owner check and the guard as in the configuration. The scenario applies also to the audio through livekit_bot, with the same limits.
- **Artifact:** Voice client: audio layer and server layer; the audio service
- **Response:** The voice client sends the utterance to the audio service with TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) (REQ-023). It applies the owner check and the guard, and sends the command to the Agent Broker.
- **Response measure:** Time from the detection of the end of the utterance to the send of the command ≤ SPEECH_TO_COMMAND_MAX (1 s) for SAMPLE_SPEECH_SHORT (10 s), and ≤ SPEECH_TO_COMMAND_LONG_MAX (2 s) for SAMPLE_SPEECH_LENGTH (30 s). The time includes the call to the audio service. The silence before the detection, SILENCE_TIMEOUT (2000 ms), does not count.
- **Related ADR:** [ADR-20261027-move_to_nuc15](adr/ADR-20261027-move_to_nuc15.md), [ADR-20261115-service_split](adr/ADR-20261115-service_split.md)
- **Verification (test):** `test_qas_001_speech_to_command` (target machine), with sample speech of SAMPLE_SPEECH_SHORT (10 s) and SAMPLE_SPEECH_LENGTH (30 s).

## QAS-002 — Time from reply to speech

- **Quality attribute:** Performance
- **Source of stimulus:** The current agent, through the Agent Broker
- **Stimulus:** Sends a reply of SAMPLE_REPLY_WORDS (200) words. Its first sentence has up to SAMPLE_SENTENCE_WORDS (30) words. A second reply has a first sentence with parts in the other language (REQ-154).
- **Environment:** Normal operation on the target machine. All models are loaded. The scenario applies also to the audio through livekit_bot with the speech side `service`, with the same limits.
- **Artifact:** Voice client: server layer, feedback, speech engine
- **Response:** The voice client makes the parts of the speech until they give PREBUFFER (1000 ms), and starts to transmit the stream. It makes the speech of the next parts while it transmits (REQ-034).
- **Response measure:** Time from the receipt of the reply to the start of the speech transmission ≤ REPLY_TO_SPEECH_MAX (0.25 s)
- **Related ADR:** [ADR-20261027-move_to_nuc15](adr/ADR-20261027-move_to_nuc15.md)
- **Verification (test):** `test_qas_002_reply_to_speech` (target machine), with sample replies in English and Polish. `test_qas_002_mixed_reply_to_speech` (target machine), with an English and a Polish sentence with parts in the other language, spoken with the MULTILINGUAL_METHOD of their language.

## QAS-003 — Push of agent events

- **Quality attribute:** Performance (responsiveness of the status cues)
- **Source of stimulus:** The current agent
- **Stimulus:** Reports a new activity, or ends a command.
- **Environment:** Normal operation. One client is connected to the session stream through the Agent Broker.
- **Artifact:** The Agent Broker; voice client: server layer
- **Response:** The Agent Broker passes the status or the reply of the agent to each connected client, without a request of the client.
- **Response measure:** Time from the event of the agent to the receipt by the client ≤ EVENT_PUSH_MAX (0.5 s)
- **Related ADR:** —
- **Verification (test):** **MISSING:** a test that measures the time. `test_voice_command_gives_status_and_reply` checks only the events ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)).

## QAS-004 — Command sent again

- **Quality attribute:** Reliability
- **Source of stimulus:** A client
- **Stimulus:** Gets no answer and sends the same command again with the same ID.
- **Environment:** The network fails after the agent received the command.
- **Artifact:** Voice client: agent client
- **Response:** The voice client sends the command again with the same ID. The agent runs it one time and answers the second request with the status `duplicate`.
- **Response measure:** Number of runs of the command = 1
- **Related ADR:** [ADR-20261003-server_client_split](adr/ADR-20261003-server_client_split.md)
- **Verification (test):** `test_command_sent_again_with_the_same_id`

## QAS-007 — Connection to the server lost

- **Quality attribute:** Availability
- **Source of stimulus:** The network, or a restart of the Agent Broker or of the agent
- **Stimulus:** The session stream breaks.
- **Environment:** Normal operation. A reply can be ready while the client is not connected.
- **Artifact:** Voice client: server layer and watchdog; the Agent Broker
- **Response:** The client speaks "unreachable" one time and connects again every RECONNECT_INTERVAL (5 s). At each connection, the Agent Broker gives the state of the session. Then it gives the last reply one time, if it is not older than REPLY_REPLAY (600 s) and no stream got it. RECONNECT_INTERVAL is a value of the client library. The design of the project gustaw_agent_broker, section 12, defines RECONNECT_INTERVAL and REPLY_REPLAY.
- **Response measure:** Interval between tries = RECONNECT_INTERVAL (5 s). A reply not older than REPLY_REPLAY (600 s) reaches the client 1 time.
- **Related ADR:** [ADR-20261003-server_client_split](adr/ADR-20261003-server_client_split.md)
- **Verification (test):** `test_reconnect_after_the_stream_breaks`, `test_server_not_reachable`, `test_server_not_reachable_is_spoken_once`

## QAS-008 — Voice connection lost

- **Quality attribute:** Availability
- **Source of stimulus:** Discord
- **Stimulus:** The voice connection of the bot ends.
- **Environment:** An allowed user is in the voice channel.
- **Artifact:** Voice client: bot watchdog
- **Response:** The voice client joins again every VOICE_REJOIN (10 s) and logs each try.
- **Response measure:** Interval between tries = VOICE_REJOIN (10 s)
- **Related ADR:** —
- **Verification (test):** **MISSING:** no automatic test. `test_voice_presence_joins_for_allowed_users_and_leaves_when_empty` covers only the presence ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)).

## QAS-010 — Identity of the Agent Broker

- **Quality attribute:** Security
- **Source of stimulus:** A program in the network
- **Stimulus:** Answers a connection of the voice client with a certificate that is not the certificate of the Agent Broker.
- **Environment:** Normal operation.
- **Artifact:** Voice client: server layer and the client library of the Agent Broker
- **Response:** The client stops the connection and sends no credentials.
- **Response measure:** Connections accepted with another certificate = 0
- **Related ADR:** [ADR-20261115-service_split](adr/ADR-20261115-service_split.md)
- **Verification (test):** **MISSING:** a test with another certificate ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)).

## QAS-011 — Secrets

- **Quality attribute:** Security
- **Source of stimulus:** The system
- **Stimulus:** Uses a secret: a token or a password.
- **Environment:** Normal operation, all log levels.
- **Artifact:** All containers; common: vault
- **Response:** The system gets the secret only from the vault. Exception: the passwords of the user store come from its file (REQ-168). It does not write the secret to the repository, to a log, to Discord or to a LiveKit room.
- **Response measure:** Secret values in the repository, the logs, the Discord channels and the room messages = 0
- **Related ADR:** —
- **Verification (test):** `test_git_credential_helper`. **MISSING:** a test that checks the log lines for secret values ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)).

## QAS-013 — Tests without Discord and secrets

- **Quality attribute:** Testability
- **Source of stimulus:** CI
- **Stimulus:** Runs the tests of the components.
- **Environment:** GitHub Actions, without Discord, audio libraries or secrets.
- **Artifact:** Voice client: server layer and command-line mode; common
- **Response:** The tests run against a fake SDK client, a fake server and fake secrets.
- **Response measure:** Tests that need Discord, audio or secrets in CI = 0
- **Related ADR:** [ADR-20261003-server_client_split](adr/ADR-20261003-server_client_split.md)
- **Verification (test):** CI workflow `tests.yml`; `test_scripted_conversation`, `test_cli_loads_no_discord_and_no_audio_library`, `test_cli_path_of_the_bot_loads_no_discord_and_no_audio_library`

## QAS-014 — Silence detection

- **Quality attribute:** Performance (correct end of an utterance)
- **Source of stimulus:** The user, in a moving car
- **Stimulus:** Speaks a command in car noise, with pauses of up to SAMPLE_PAUSE (2.4 s). Or only car noise comes.
- **Environment:** The reference samples: car noise (Prius, 6 s), FLEURS speech in English and Polish, their mixes at a signal-to-noise ratio of 20, 10, 5 and 0 dB, and speech with pauses of 1.0, 2.0 and 2.4 s.
- **Artifact:** Voice client: segmenter with the provider `silero` and voice activity detection
- **Response:** The voice client finds the speech, keeps the pauses inside the utterance, ends the utterance after SILENCE_TIMEOUT (2000 ms) and cuts the audio after the last speech.
- **Response measure:**
  - Noise only (24 s): frames marked as speech ≤ NOISE_SPEECH_MAX (1%), and 0 utterances.
  - A pause of up to SAMPLE_PAUSE (2.4 s) splits 0 utterances.
  - At a signal-to-noise ratio of 5 dB or more: the detected end of speech is within END_TOLERANCE of the reference end.
  - The audio of the utterance ends POST_SPEECH_AUDIO (150 ms) after the detected end of speech.
- **Related ADR:** [ADR-20261027-move_to_nuc15](adr/ADR-20261027-move_to_nuc15.md)
- **Verification (test):** `test_qas_014_silence_detection` (target machine).

## QAS-015 — Outputs of two conversations

- **Quality attribute:** Reliability
- **Source of stimulus:** The owner in Discord, and a user in the app
- **Stimulus:** The Discord conversation and an app conversation each run a command at the same time. Status events, replies and notices of both agent sessions come while the other command runs.
- **Environment:** Normal operation. discord_bot and livekit_bot are on. Both conversations use the same agent.
- **Artifact:** Voice client: the conversation part (pipeline, agent selection, output channels); discord_bot; livekit_bot
- **Response:** The voice client gives each output only to the output channels of the conversation that sent the command.
- **Response measure:** Outputs in the wrong conversation = 0
- **Related ADR:** [ADR-20261214-conversations_livekit_bot](adr/ADR-20261214-conversations_livekit_bot.md)
- **Verification (test):** **MISSING:** a test with two conversations and the fake of the Agent Broker.

## QAS-016 — Reply while another conversation speaks

- **Quality attribute:** Performance
- **Source of stimulus:** The agent of the conversation B, through the Agent Broker
- **Stimulus:** Sends a reply of SAMPLE_REPLY_WORDS (200) words. The conversation A got a reply of SAMPLE_REPLY_WORDS (200) words just before and speaks it.
- **Environment:** Normal operation on the target machine. All models are loaded. Both conversations have the speech side `service`.
- **Artifact:** Voice client: speech engine and the speech worker of each conversation
- **Response:** The voice client makes the first parts of the speech of conversation B until they give PREBUFFER (1000 ms). Then it starts to transmit the stream. The speech of conversation A continues.
- **Response measure:** Time from the receipt of the reply of conversation B to the start of its speech transmission ≤ REPLY_TO_SPEECH_BUSY_MAX (0.5 s)
- **Related ADR:** [ADR-20261214-conversations_livekit_bot](adr/ADR-20261214-conversations_livekit_bot.md)
- **Verification (test):** **MISSING:** a test on the target machine with two conversations.

## QAS-017 — Restart of the LiveKit server

- **Quality attribute:** Availability
- **Source of stimulus:** The LiveKit server
- **Stimulus:** Stops and starts again, e.g. after an update or a change of the public address.
- **Environment:** livekit_bot is in the rooms of users with a connection. A command of a conversation can run.
- **Artifact:** livekit_bot: room link; voice client: the conversations
- **Response:** livekit_bot connects again every LIVEKIT_REJOIN (5 s), with no limit, and joins again each room. The conversations and their agent sessions stay.
- **Response measure:** Interval between tries = LIVEKIT_REJOIN (5 s), for each length of the outage. Conversations lost = 0. Agent sessions changed = 0.
- **Related ADR:** [ADR-20261214-conversations_livekit_bot](adr/ADR-20261214-conversations_livekit_bot.md)
- **Verification (test):** **MISSING:** a test with a real LiveKit server that stops for longer than the reconnect of the SDK.

## QAS-018 — Reply while the app is away

- **Quality attribute:** Reliability
- **Source of stimulus:** The agent of an app conversation, through the Agent Broker
- **Stimulus:** Sends a reply while the app has no connection.
- **Environment:** The history store of the conversation is on. The app connects later.
- **Artifact:** Voice client: history store; livekit_bot: history reader
- **Response:** The voice client stores the reply in the history of the conversation. livekit_bot sends it with the history at the next connect.
- **Response measure:** The reply is in the history at the next connect 1 time, with its original text.
- **Related ADR:** [ADR-20261214-conversations_livekit_bot](adr/ADR-20261214-conversations_livekit_bot.md)
- **Verification (test):** **MISSING:** a test of the history with a reply while the conversation has no connection.

## Scenario register

| ID | Attribute | Measure | ADR | Test |
| :-: | :-: | :-: | :-: | :-: |
| QAS-001 | Performance | ≤ SPEECH_TO_COMMAND_MAX (1 s) for 10 s, ≤ SPEECH_TO_COMMAND_LONG_MAX (2 s) for 30 s | ADR-20261027-move_to_nuc15, ADR-20261115-service_split | target machine |
| QAS-002 | Performance | ≤ REPLY_TO_SPEECH_MAX (0.25 s) | ADR-20261027-move_to_nuc15 | target machine |
| QAS-003 | Performance | ≤ EVENT_PUSH_MAX (0.5 s) | — | **MISSING** ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)) |
| QAS-004 | Reliability | 1 run | ADR-20261003-server_client_split | yes |
| QAS-007 | Availability | RECONNECT_INTERVAL (5 s), 1 replay | ADR-20261003-server_client_split | yes |
| QAS-008 | Availability | VOICE_REJOIN (10 s) | — | **MISSING** ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)) |
| QAS-010 | Security | 0 accepted | ADR-20261115-service_split | **MISSING** ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)) |
| QAS-011 | Security | 0 secret values | — | partial ([#6](https://github.com/npstash/gustaw_voice_code/issues/6)) |
| QAS-013 | Testability | 0 such tests in CI | ADR-20261003-server_client_split | yes |
| QAS-014 | Performance | NOISE_SPEECH_MAX (1%), 0 splits, END_TOLERANCE | ADR-20261027-move_to_nuc15 | target machine |
| QAS-015 | Reliability | 0 outputs in the wrong conversation | ADR-20261214-conversations_livekit_bot | **MISSING** |
| QAS-016 | Performance | ≤ REPLY_TO_SPEECH_BUSY_MAX (0.5 s) | ADR-20261214-conversations_livekit_bot | **MISSING** |
| QAS-017 | Availability | LIVEKIT_REJOIN (5 s), no limit, 0 conversations lost | ADR-20261214-conversations_livekit_bot | **MISSING** |
| QAS-018 | Reliability | 1 time in the history, with the original text | ADR-20261214-conversations_livekit_bot | **MISSING** |

## Default values

| Name | Default | Unit | Configuration key | Meaning |
| --- | --- | --- | --- | --- |
| SPEECH_TO_COMMAND_MAX | 1 | s | — | Maximum time from the end of an utterance to the send of the command, for SAMPLE_SPEECH_SHORT |
| SPEECH_TO_COMMAND_LONG_MAX | 2 | s | — | Maximum time from the end of an utterance to the send of the command, for SAMPLE_SPEECH_LENGTH |
| SAMPLE_SPEECH_LENGTH | 30 | s | — | Speech in the long test utterance of QAS-001 |
| SAMPLE_SPEECH_SHORT | 10 | s | — | Speech in the short test utterance of QAS-001 |
| REPLY_TO_SPEECH_MAX | 0.25 | s | — | Maximum time from the receipt of a reply to the start of speech |
| SAMPLE_REPLY_WORDS | 200 | words | — | Length of the test reply of QAS-002 |
| SAMPLE_SENTENCE_WORDS | 30 | words | — | Maximum length of the first sentence of the test reply of QAS-002 |
| EVENT_PUSH_MAX | 0.5 | s | — | Maximum time from an SDK event to the receipt by the client |
| NOISE_SPEECH_MAX | 1 | % | — | Maximum share of noise frames marked as speech |
| SAMPLE_PAUSE | 2.4 | s | — | Longest pause inside the test utterances of QAS-014 |
| END_TOLERANCE | 500 | ms | — | Maximum error of the detected end of speech |
| VOICE_REJOIN | 10 | s | client `watchdog.voice_rejoin_s` | Interval of the voice rejoin tries |
| REPLY_TO_SPEECH_BUSY_MAX | 0.5 | s | — | Maximum time from the receipt of a reply to the start of speech while another conversation speaks |
