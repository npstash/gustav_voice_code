# Design — Voice Code

The full view of the architecture. This is the source of truth for the intended architecture. For the reasons, see the ADRs and the [ADL](ADL.md). The structure follows the C4 model, levels 1 to 3.

Diagrams are Mermaid `flowchart` with C4 conventions. Values are uppercase names. Their defaults are in [Default values](#12-default-values), in [SRS.md](SRS.md#default-values), in [QAS.md](QAS.md#default-values), or in the design of the project that defines them.

Voice Code uses two services of other projects, only through their APIs. Each service can be replaced:

- Agent Broker (the design of the project gustaw_agent_broker): one API for several agents, and the message schema. Voice Code does not call an agent directly.
- Audio service (the design of the project gustaw_audio_service): speech to text.

## 1. Overview

Voice Code lets the owner speak to a coding agent while driving and hear the result. The project is gustaw_voice_code in the group gustaw. A Discord bot (discord_bot) receives the voice and gives each utterance to the voice client (voice_client). The voice client sends the utterance to the audio service for the speech to text. It sends the text to an agent through the Agent Broker, and makes the speech of the reply. The bot plays the speech in the voice channel. The voice client has an API with no Discord dependency.

## 2. Architectural drivers

- Functional requirements: [SRS.md](SRS.md). Main features: audio input and output (1), text interaction (2), lifecycle (3), administration (4), AI agent (5).
- Quality attributes: [QAS.md](QAS.md). Main drivers: time from speech to command (QAS-001), time from reply to speech (QAS-002), push of agent events (QAS-003), recovery (QAS-004, QAS-007, QAS-008), security (QAS-010, QAS-011), silence detection in a car (QAS-014).
- Constraints:
  - All components are free. Discord is the only remote service of Voice Code for the conversation. GitHub and Hugging Face are used only for git and for model downloads.
  - The target platform is Ubuntu Server 26.04 LTS. Each process container runs in a Docker container (section 9). Python 3.14 in the images; 3.12 or later for the tests.
  - The voice client uses the agents only through the Agent Broker.
  - pip installs the Python dependencies. The image adds the system packages (section 9.3).

## 3. System context (C4 level 1)

System boundary: the voice client is inside the system. The Agent Broker, the audio service, the credential daemon, the vault of the project and Docker are outside.

```mermaid
flowchart TD
    O["Owner<br/><i>person, Discord app on the phone</i>"]
    D["Discord<br/><i>external system</i>"]
    S["Voice Code<br/><i>this system</i>"]
    AS["Audio service<br/><i>external system</i>"]
    AB["Agent Broker<br/><i>external system</i>"]
    H["Hugging Face<br/><i>external system</i>"]
    K["Credential daemon<br/><i>host daemon of maya-auth</i>"]
    V[("Vault<br/><i>repository tool</i>")]
    DK["Docker engine<br/><i>host</i>"]

    O -->|speaks, types, reads, listens| D
    D <-->|voice and text, Discord gateway| S
    S -->|clips, HTTP on 127.0.0.1| AS
    S -->|commands, events, HTTPS| AB
    S -->|downloads models, HTTPS| H
    S -->|gets secrets, Unix socket| K
    K -->|reads| V
    DK -->|starts, restarts| S
```

- **Owner:** The only user. Speaks and types in Discord. Maintains the system through the Discord text channels.
- **Discord:** Carries the voice channel, the text channel, the log channel and the command channel.
- **Audio service:** Changes each clip to text. On request, it tells who spoke.
- **Agent Broker:** Gives the agents by their names, with their sessions, chats, commands and events.
- **Hugging Face:** The source of the voices and of the voice activity detection model.
- **Credential daemon:** The vaultkeeper daemon of maya-auth on the host. It gives the granted secrets of the vault through the socket CREDENTIALS_SOCKET (section 8.5).
- **Vault:** The secrets of the voice client, in the vault VAULT of maya-auth. The local configuration of the host names it.
- **Docker engine:** Starts and restarts the container with the restart policy of the Compose file.
- **Phone app:** A future client of the Agent Broker. It is not implemented. The Agent Broker is reachable on the LAN.

## 4. Containers (C4 level 2)

```mermaid
flowchart TD
    D["Discord"]
    AS["Audio service<br/><i>external system</i>"]
    AB["Agent Broker<br/><i>external system</i>"]
    K["Credential daemon<br/><i>external system</i>"]
    subgraph S["Voice Code"]
        VC["gustaw_voice_code<br/><i>Python, Pycord, Piper, Silero, client library of the Agent Broker</i><br/>components discord_bot and voice_client"]
    end
    DK["Docker engine<br/><i>Compose, restart policy</i>"]

    D <-->|voice, text, Discord gateway| VC
    VC -->|clips, HTTP on 127.0.0.1| AS
    VC -->|commands, HTTPS, basic auth| AB
    AB -->|events, SSE over HTTPS| VC
    VC -->|secrets, Unix socket| K
    DK -->|starts, restarts| VC
```

| Container | Technology | Responsibility | Folders |
| --- | --- | --- | --- |
| gustaw_voice_code | Python, Pycord, Piper, Silero VAD, aiohttp, client library of the Agent Broker | One process with two components. discord_bot connects Discord to the API of voice_client. voice_client does the voice work: the segmenter helper, the call to the audio service, the owner check, the guard, the agent selection, the session of each agent, the commands, the speech output, the command-line mode. | `components/voice_client`, `components/discord_bot` |

- The container runs on the target machine with the host network.
- It has its own Docker image, configuration files, state folder, log file and watchdog.
- Docker Compose defines the container with the restart policy `unless-stopped` (section 9.2).

## 5. Components (C4 level 3)

The project has two components in one container and one process:

- voice_client (`components/voice_client`): the voice client. Its API has no Discord dependency. Another program can use each function of the voice client through this API (section 6.2.1).
- discord_bot (`components/discord_bot`): the Discord front end. It connects Discord to the API of voice_client. It holds no function of the voice client.

discord_bot depends on voice_client. voice_client does not depend on discord_bot. The packages are `gustaw_voice_code_voice_client` and `gustaw_voice_code_discord_bot`.

### 5.1 voice_client

```mermaid
flowchart TD
    FE["Front end<br/><i>discord_bot, or another program</i>"]
    AS["Audio service"]
    AB["Agent Broker"]
    K["Credential daemon"]
    subgraph VC["voice_client"]
        API["API<br/><i>section 6.2.1</i>"]
        PIPE["pipeline<br/><i>states, jobs, delivery, replies</i>"]
        SEG["segmenter<br/><i>provider, helper</i>"]
        TRN["transcriber<br/><i>provider, HTTP</i>"]
        OWN["owner check"]
        GRD["guard"]
        ENG["engines<br/><i>Piper, Silero</i>"]
        ML["multilingual<br/><i>wordfreq</i>"]
        FB["feedback"]
        REC["recording"]
        SND["sounds"]
        PLAN["plan"]
        DL["downloader"]
        AC["agent client<br/><i>broker client, session client, current agent</i>"]
        CLI["cli"]
        INF["config, settings, logs, credentials, gitinfo"]
    end

    FE -->|utterances, typed commands, menu actions| API
    API -->|speech, sounds, replies, states, events| FE
    FE --> SEG
    API --> PIPE
    PIPE --> TRN
    TRN -->|HTTP| AS
    PIPE --> OWN
    PIPE --> GRD
    PIPE --> FB
    PIPE --> AC
    PIPE --> ML
    PIPE --> REC
    SEG --> ENG
    FB --> ENG
    FB --> SND
    AC -->|HTTPS, SSE| AB
    CLI --> AC
    DL --> PLAN
    INF -->|secrets, Unix socket| K
```

| Component | Responsibility |
| --- | --- |
| API (`client`) | The API of voice_client: the class `VoiceClient` and the protocol `FrontEnd` (section 6.2.1). The only entry of a front end. The start of a process: the configuration, the secrets, the models. |
| pipeline (`client`) | The states Listening, Working and Speaking. The queue of the jobs. The delivery of the commands (REQ-027). The replies and the narration. |
| `segmenter` | A helper that a front end calls. A provider, selected by SEGMENTER_PROVIDER (`silero`). Finds the start and the end of each utterance in 16 kHz mono PCM (REQ-015, REQ-016, REQ-145). Cuts the audio after the last speech. One segmenter for each speaker. |
| `transcriber` | Sends each utterance to the audio service with HTTP (REQ-020, REQ-022, REQ-023). Behind the interface `Transcriber`; tests give a fake. |
| owner check | When OWNER_FILTER_ENABLED (false) is true, accepts a spoken command only from OWNER_IDENTITY (empty) (REQ-143). |
| `engines` | Piper (speech) and Silero (voice activity detection), each behind an interface. Loads all models at start (REQ-006). Speaks a sentence with parts in other languages (REQ-154). |
| `multilingual` | Finds the parts of a sentence in another language, by the word frequencies of each language (REQ-154). Behind the interface `WordFrequency`; tests give a fake. |
| `guard` | Checks and removes the guard phrase (REQ-021). |
| `feedback` | Spoken output as a stream of parts with PREBUFFER (REQ-034), status cues and spoken messages (REQ-033 to REQ-044). Gives the speech to the front end. |
| `sounds` | Makes sounds 1, 2 and 3 in code. |
| `recording` | Records each voice session for debugging: the audio of each utterance and a transcript (REQ-155 to REQ-158). Deletes old sessions. |
| `plan` | Gives the model folders and files of each stage and language (REQ-006, REQ-077). |
| `downloader` | Downloads the model files from Hugging Face repositories at fixed revisions, or from URLs. Marks each completed download (REQ-077). |
| `agent_client` | The broker client and the session client of the Agent Broker. The current agent, the session of each agent and its current chat (REQ-140 to REQ-142, REQ-160). Commands and their delivery (REQ-027). The streams (QAS-004, QAS-007). |
| `cli` | The command-line mode (UI-04). A front end with text only. The entry point of the process gives it the configuration and the user. |
| `settings` | The configuration keys of voice_client: validators, keys that apply at once (section 8.4). Loads the default file of voice_client and the default files of a front end. |
| `pcm` | The audio type of the API: mono 16-bit PCM with its sample rate. |
| `config` | Reads the default values and the local values (YAML) and merges them. Writes changes only to the local file and keeps its comments. Checks the types and the validators. |
| `credentials` | Makes the one credential store of maya-auth of the process and preloads each configured secret at the start (section 8.5). Gives a secret by its name. |
| `logs` | Log lines with time, level, component and message. Each record is one line: a line break in a message is written as the two characters `\n`; a traceback keeps its lines. The log file gets all levels. One level for each component selects the lines that go out. Log file rotation. |
| `gitinfo` | Uptime, git commit and free memory for the status. The version for the start line. |

- The client library of the Agent Broker gives the TLS context, the event streams and the check of the messages. voice_client has no own code for them.
- The text after the guard goes to the agent. The voice client does not change the text. The command has the mode `voice`. The agent repairs the recognition errors, e.g. with the rule voice-mode of maya-agent-kit.
- All models of the voice client stay in memory from the start (REQ-006). Nothing is loaded on demand.
- The voice client removes no noise. The audio service gives only the speech parts of an utterance to its models.

Segmenter:

- SEGMENTER_PROVIDER (`silero`) selects the provider. The provider `silero` is the implementation below.
- A front end makes one segmenter for each speaker and gives it the audio of that speaker. The segmenter tells the front end when an utterance ends. The front end ends the utterance and gives it to the API.

Voice activity detection:

- Engine: Silero VAD (ONNX, onnxruntime, CPU). One model; one state for each speaker.
- Frames of VAD_FRAME (32 ms). A frame is speech if the probability is at least VAD_THRESHOLD (0.3).
- Silero ignores steady car noise. webrtcvad marked all car noise as speech (benchmark of 2026-10-27).

Speech output:

- Engine: Piper (ONNX, onnxruntime, CPU). Medium voices. Each voice of SENTENCE_VOICES is in memory; a voice that is only in VOICES is downloaded and not loaded (REQ-154). Each voice uses SPEECH_THREADS (4) threads of onnxruntime; the threads do not spin while they wait. More threads do not make the speech faster (measurement of 2026-12-08), and the other processes of the host keep their cores.
- One speech worker thread makes all speech, one part at a time. A part is the speech of a sentence, or of one span of a sentence with the method `split` (REQ-154).
- The channel `voice` cuts a text into sentences and gives the parts of each sentence to the speech worker, in order. A part enters the buffer only when it is complete. The channel starts the stream to the front end when the buffer holds at least PREBUFFER (1000 ms), or when all parts are made. The worker makes the next parts while the stream plays (REQ-034).
- The front end plays the parts of one output as one stream. The output lock stays with one output until the playback of its last part ends.
- A text of 26 s of mixed speech was made in 0.6 to 2.6 s with 2 to 4 cores (measurement of 2026-12-08, not on the target machine). Thus the speech worker stays far before the playback.
- The speech and the sounds are mono PCM with the sample rate of their source. The API gives the sample rate with each audio.

Session recording (REQ-155 to REQ-158):

- The front end starts a session when it joins the voice channel and ends it when it leaves (API "Session"). The command-line mode starts no session and records nothing.
- A session is the folder `sessions/<UTC yyyymmdd-HHMMSS>_<id>/` in the state folder (section 8.6). `recording` makes the folder at the first entry. Folders have the mode 0700, files 0600.
- The pipeline records each input: the audio of the utterance as `0001.wav`, `0002.wav`… (16 kHz mono PCM16, the audio of the transcription request), and a line in `transcript.jsonl`. A typed command has no audio. A failed transcription is an input with an empty text. An utterance that the segmenter drops as noise is a line `discarded` with its audio and no `raw_text`: it was not transcribed.
- The output channel `recording` writes a line for each output with a text: reply, notice, cue and message. It accepts no sound.
- Each line of `transcript.jsonl` is a JSON object: `time` (UTC, ISO 8601), `kind` (`input`, `discarded`, `reply`, `notice`, `cue` or `message`), `text`, `raw_text` (inputs from speech only), `models` (inputs from speech only: the text of each model of the audio service, by the configuration ID of the model), `language`, `audio` (inputs from speech only), `agent_session` (the session ID of the current agent) and `agent_chat` (the ID of the current chat of that session; `null` while the chat is not known).
- SESSION_RECORDING (true), SESSION_RETENTION (30 days) and SESSION_STORAGE_MAX (500 MB) are read at each use: a change applies at once.
- The cleanup runs at the start and then each SESSION_CLEANUP_INTERVAL (24 h). It deletes whole sessions, oldest first, and never the current session. A failure of the recording or of the cleanup is a WARNING; the command continues.

Parts in another language (REQ-154):

- The pipeline gives each sentence and the language of its output to `multilingual`, unless the MULTILINGUAL_METHOD of the language is `none`.
- `multilingual` gives each word a language. A word is in another language when its Zipf frequency there is at least FOREIGN_MARGIN (1.0) higher than in the language of the sentence. The frequencies come from `wordfreq`.
- An identifier is English: a word with `_`, `/` or `.` inside, a CamelCase word, or a word with letters and digits. A word that no language knows, a number and a word of one letter keep the language of the sentence.
- Neighbouring words of one other language make one part. The punctuation stays in the language of the sentence.
- A sentence with no part in another language is spoken as before.
- SENTENCE_VOICES of the sentence language gives the voice of each language. A change of VOICES or SENTENCE_VOICES applies after a restart.
- `split`: Piper speaks each part with the voice of its language. `engines` cuts the silence at the ends of each part to SPLIT_PAD (40 ms) and joins the parts at the sample rate of the voice of the sentence.
- `phonemes`: the voice of the part language makes the phonemes of the part with its espeak rules. The rules are those of the accent of that voice, e.g. `en-us`. This voice makes no sound. The voice of the sentence speaks the sentence, with the part as raw phonemes (`[[ ]]` of Piper). The voices of Piper share one phoneme set.

### 5.2 discord_bot

```mermaid
flowchart TD
    D["Discord"]
    subgraph DB["discord_bot"]
        BOT["bot<br/><i>gateway, channels, presence, watchdog, typed commands</i>"]
        CAP["capture"]
        AUD["audio"]
        MEN["menus"]
        LC["logchannel"]
        MAIN["__main__"]
    end
    VC["voice_client<br/><i>API, segmenter</i>"]

    D -->|audio| CAP
    CAP --> AUD --> BOT
    BOT -->|segmenter of each speaker, utterances, typed commands| VC
    VC -->|speech, sounds, replies, events| BOT
    BOT --> AUD
    AUD -->|audio| D
    D -->|command channel| MEN
    MEN -->|menu actions| VC
    LC -->|log channel| D
    MAIN --> BOT
```

| Component | Responsibility |
| --- | --- |
| `bot` | The Discord bot: the presence in the voice channel, the text channel, typed commands, reactions, the bot watchdog (QAS-008). Connects Discord to the API of voice_client. Ends an utterance (see below). |
| `capture` | Receives the audio of each speaker from Pycord. Plays the stream of each output into the voice channel: Pycord reads a frame of 20 ms each 20 ms; without audio, an open stream gives silence and counts the underrun. |
| `audio` | Converts 48 kHz stereo to 16 kHz mono with soxr. Converts the stream of parts of voice_client to 48 kHz stereo for the playback, with one resampler for each output. |
| `menus` | The command channel and its menus (UI-02). The change of agent (REQ-141). Each action calls the API of voice_client. |
| `logchannel` | Sends the log lines of the process and the `log` events of the agents to the log channel. The component of an agent line is the name of the agent. Merges similar lines. Drops the lowest level when too many lines wait (REQ-087). |
| `install_pycord` | Installs Pycord from the archive of the pinned commit, with a patch. |
| `settings` | The configuration keys of discord_bot: validators, keys that apply at once, the allowed users, the vault reference of the bot token (section 8.4). |
| `__main__` | Starts the process: loads the configuration and the secrets, checks DISCORD_USER, makes the voice client, runs the bot. With `cli`, starts the command-line mode of voice_client with the configuration and DISCORD_USER of the bot. |

End of an utterance:

- `bot` gives the audio of each speaker, as 16 kHz mono, to the segmenter of that speaker.
- `bot` ends the utterance when the segmenter finds its end, or when Discord sends no more frames of the speaker for SILENCE_TIMEOUT (2000 ms).
- Then `bot` plays sound 2 and gives the utterance to the API of voice_client.

## 6. Interfaces

### 6.1 Container interfaces

**Voice client: Agent Broker.** The voice client uses the client library of the Agent Broker (API of the Agent Broker, sections 6.1.1 and 6.1.3). HTTPS to BROKER_URL (`https://localhost:38443`), with the login of the Agent Broker (section 8.5). The voice client trusts the certificate of the Agent Broker (section 9.2). It uses:

| Part | Use |
| --- | --- |
| Broker client | Made with BROKER_URL and CLIENT_ID (`voice_code`). Reads the broker stream. Lists the agents (menus 1 and 6). Starts, stops and restarts the current agent (menus 2 to 4). Reads and sets the configuration of the current agent (menus 7 and 9). Creates a session of DISCORD_USER with a new chat, or returns a session client for a stored session ID. |
| Session client | Sends the commands with the mode (`voice` or `text`). Sets the instructions. Selects a new chat (menu 10). Gives the events of the session stream. Closes after a change of agent. |

Use of the Agent Broker:

- The log level menu sets the key `logging.levels.<component>` of each component of the current agent (REQ-064).

- The voice client uses the client library of the Agent Broker (API of the Agent Broker, section 6.1.3).
- One broker client with CLIENT_ID (`voice_code`). It reads the broker stream: the lifecycle and log events of the agents.
- AGENT (`claude`) gives the default agent. A numbered command in the command channel changes the current agent (REQ-141, UI-02). The state folder holds the current agent.
- The voice client names one user at the Agent Broker: DISCORD_USER (empty), the user of the Discord front end. discord_bot gives it to the API of voice_client (section 6.2.1). An empty value stops the start with an ERROR in the log (REQ-142). A value that is not a user ID of the Agent Broker stops the start too. The client library checks the user ID.
- The state folder holds one session ID for each agent.
- For the current agent, the voice client takes the stored session ID. If it has none, or the session is gone, it creates a session of DISCORD_USER with a new chat. It stores the new ID (REQ-142).
- A stored session of another user gives a WARNING in the log with both users. The voice client uses the session.
- The session is gone when the Agent Broker answers `404` for the session stream or for a command. After a `404` for a command, the voice client drops that command and says so (REQ-142).
- The command-line mode selects the agent, the user and the session with the same rules.
- Each session has one current chat. The chat holds the workspace, the model and the history. The voice client keeps the current chat in memory. It reads the chat from these sources:
  - the answer to a new session, and the answer to a new chat;
  - the answer to the instructions of a stored session; if the setting fails and the session is not gone, `GET /agents/{agent}/sessions/{id}`;
  - `GET /agents/{agent}/sessions/{id}` at each connect of the session stream: a connect gives no event `chat`;
    a newer chat from another source wins over this answer;
  - the event `chat`.
- The workspace of a new chat is WORKSPACE (`voice_code_workspace`), one value for each agent. Its folder is below the folder of DISCORD_USER at the agent (API of the Agent Broker, section 6.1.1). For the default value only, the voice client sends `force`.
- The model of a new chat is AGENT_MODEL (`default`), one value for each agent. With `default`, the voice client reads DEFAULT_MODEL of the agent from `GET /agents/{agent}/models` and sends it. The voice client stores no model.
- The voice client gives its instructions with a new session, and as a setting of a stored session when it opens it (REQ-159). The agent applies a setting only when it differs. SYSTEM_PROMPT and AGENT_KITS apply after a restart.
- The command "New chat" of the command channel makes a new chat the current chat of the current session (REQ-160). The new chat gets WORKSPACE and AGENT_MODEL of the agent. The session, its ID and its session client stay. The earlier chat stays at the agent.
- "New chat" with no open session opens the stored session first. If it must create a session, the new session has a new chat already. Then it makes no second chat.
- While a command runs, the Agent Broker answers the new chat with `409` `busy`. The command channel shows a line that tells it. Nothing changes. Another `409` gives the line "no new chat" with the error.
- A `404` for the session gives a new session with a new chat. If the stream reader made a new session already, the voice client uses that session.
- The event `chat` of the session stream gives the new current chat, e.g. after `/clear` of the agent. The voice client keeps it and writes its ID and its workspace to the log at INFO. The event gives no output. The `lifecycle` notices stay outputs (section 8.2).
- The voice client sends no effort and no tool policy. The defaults of the agent apply.
- One session client is open at a time. After a change of agent, the old session client stays until it expects no more events. Then it closes (section 7.6).
- A change to another session of the same agent is out of scope. A change to an earlier chat of the same agent is out of scope.

**Voice client: audio service.** HTTP, `POST /v1/audio/transcriptions` at AUDIO_SERVICE_URL (`http://127.0.0.1:38445`) (API of the audio service, section 6.1.1). Form fields:

| Field | Value |
| --- | --- |
| `file` | The utterance, WAV with 16 kHz mono PCM |
| `model` | TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) |
| `prompt` | VOCABULARY_PROMPT |
| `priority` | `true`, always |
| `audio_preprocessing` | `true`, always |
| `speakers` | `identify` only when the owner check is on (section 5.2); no field when it is off |
| `response_format` | `verbose_json`, always |

