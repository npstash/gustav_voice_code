# Quality Attribute Scenarios (QAS) — Voice Code

**SDD template version:** 2

## Terms

- **Agent:** a coding agent that the Agent Broker gives by its name.
- **Agent Broker:** the external system that gives the agents by their names, with their sessions, chats, commands and events.
- **App:** the Android app of the project gustav_voice_code_android.
- **Audio service:** the external system that changes the audio of an utterance to text.
- **Conversation:** the unit that a front end opens in the voice client, for one front end and one user.
- **Current agent:** the agent that a conversation uses.
- **Guard:** the check that accepts a spoken command only if its text has a match of the guard phrase.
- **Owner:** the developer who uses the coding agents and maintains the system.
- **Owner check:** the check that accepts a spoken command only from the speaker identity of the owner.
- **Part:** a piece of the speech of a text that the voice client makes as one unit: a sentence, or a piece of a sentence in another language.
- **Room:** the LiveKit room of one user. The app and livekit_bot are its participants.
- **Target machine:** the machine that runs the system: one Ubuntu Server machine with Docker. The target host is the same machine.
- **User:** a person or a client program that voice code knows by a user ID.
- **Utterance:** the audio of one spoken input of a user, from its first speech to the silence that ends it.
- **Voice client:** the part of the system that does the voice work for each conversation: the component voice_client.

---

## QAS-001 — Time from speech to command