Use of the audio service:

- The audio service does the speech to text (API of the audio service, section 6.1.1). The voice client loads no speech recognition model.
- The transcriber sends `POST /v1/audio/transcriptions` to AUDIO_SERVICE_URL (`http://127.0.0.1:38445`). Section 6.1 gives the fields.
- TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) is the ID of a configuration or an alias of the audio service. The voice client sends it for each clip. It does not select the model by the length of the clip (REQ-023).
- Each request is a priority request. With `audio_preprocessing`, the workers of the audio service get only the speech parts of the clip.
- The voice client sends no language. The audio service detects the language of each clip (REQ-007).
- The voice client always asks for `verbose_json`. It uses the `text` of the result. It writes the detected language to the log at DEBUG.
- The voice client reads the field `transcriptions` of the result: the text of each model. For an utterance with less than AGREE_BELOW (1000 ms) of speech, by the count of its own segmenter, it compares the words of these texts (REQ-161). An audio service that gives no such field gives no check.
- The audio service is not reachable or answers with an error: the voice client speaks the message "error", drops the utterance and logs an ERROR (REQ-020).
- The audio service answers `429`: the voice client tries again until DELIVERY_TIMEOUT (30 s) ends. It waits the time of the header `Retry-After` before each try.

Owner check:

- OWNER_IDENTITY (empty) is the speaker identity of the owner in the results of the audio service.
- The owner check is on only if OWNER_IDENTITY is set and OWNER_FILTER_ENABLED (false) is true.
- Off: the voice client sends no `speakers` field and accepts the command of each speaker.
- On: the voice client sends `speakers=identify`. It accepts the command only if the `identity` of the speaker in the result is OWNER_IDENTITY.
- On, and the identity is another identity: the voice client drops the command with no spoken message and logs it at INFO.
- On, and `speakers_status` is `not_possible` or the identity is missing: the voice client rejects the command and says so (REQ-143).
- The check works only when the audio service gives speaker identities.
- The owner check comes before the guard (REQ-021). The guard does not get a command that the owner check drops or rejects.