- **Quality attribute:** Performance
- **Source of stimulus:** The user
- **Stimulus:** Ends a spoken command of SAMPLE_SPEECH_SHORT (10 s) or SAMPLE_SPEECH_LENGTH (30 s) of speech. The voice client detects the end of the utterance.
- **Environment:** Normal operation on the target machine. The audio service runs and its models are loaded. The owner check and the guard as in the configuration. The scenario applies also to the audio of the Android app, with the same limits.
- **Artifact:** The voice client, from the end of the utterance to the send of the command; the audio service
- **Response:** The voice client sends the utterance to the audio service with TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`). It applies the owner check and the guard, and sends the command to the Agent Broker.
- **Response measure:** Time from the detection of the end of the utterance to the send of the command ≤ SPEECH_TO_COMMAND_MAX (1 s) for SAMPLE_SPEECH_SHORT (10 s), and ≤ SPEECH_TO_COMMAND_LONG_MAX (2 s) for SAMPLE_SPEECH_LENGTH (30 s). The time includes the call to the audio service. The silence before the detection, SILENCE_TIMEOUT (1500 ms), does not count.

## QAS-002 — Time from reply to speech

- **Quality attribute:** Performance
- **Source of stimulus:** The current agent, through the Agent Broker
- **Stimulus:** Sends a reply of SAMPLE_REPLY_WORDS (200) words. Its first sentence has up to SAMPLE_SENTENCE_WORDS (30) words. A second reply has a first sentence with parts in the other language.
- **Environment:** Normal operation on the target machine. All models are loaded. No other conversation makes speech at the same time. The scenario applies also to the audio of the Android app, with the same limits.
- **Artifact:** The voice client, from the receipt of the reply to the speech
- **Response:** The voice client makes the parts of the speech until they give PREBUFFER (1000 ms), and starts to transmit the stream. It makes the speech of the next parts while it transmits.
- **Response measure:** Time from the receipt of the reply to the start of the speech transmission ≤ REPLY_TO_SPEECH_MAX (0.25 s)

## QAS-013 — Tests without Discord and secrets

- **Quality attribute:** Testability
- **Source of stimulus:** CI
- **Stimulus:** Runs the tests of the components.
- **Environment:** GitHub Actions, without Discord, audio libraries or secrets.
- **Artifact:** The tests of the system; the command-line mode
- **Response:** The tests run against the fake of the Agent Broker, a fake audio service, a fake room server, fake engines and fake secrets.
- **Response measure:** Tests that need Discord, audio or secrets in CI = 0

## QAS-014 — Silence detection

- **Quality attribute:** Performance (correct end of an utterance)
- **Source of stimulus:** The user, in a moving car
- **Stimulus:** Speaks a command in car noise, with pauses of up to SAMPLE_PAUSE (1.0 s). Or only car noise comes.
- **Environment:** The reference samples: car noise (Prius, 6 s), FLEURS speech in English and Polish, their mixes at a signal-to-noise ratio of 20, 10, 5 and 0 dB, and speech with a pause of SAMPLE_PAUSE (1.0 s).
- **Artifact:** The voice client: the detection of the utterances
- **Response:** The voice client finds the speech, keeps the pauses inside the utterance, ends the utterance after SILENCE_TIMEOUT (1500 ms) and cuts the audio after the last speech.
- **Response measure:**
  - Noise only (24 s): frames marked as speech ≤ NOISE_SPEECH_MAX (1%), and 0 utterances.
  - A pause of up to SAMPLE_PAUSE (1.0 s) splits 0 utterances.
  - At a signal-to-noise ratio of 5 dB or more: the detected end of speech is within END_TOLERANCE of the reference end.
  - The audio of the utterance ends POST_SPEECH_AUDIO (150 ms) after the detected end of speech.

---

## Scenario register

| ID | Attribute | Measure |
| :-: | :-: | :-: |
| QAS-001 | Performance | ≤ SPEECH_TO_COMMAND_MAX (1 s) for 10 s, ≤ SPEECH_TO_COMMAND_LONG_MAX (2 s) for 30 s |
| QAS-002 | Performance | ≤ REPLY_TO_SPEECH_MAX (0.25 s) |
| QAS-013 | Testability | 0 such tests in CI |
| QAS-014 | Performance | NOISE_SPEECH_MAX (1%), 0 splits, END_TOLERANCE |

## PRD map

| PRD entry | Scenarios |
| --- | --- |
| S-01 | QAS-001, QAS-002, QAS-014 |
| S-02 | none |
| S-03 | QAS-001, QAS-002 |
| D-01 | none |
| D-02 | QAS-001, QAS-002 |
| D-03 | QAS-014 |
| D-04 | none |
| D-06 | none |
| C-01 | none |
| C-02 | none |
| C-03 | none |
| C-04 | QAS-013 |

## Open issues

None.

## Default values

The scenarios use also these values of [SRS.md](SRS.md#default-values): TRANSCRIPTION_MODEL, SILENCE_TIMEOUT, PREBUFFER and POST_SPEECH_AUDIO.

| Name | Default | Unit | Configuration key | Meaning |
| --- | --- | --- | --- | --- |
| SPEECH_TO_COMMAND_MAX | 1 | s | — | Maximum time from the end of an utterance to the send of the command, for SAMPLE_SPEECH_SHORT |
| SPEECH_TO_COMMAND_LONG_MAX | 2 | s | — | Maximum time from the end of an utterance to the send of the command, for SAMPLE_SPEECH_LENGTH |
| SAMPLE_SPEECH_LENGTH | 30 | s | — | Speech in the long test utterance of QAS-001 |
| SAMPLE_SPEECH_SHORT | 10 | s | — | Speech in the short test utterance of QAS-001 |
| REPLY_TO_SPEECH_MAX | 0.25 | s | — | Maximum time from the receipt of a reply to the start of speech |
| SAMPLE_REPLY_WORDS | 200 | words | — | Length of the test reply of QAS-002 |
| SAMPLE_SENTENCE_WORDS | 30 | words | — | Maximum length of the first sentence of the test reply of QAS-002 |
| NOISE_SPEECH_MAX | 1 | % | — | Maximum share of noise frames marked as speech |
| SAMPLE_PAUSE | 1.0 | s | — | Longest pause inside the test utterances of QAS-014. It is shorter than SILENCE_TIMEOUT (1500 ms) |
| END_TOLERANCE | 500 | ms | — | Maximum error of the detected end of speech |