**Voice client: Discord.**

| Interface | Description |
| --- | --- |
| Voice channel, audio in | Speech of the allowed users (UI-01). |
| Voice channel, audio out | Sounds, status cues, replies and spoken messages. |
| Text channel | Typed commands in; replies, notices and reactions out (UI-01). Needs the Message Content intent. |
| Text chat of the voice channel | Not used (REQ-139). |
| Command channel | Numbered commands in; answers and menus out (UI-02). |
| Log channel | Log lines out (UI-03). |

**Command channel: configuration.** The menus change the files of section 8.4 (REQ-101 to REQ-105).

When a change applies:

- A change by hand applies after a restart of the container.
- A change from a menu applies at once, except for the keys in the table below.
- The process keeps the start values of these keys until it restarts. The menus show when each change applies.

| Container | Keys that apply only after a restart |
| --- | --- |
| Voice client | All keys, except: `discord.text_channel_id`, `discord.command_channel_id`, `discord.allowed_user_ids`, `discord.typed_mode`, `guard.*`, `feedback.narration_first_s`, `feedback.narration_interval_s`, `feedback.status_cooldown_s`, `watchdog.*`, `logging.levels.*` |

- **MISSING:** when a change of each new key of the voice client applies ([#35](https://github.com/npstash/gustaw_voice_code/issues/35)).
- The voice client refuses a value that stops its next start, e.g. a model name that is not in `models`.

**gustaw_voice_code: command line.**

| Operation | Description |
| --- | --- |
| `run.sh cli` | Host: the command-line mode in a container of the image of the deploy folder: commands on standard input, events on standard output (UI-04). |
| `run.sh qas` | Host: the tests on the target machine in a container of the image of the deploy folder (QAS-001, QAS-002, QAS-014). The report goes to the state folder. Then the bot flow tests of discord_bot (mark `voice`) in a second container of the image. |
| `run.sh download` | Host: only the model download (REQ-077), in a container of the image of the deploy folder. |
| `run.sh test` | Installs the test dependencies in a venv and runs the tests. CI uses it. |

**voice_client and discord_bot: tests.** `run.sh test` of each component runs its tests.

**gustaw_voice_code: release and deploy.** A tag `gustaw_voice_code-vX.Y.Z` builds the image and the deploy bundle (section 9.4). `deploy.sh` of the folder of gustaw_voice_code in the deployment project deploys a release (section 7.4).

### 6.2 Component interfaces

#### 6.2.1 API of voice_client

The API of voice_client is the only entry of a front end. It has no Discord dependency. The implementation selects the names of the operations. The API has these functions:

| Function | Description |
| --- | --- |
| Start and stop | Loads the models, opens the agent client and the streams. Stops them. |
| Segmenter | Makes a segmenter for a speaker (section 5.1). The front end gives it 16 kHz mono PCM. |
| Utterance | Takes a finished utterance of a speaker as 16 kHz mono PCM. Runs the transcriber, the owner check and the guard, and sends the command with the mode `voice` (section 7.1). |
| Typed command | Takes a text and its mode. Sends it as a command (section 7.2). Gives the delivery events of the command: waiting, accepted, failed. |
| User | The front end gives its user at the Agent Broker when it makes the voice client. discord_bot gives DISCORD_USER. |
| Agents | Lists the agents. Gives the current agent. Changes the current agent (section 7.6). Makes a new chat the current chat of the session of the current agent (REQ-160). |
| Agent control | Starts, stops and restarts the current agent. Reads and sets the configuration and the log levels of the current agent (section 7.5). |
| Configuration | Reads and sets the keys of voice_client (section 8.4). |
| Status | The status lines of the voice client. |
| Sounds | The PCM of sounds 1, 2 and 3. |
| Output callbacks | The speech and the sounds to play: one stream of mono PCM parts for each output, each part with its sample rate. The state: Listening, Working or Speaking. The `status` and `log` events of the agents. The log lines of the process. |
| Output channels | The front end gives its own output channels, e.g. the text channel. The voice client adds the channel `voice`: the speech and the sounds, and the channel `recording` (section 5.1). |
| Session | Starts and ends a recorded session (REQ-155). The front end calls it when it joins and leaves the voice channel. |

- The front end plays the audio of the output callbacks. It converts the audio to its own format.
- The API gives one output at a time, as a stream of parts. The front end plays the parts without pauses. When the next part is not there yet, it plays silence until the part comes. It reports the end of the playback when the stream ends and its last part was played.

**Output channels.** An output is one item for the user. Its kind is `reply`, `notice`, `message` (a message of the voice client, section 8.3), `cue` (a status cue), `sound` or `input` (a spoken command of the user as text). An output channel has an ID, a default gap, and the kinds that it accepts. The voice client gives each output to each channel that accepts it.

- Each channel delivers one output at a time, in the order of the outputs.
- A channel starts an output no earlier than its gap after the end of its last output. The gap is the key `outputs.<ID>.gap_s` (section 8.4), or the default gap of the channel.
- The channel `voice` accepts each kind but `input`. The text channel of discord_bot (ID `text`) accepts only `reply`, `notice` and `input`; it writes an `input` as a quote block. The channel `recording` accepts each kind with a text but `input`: the pipeline records each input itself, with its audio.
- A channel that fails writes a WARNING to the log. The other channels continue.

#### 6.2.2 Internal interfaces

| Component | Interface | Used by |
| --- | --- | --- |
| `settings` | Load the default and local configuration; keys that apply at restart; resolve a path | `__main__`, `cli` |
| `config` | Configuration file: get, set, items, save; validators | `settings`, API |
| `credentials` | The typed section `credentials`; the one credential store of the process with its preload | `__main__`, `cli` |
| `logs` | Logger of a component; set and read levels; setup; handlers | all |
| `gitinfo` | Uptime, git commit, version, free memory | API |
| `segmenter` | Feed audio, check time; returns an utterance | front end, through the API |
| `transcriber` | Utterance in; text and the detected language out; on request, the speaker identity | pipeline |
| owner check | Accept or reject a transcription result | pipeline |
| `engines` | Voices and voice activity detection; speech of a sentence with parts in other languages | `feedback`, `segmenter` |
| `multilingual` | Sentence and its language in; parts with their languages out | pipeline |
| `guard` | Apply the guard phrase to a text | pipeline |
| `feedback` | Say a text as a stream of parts or a message key; a sound; status cues | pipeline |
| `sounds` | PCM of sounds 1, 2 and 3 | API, `feedback` |
| `recording` | Start and end a session; record an input or an output; delete old sessions | pipeline, API |
| `plan` | Model names and files of each language | API, `downloader` |
| `agent_client` | Current agent, change of agent, session of the current agent and its current chat, new chat, send a command, wait for a state, configuration of an agent; event callback | pipeline, API, `cli` |
| `downloader` | Fetch the model files | API |
| `capture` | Audio sink and audio source for Pycord | `bot` |
| `audio` | Downmix, resample, conversion for Discord | `capture`, `bot` |
| `menus` | Handle a text of the command channel | `bot` |
| `logchannel` | Log handler that sends batches to a channel | `bot` |
| `bot` | Run the bot | `__main__` |
| `cli` | Command-line entry point | `run.sh cli` |
| `install_pycord` | Install the pinned Pycord archive | image build |

## 7. Key flows

### 7.1 Spoken command

```mermaid
sequenceDiagram
    actor U as Owner
    participant D as Discord
    participant DB as discord_bot
    participant VC as voice_client
    participant AS as Audio service
    participant AB as Agent Broker
    U->>D: speaks
    D->>DB: audio packets
    DB->>DB: 16 kHz mono, segmenter of voice_client, end of the utterance
    DB->>D: sound 2
    DB->>VC: utterance (16 kHz mono PCM)
    VC->>AS: POST /v1/audio/transcriptions (WAV, TRANSCRIPTION_MODEL, priority, audio_preprocessing, prompt)
    AS-->>VC: result (text, language, and speakers if the owner check is on)
    VC->>VC: owner check, guard
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode voice)
    AB-->>VC: 202 accepted
    VC->>DB: sound 3
    DB->>D: sound 3
    loop while the agent works
        AB-->>VC: SSE status
        VC->>DB: status cue after NARRATION_FIRST, then every NARRATION_INTERVAL
        DB->>D: status cue
    end
    AB-->>VC: SSE reply
    VC->>DB: speech of the reply (mono PCM, sample rate), text of the reply
    DB->>D: speech as 48 kHz stereo, text of the reply
    VC->>DB: sound 1 (listening)
    DB->>D: sound 1
```

### 7.2 Typed command

```mermaid
sequenceDiagram
    actor U as Owner
    participant D as Discord
    participant VC as Voice client
    participant AB as Agent Broker
    U->>D: types a message in the text channel
    D->>VC: message
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode TYPED_MODE)
    opt the session is busy
        AB-->>VC: 409 busy, or state working
        VC->>D: reaction ⏳, the command waits in the queue, no time limit
        AB-->>VC: state idle
        VC->>D: remove ⏳
        VC->>AB: POST .../commands (the same ID)
    end
    loop other reason, up to DELIVERY_TIMEOUT
        AB-->>VC: no connection, 503 agent_unavailable, or state stopped
        VC->>D: every DELIVERY_NOTICE_INTERVAL: spoken reason, "please wait, retrying"
        VC->>AB: POST .../commands (the same ID)
    end
    alt accepted
        AB-->>VC: 202 accepted
        VC->>D: reaction 👍
        AB-->>VC: SSE reply
        VC->>D: reply as text, and as speech in the voice channel
    else DELIVERY_TIMEOUT ends
        VC->>D: spoken reason, "command delivery failed", no reaction
    end
```

- `503` `agent_unavailable` of the Agent Broker is the reason "unreachable" (REQ-027). The voice client waits and tries again.

### 7.3 Reconnect and reply replay

```mermaid
sequenceDiagram
    participant VC as Voice client
    participant AB as Agent Broker
    VC-xAB: session stream breaks, or no data for HEARTBEAT_TIMEOUT
    VC->>VC: speak "unreachable" one time, if no command is in delivery
    loop until the stream works
        VC->>AB: GET /agents/{agent}/sessions/{id}/events
    end
    AB-->>VC: state
    opt last reply not older than REPLY_REPLAY and no stream got it
        AB-->>VC: reply
    end
```

- HEARTBEAT_TIMEOUT (45 s) is defined in the API of the Agent Broker, section 12.
- The session client of the client library tries again every RECONNECT_INTERVAL (5 s). The API of the Agent Broker, section 12, defines it.

### 7.4 Update of the code

```mermaid
flowchart TD
    A["Owner runs deploy.sh of the deployment project"] --> B["deploy-release.sh: download the deploy bundle of IMAGE_VERSION, check SHA256SUMS"]
    B --> C["prepare.sh of the bundle: host folders, deploy folder, .env, grants files"]
    C --> S["sync-config.sh: configuration files of the host"]
    S --> D["Start the container<br/>docker compose up -d"]
    E["A container ends"] --> F["Docker starts it again<br/>restart policy unless-stopped, same image"]
```

- Only `deploy.sh` changes the code of the container. A restart of the container does not update the code.
- `docker compose up -d` pulls the image of the release from the registry.
- The Compose file defines the container gustaw_voice_code (section 9.4). Each other project has its own Compose file.

### 7.5 Server configuration change

```mermaid
sequenceDiagram
    actor U as Owner
    participant VC as Voice client
    participant AB as Agent Broker
    U->>VC: 9 (server configuration)
    VC->>AB: GET /agents/{agent}/config
    AB-->>VC: ConfigValues
    VC-->>U: numbered parameters
    U->>VC: [number] [value]
    VC->>AB: PUT /agents/{agent}/config/{key}
    AB-->>VC: ConfigSetResult
    VC-->>U: answer
```

- `{agent}` is the current agent. The server log levels of menu 7 also act on the current agent (REQ-064).

### 7.6 Change of agent

```mermaid
sequenceDiagram
    actor U as Owner
    participant VC as Voice client
    participant AB as Agent Broker
    U->>VC: 6 (agent) in the command channel
    VC->>AB: GET /agents
    AB-->>VC: AgentList
    VC-->>U: numbered agents
    U->>VC: [number] [name]
    VC->>VC: make the new agent the current agent, store it in the state folder
    VC->>VC: take the stored session ID of the new agent
    opt no stored session ID, or the session is gone
        opt AGENT_MODEL of the agent is default
            VC->>AB: GET /agents/{agent}/models
            AB-->>VC: ModelList with DEFAULT_MODEL
        end
        VC->>AB: POST /agents/{agent}/sessions (client CLIENT_ID, user DISCORD_USER, new chat: workspace WORKSPACE, model, force only for the default)
        AB-->>VC: 201 Session with its current chat
        VC->>VC: store the new session ID for the agent
    end
    VC->>AB: new session client: GET /agents/{agent}/sessions/{id}/events
    AB-->>VC: state
    VC->>VC: the old session client stays until it expects no more events, then closes
```

- At start, the voice client takes the session of the current agent with the same steps (REQ-142).
- The `menus` component of discord_bot handles the command (UI-02) and calls the API of voice_client. An unknown name gives an error line and no change.
- The session is gone when the Agent Broker answers `404` for the session stream or for a command.

## 8. Data model

### 8.1 State of the voice client

| Item | Where | Content |
| --- | --- | --- |
| Bot state | memory | Listening, Working or Speaking |
| Latest status | memory | The last `status` event |
| Loaded models | memory | The Piper voices of SENTENCE_VOICES, the word frequencies of each language, the Silero model |
| Log buffer | memory | Up to LOG_BUFFER_LINES (500) lines that wait for the log channel, and the counts of the dropped lines |
| Current agent | state file | The name of the current agent |
| Session IDs | state file | One session ID for each agent |
| Current chat | memory | The current chat of the session of the current agent: its ID, workspace and model |
| Session clients | memory | The session client of the current agent; for a short time after a change of agent, also the old one |

The state file is the JSON file `state/agents.json` in the state folder (section 8.6): the current agent (`agent`, null for AGENT) and the session ID of each agent (`sessions`).

### 8.2 Message schemas

The Agent Broker owns the message schema: `messages.schema.json` (API of the Agent Broker, section 8.2). Voice Code keeps no copy. The client library of the Agent Broker reads the file from its installed package. A message that does not agree with its schema is an error.

Notice kinds of the session stream that the voice client handles:

| Kind | Meaning |
| --- | --- |
| `lifecycle` | The session started, was resumed, is new, stopped, crashed, or was interrupted. |
| `command_failed` | A command ended with an error result. `text` holds the error text of the agent. |
| `command_dropped` | The agent dropped the open command. |
| `background_result` | The result of a turn that the agent started itself while no command was open, e.g. after a background task. It has no `command_id`. |

Each notice has the `language` that the Agent Broker gives. A notice of the current session goes to each output channel that accepts notices.

The event `chat` of the session stream gives the new current chat of the session (section 6.1). It goes to no output channel.

### 8.3 Spoken messages

| Key | English | Polish |
| --- | --- | --- |
| `incomplete` | The input was incomplete. Say it again. | Polecenie było niepełne. Powtórz je. |
| `no_command` | I did not get a command. | Nie rozpoznałem polecenia. |
| `unreachable` | Server not reachable. | Serwer jest niedostępny. |
| `stopped` | The agent is stopped. | Agent jest zatrzymany. |
| `busy` | The agent is busy. | Agent jest zajęty. |
| `refused` | The server refused the command. | Serwer odrzucił polecenie. |
| `retrying` | Please wait, retrying. | Proszę czekać, ponawiam. |
| `delivery_failed` | Command delivery failed. | Nie udało się dostarczyć polecenia. |
| `session_gone` | The session was gone. Say the command again. | Sesji już nie było. Powtórz polecenie. |
| `empty_reply` | The agent gave no answer. | Agent nie dał odpowiedzi. |
| `error` | Error. | Błąd. |
| `too_short` | Cannot understand, utterance too short. | Nie rozumiem, wypowiedź za krótka. |

The implementation adds the key and the texts of the message for a command that the owner check rejects (REQ-143, [#16](https://github.com/npstash/gustaw_voice_code/issues/16)).

### 8.4 Configuration files

Each component has a committed default file with its own sections. The host has one local file for both (REQ-101):

- The default values: `config/config.yaml` of each component, committed, in the image. Each section belongs to one component.
- The local values: `local.yaml` in the configuration folder `${HOST_CONFIG_HOME}/gustaw_voice_code/` of the process user, on the host (section 8.6). It holds only the keys that differ from the defaults, for both components. The menus and `PUT /config/{key}` write only this file (REQ-103). The owner can edit it by hand.

At start, the process merges the default files of both components. The local values replace the defaults of the same keys. A local key that no default file has gets a WARNING and is not used (REQ-105). A relative path starts at the folder of the component. The files hold no secrets. The default files name no vault and no system of the vault. The local file of the host names the vault and the system of each secret. The committed default files `config/config.yaml` of each component are the reference.

| Section | Component | Content |
| --- | --- | --- |
| `discord` | discord_bot | Guild ID; IDs of the voice, text, log and command channels; ALLOWED_USERS (the owner), TYPED_MODE (`text`), DISCORD_USER (empty); the system and the environment variable of the Discord bot token |
| `watchdog` | discord_bot | HEARTBEAT (60 s), VOICE_REJOIN (10 s) |
| `segmenter` | voice_client | VAD_THRESHOLD (0.3), SILENCE_TIMEOUT (2000 ms), POST_SPEECH_AUDIO (150 ms), MIN_UTTERANCE (250 ms), MAX_UTTERANCE (90000 ms). discord_bot reads SILENCE_TIMEOUT through the API for the end of the Discord frames. |
| `guard` | voice_client | GUARD_ENABLED (false), GUARD_PHRASE (`do it`) |
| `language` | voice_client | SUPPORTED_LANGUAGES (`en`, `pl`), DEFAULT_LANGUAGE (`en`) |
| `transcription` | voice_client | AUDIO_SERVICE_URL (`http://127.0.0.1:38445`), TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`), VOCABULARY_PROMPT, AGREE_BELOW (1000 ms) |
| `vad` | voice_client | The Silero model |
| `feedback` | voice_client | VOICES of each language, SPEECH_THREADS (4), MULTILINGUAL_METHOD and SENTENCE_VOICES of each sentence language, NARRATION_FIRST (3 s), NARRATION_INTERVAL (15 s), STATUS_COOLDOWN (10 s) |
| `outputs` | voice_client | OUTPUT_GAP of each output channel, by channel ID: `voice` (1 s), `text` (0 s) |
| `debug` | voice_client | Options for debugging: SESSION_RECORDING (true), SESSION_RETENTION (30 days), SESSION_STORAGE_MAX (500 MB) |
| `logging` | voice_client | The level of each component of both components: LOG_LEVEL (INFO). It selects the lines that go to the log channel. |
| `models` | voice_client | Each model: a Hugging Face repository with a fixed revision and an optional list of its files, or a list of file URLs with SHA-256 |
| `credentials` | voice_client | VAULT, CREDENTIALS_SOCKET, and the system, the key and the environment variable of each secret of voice_client. The local file gives VAULT, CREDENTIALS_SOCKET and the systems. |
| `server` | voice_client | BROKER_URL (`https://localhost:38443`), the certificate of the Agent Broker, the reconnect interval, CLIENT_ID (`voice_code`) |
| `agents` | voice_client | AGENT (`claude`), WORKSPACE (`voice_code_workspace`), AGENT_MODEL (`default`), and a mapping of agent names to the workspace or the model of an agent that differs; SYSTEM_PROMPT and AGENT_KITS |
| The implementation selects it | voice_client | SEGMENTER_PROVIDER (`silero`), OWNER_IDENTITY (empty), OWNER_FILTER_ENABLED (false) |

### 8.5 Secrets

The process gets its secrets from the credential store of maya-auth. Each process has one store and one preload:

- At the start, the process makes the store with `CredentialStoreFactory.default` and CREDENTIALS_SOCKET.
- The preload reads each secret of `credentials.secrets` one time, by VAULT, the system and the key. discord_bot adds the Discord bot token.
- The store asks its sources in this order: the credential daemon at CREDENTIALS_SOCKET, the vault, the environment variable of the secret or the file of `<variable>_FILE`.
- A missing secret stops the start. The error goes to the log.
- Later reads give the preloaded value. Each caller calls `get_secret` of the store with VAULT and the system and the key of a typed secret reference.

| Secret | Vault key | Environment variable | Used by |
| --- | --- | --- | --- |
| Discord bot token | `token` | `GUSTAW_VOICE_CODE_DISCORD_BOT_TOKEN` | discord_bot |
| Login of the Agent Broker | `username`, `password` | `GUSTAW_VOICE_CODE_BROKER_USERNAME`, `GUSTAW_VOICE_CODE_BROKER_PASSWORD` | voice_client |
| Hugging Face token | `token` | `GUSTAW_VOICE_CODE_HF_TOKEN` | `downloader` of voice_client |

- The vault holds only the secrets of gustaw_voice_code. It shares no system with another service. The login of the Agent Broker is a copy of the login in the vault of the Agent Broker.
- The project names no vault and no system. The local file of the host gives them (section 8.4).
- `maya-auth-vaultkeeper-daemon-grants.override.yaml` of the deployment project grants the vault to the container.
- The container has no vault and no vault tool.

### 8.6 Local files

The process keeps its files in the XDG folders of the process user, below the app folder `gustaw_voice_code`. The files stay when the image or the container changes.

| File | Folder on the host | Content |
| --- | --- | --- |
| `local.yaml` | `${HOST_CONFIG_HOME}/gustaw_voice_code/` | The local configuration values (section 8.4) |
| `gustaw_voice_code.env` | `${HOST_CONFIG_HOME}/gustaw_voice_code/` | Optional. The secrets that the credential daemon does not give (section 8.5) |
| The certificate of the Agent Broker | `${HOST_CONFIG_HOME}/gustaw_voice_code/` | The file of `server.ca_file`. The deployment project of the host gives it. |
| `logs/` | `${HOST_STATE_HOME}/gustaw_voice_code/` | Log files with all levels (LOG_FILE_SIZE (5 MB), LOG_FILE_COUNT (5 files)) |
| `state/agents.json` | `${HOST_STATE_HOME}/gustaw_voice_code/` | JSON: the current agent and the session ID of each agent (section 8.1) |
| `sessions/` | `${HOST_STATE_HOME}/gustaw_voice_code/` | The recorded voice sessions, one folder for each session (section 5.1, REQ-155) |
| `models/` | `${HOST_CACHE_HOME}/gustaw_voice_code/` | The model files of the downloader, one folder for each model |

## 9. Deployment

- The deployment follows the rule docker-deployment of the workspace. The service name is `gustaw_voice_code`.
- The deployment project of the host keeps the host files: `local.yaml`, the certificate of the Agent Broker, `compose.override.yaml`, the grants override and `deploy.sh`. It records the changes to the OS of the target machine.
- `local.yaml` of each host gives `server.ca_file` (the certificate of the Agent Broker in the configuration folder), `discord.user` (DISCORD_USER), `credentials.vault`, `credentials.socket` and the system of each secret (section 8.5).
- In the Discord Developer Portal, turn on the Message Content intent of the bot.
- The bot needs these permissions in the Discord server: View Channels, Send Messages, Add Reactions, Read Message History, Connect and Speak. If the channels are private, give the bot access to them.
- At the first start, the voice client downloads its models into the cache folder: the Piper voices and the Silero model.
- Restart bot in the command channel ends the process with the exit code 3. Docker starts it again.

Commands on the host, in the container of the deploy folder (`components/discord_bot/run.sh`):

| Command | Use |
| --- | --- |
| `run.sh cli` | The command-line mode, without Discord and without audio (UI-04) |
| `run.sh qas` | The tests on the target machine (QAS-001, QAS-002, QAS-014) and the bot flow tests |
| `run.sh download` | Only the model download |

### 9.1 Target machine

```mermaid
flowchart TD
    subgraph N["Target host — Ubuntu Server 26.04 LTS"]
        DP["deploy.sh<br/><i>deployment project, run by the owner</i>"]
        subgraph CL["deploy bundle of a release"]
            UP["prepare.sh, compose.yaml"]
        end
        subgraph DK["Docker, host network, restart policy unless-stopped"]
            VC["gustaw_voice_code container"]
            AB["Agent Broker container<br/><i>other project</i>"]
            AS["Audio service container<br/><i>other project</i>"]
        end
        K["Credential daemon<br/><i>host daemon of maya-auth</i>"]
        DP -->|deploy-release.sh, sync-config.sh, up| UP
        UP -->|deploy folder, image from the registry| VC
        VC -->|HTTPS| AB
        VC -->|HTTP| AS
        VC -->|secrets, Unix socket| K
    end
```

| Item | Value |
| --- | --- |
| Model | ASUS NUC 15 Pro+ |
| CPU | Intel Core Ultra 5 225H, 14 cores (4 P, 8 E, 2 LP E), AVX2, AVX-VNNI |
| GPU | Intel Arc 130T (integrated, 7 Xe cores). It uses the main memory: no own memory. |
| NPU | Intel AI Boost (NPU 3720). |
| Memory | 32 GB (30 GB usable) |
| OS | Ubuntu Server 26.04.1 LTS, kernel 7.0 |
| Host software | Docker Engine with Compose, the vaultkeeper daemon of maya-auth. The NAS of the machine is not part of the system. |

### 9.2 Processes and network

- `compose.yaml` of gustaw_voice_code defines the container `gustaw_voice_code` with the restart policy `unless-stopped`. Docker starts it again after an end and at boot, unless the owner stopped it. The compose file has `image:` and no `build:`. It holds no value of a host.
- The image holds the code. A restart of the container does not update the code (section 7.4).
- The container uses the network of the host. It has no GPU device.
- The voice client connects to the Agent Broker at BROKER_URL (`https://localhost:38443`). It connects to the audio service at AUDIO_SERVICE_URL (`http://127.0.0.1:38445`). The firewall of the host is off.
- The container runs as the service user `gustaw`: `SERVICE_USER` of `config/service.env` in the folder of gustaw_voice_code in the deployment project. Without it, the container runs as the user of `prepare.sh`. The process never runs as root.
- The container has a read-only rootfs and `no-new-privileges`. The credential daemon refuses a caller without them. HOME is the `tmpfs` `/home/gustaw_voice_code` of the process user. `/tmp` is a `tmpfs` of the process user too.
- The voice client trusts the certificate of the Agent Broker from `server.ca_file` of the local configuration. It checks the certificate and the host name.
- Connections to public services (Discord, Hugging Face) use the certificate check of the OS through `truststore`.
- A future phone app is a client of the Agent Broker.

| Mount (host → container) | Access |
| --- | --- |
| `${HOST_CONFIG_HOME}/gustaw_voice_code/` → `/home/gustaw_voice_code/.config/voice_code/` | Read-write: the menus write `local.yaml` |
| `${HOST_STATE_HOME}/gustaw_voice_code/` → `/home/gustaw_voice_code/.local/state/voice_code/` | Read-write |
| `${HOST_CACHE_HOME}/gustaw_voice_code/` → `/home/gustaw_voice_code/.cache/voice_code/` | Read-write |
| `/run/gustaw` → `/run/gustaw` | Read-only. `compose.override.yaml` of the host adds it. |

The host folders are the XDG folders of the process user. The secrets that the credential daemon does not give come from `gustaw_voice_code.env` of the configuration folder (`env_file`, optional, mode 640).

### 9.3 Dependencies

| Dependency | Container | Use |
| --- | --- | --- |
| `py-cord` (archive of pull request 3159) | Voice client | Discord and DAVE voice receive. Needs `davey`, `PyNaCl` and `libopus0`. `install_pycord.py` installs it. |
| `davey` | Voice client | DAVE encryption |
| `piper-tts` (with `onnxruntime`) | Voice client | Speech |
| `wordfreq` | Voice client | Word frequencies of each language: the parts in another language (REQ-154) |
| `onnxruntime` | Voice client | Silero VAD |
| `soxr`, `numpy` | Voice client | Resampling |
| `gustaw-agent-broker-client` | Voice client | Broker client and session client, and the message schema as package data. A release wheel, pinned by URL. |
| `maya-auth` | Voice client | The credential store. A release wheel, pinned by URL. |
| Credential daemon (maya-auth) | Voice client | Secrets, through CREDENTIALS_SOCKET |
| `aiohttp` | Voice client | HTTP client and server, SSE |
| `ruamel.yaml` | Voice client | Configuration |
| `jsonschema` | Voice client | Check of the messages |
| `truststore` | Voice client | Certificate check of the OS |
| `pytest` | Voice client | Tests |
| Ubuntu packages | Voice client | `python3`, `python3-venv`, `ca-certificates`, `git`, `libopus0`. No Intel GPU runtime. |
| Docker Engine, Compose | Host | Container |

- The archive of Pycord has no git data, and its package list does not include three voice packages. `install_pycord.py` gives the version and adds the packages.
- The voice client has two requirement files. `requirements.txt` holds the server layer and the command-line mode. `requirements-audio.txt` holds Discord and the model libraries. The test path installs only `requirements.txt` and `requirements-dev.txt`.

### 9.4 Images

- A tag `gustaw_voice_code-vX.Y.Z` starts the release workflow. The tests of both components run first. The tag version must equal the version of `components/discord_bot/pyproject.toml`.
- The workflow builds the image `ghcr.io/npstash/gustaw_voice_code:X.Y.Z` from the files of the tag and pushes it also as `latest`. The package is public.
- The release has the deploy bundle `gustaw_voice_code-deploy-X.Y.Z.tar.gz` and `SHA256SUMS`. The bundle has `compose.yaml` with the image of the version, `prepare.sh` and the grants files of the project, if they exist.
- The build context is the repository. The image holds no secret, no vault and no file of another repository. The other projects come as release wheels, pinned by URL.
- The code is in `/opt/gustaw_voice_code` of the image.
- The `Dockerfile` names the base image `ubuntu:26.04` by tag in `BASE_IMAGE`. The workflow pulls the tag and builds from its digest. Each build upgrades the apt packages from the live Ubuntu archive. Python 3.14 of Ubuntu; a venv with the pinned requirements.
- `prepare.sh` makes the host folders and the deploy folder `${HOME}/containers/gustaw_voice_code/` with `compose.yaml` and `.env`. It copies the grants files into the deploy folder.

## 10. Architecture decisions

The full reasons are in the ADRs and the [ADL](ADL.md).

- [ADR-20261003-server_client_split](adr/ADR-20261003-server_client_split.md): Split the system into a Claude server and a voice client.
- [ADR-20261027-move_to_nuc15](adr/ADR-20261027-move_to_nuc15.md): Move Voice Code to nuc15, Ubuntu and Docker, with new speech models.
- [ADR-20261115-service_split](adr/ADR-20261115-service_split.md): Use an agent broker and an audio service; move the Claude server to its own project.
- [ADR-20261214-session_chat_user](adr/ADR-20261214-session_chat_user.md): The voice client names a user; a session has a current chat; New chat keeps the session.

## 11. Open issues

The open issues are in the [GitHub issues](https://github.com/npstash/gustaw_voice_code/issues) of the repository.

## 12. Default values

| Name | Default | Unit | Configuration key | Meaning |
| --- | --- | --- | --- | --- |
| SEGMENTER_PROVIDER | `silero` | — | client; the implementation selects it | Segmenter provider |
| AUDIO_SERVICE_URL | `http://127.0.0.1:38445` | — | client `transcription.service_url` | Address of the audio service |
| OWNER_IDENTITY | empty | — | client; the implementation selects it | Speaker identity of the owner in the results of the audio service; empty means no check |
| OWNER_FILTER_ENABLED | false | — | client; the implementation selects it | Owner check on or off; on needs OWNER_IDENTITY too |
| AGENT | `claude` | — | client `agents.default` | Default agent |
| CLIENT_ID | `voice_code` | — | client `server.client_id` | Client ID at the Agent Broker |
| DISCORD_USER | empty | — | client `discord.user` | The user of the Discord front end at the Agent Broker: a user ID of the Agent Broker (API of the Agent Broker, section 6.1.1). The local configuration of the host gives it. Empty stops the start |
| WORKSPACE | `voice_code_workspace` | — | client `agents.workspace`; for one agent `agents.workspaces` | Workspace of a new chat, for each agent |
| AGENT_MODEL | `default` | — | client `agents.model`; for one agent `agents.models` | Model of a new chat, for each agent; `default` means the DEFAULT_MODEL of the agent |
| SYSTEM_PROMPT | `Commands marked [Voice mode] were spoken and transcribed by speech recognition. They can contain recognition errors. The reply will be spoken.` | — | client `agents.system_prompt` | Fixed part of the instructions of a session |
| AGENT_KITS | `https://github.com/npstash/maya-agent-kit` | — | client `agents.kits` | Agent kits: git URLs of repositories with an `AGENTS.md`; the instructions tell the agent to clone each one and to read its rules |
| BROKER_URL | `https://localhost:38443` | — | client `server.url` | Address of the Agent Broker |
| CREDENTIALS_SOCKET | empty | — | client `credentials.socket` | The socket of the credential daemon, e.g. `/run/gustaw/maya-auth-vaultkeeper-daemon.sock`. Empty: no credential daemon |
| VAD_FRAME | 32 | ms | — | Frame length of Silero VAD at 16 kHz (512 samples) |
| VAD_THRESHOLD | 0.3 | — | client `segmenter.vad_threshold` | Minimum speech probability of a speech frame: 0.1 to 0.9 |
| FOREIGN_MARGIN | 1.0 | Zipf | — | Minimum difference of the word frequency that puts a word into another language (REQ-154) |
| SESSION_CLEANUP_INTERVAL | 24 | h | — | Interval of the deletion of old recorded sessions |
| SPLIT_PAD | 40 | ms | — | Silence kept at each end of a part of the method `split` |
| SPEECH_THREADS | 4 | threads | client `feedback.speech_threads` | Threads of onnxruntime for each Piper voice; applies after Restart bot |
| EXTRA_APT_PACKAGES | (none) | — | host `.env` file: `EXTRA_APT_PACKAGES` | More Ubuntu packages for the server image |
