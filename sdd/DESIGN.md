# Design — Voice Code

The full view of the architecture. This is the source of truth for the intended architecture. For the reasons, see the ADRs and the [ADL](ADL.md). The structure follows the C4 model, levels 1 to 3.

Diagrams are Mermaid `flowchart` with C4 conventions. Values are uppercase names. Their defaults are in [Default values](#12-default-values), in [SRS.md](SRS.md#default-values), in [QAS.md](QAS.md#default-values), or in the design of the project that defines them.

Voice Code uses services of other projects and one external server, only through their APIs. Each of them can be replaced:

- Agent Broker (the design of the project gustaw_agent_broker): one API for several agents, and the message schema. Voice Code does not call an agent directly.
- Audio service (the design of the project gustaw_audio_service): speech to text.
- LiveKit server: the WebRTC server of the rooms of the app. The deployment project of the target host holds it.

The Android app is the project gustaw_voice_code_android. It uses the login endpoint and the room protocol of livekit_bot (section 6.1).

## 1. Overview

Voice Code lets the owner speak to a coding agent while driving and hear the result. The project is gustaw_voice_code in the group gustaw. Two front ends give the voice and the text of their users to the voice client (voice_client). A Discord bot (discord_bot) serves the Discord voice channel. livekit_bot serves the Android app through a LiveKit room. The voice client sends each utterance to the audio service for the speech to text. It sends the text to an agent through the Agent Broker, and makes the speech of the reply. Each front end opens a conversation for each of its users. The voice client has an API with no dependency on a front end.

## 2. Architectural drivers

- Functional requirements: [SRS.md](SRS.md). Main features: audio input and output (1), text interaction (2), lifecycle (3), administration (4), AI agent (5), conversations and front ends (6).
- Quality attributes: [QAS.md](QAS.md). Main drivers:
  - time from speech to command (QAS-001), time from reply to speech (QAS-002), push of agent events (QAS-003);
  - recovery (QAS-004, QAS-007, QAS-008, QAS-017), security (QAS-010, QAS-011);
  - silence detection in a car (QAS-014), separation of the conversations (QAS-015), history (QAS-018).
- Constraints:
  - All components are free. Discord is the only remote service of Voice Code for the conversation. The clients of the LiveKit rooms use public STUN servers. GitHub and Hugging Face are used only for git and for model downloads.
  - The target platform is Ubuntu Server 26.04 LTS. Each process container runs in a Docker container (section 9). Python 3.14 in the images; 3.12 or later for the tests.
  - The voice client uses the agents only through the Agent Broker.
  - pip installs the Python dependencies. The image adds the system packages (section 9.3).
  - The media path of the rooms is UDP only. ICE over TCP fails with the Android SDK of LiveKit 2.32.0.

## 3. System context (C4 level 1)

System boundary: the voice client and its front ends are inside the system. These are outside: the app, the LiveKit server and Caddy; the Agent Broker and the audio service; the credential daemon, the vault of the project and Docker.

```mermaid
flowchart TD
    O["Owner<br/><i>person, Discord app on the phone</i>"]
    AU["App user<br/><i>person, Android app</i>"]
    APP["Android app<br/><i>external system, project gustaw_voice_code_android</i>"]
    D["Discord<br/><i>external system</i>"]
    CA["Caddy<br/><i>external system, reverse proxy of the target host</i>"]
    LK["LiveKit server<br/><i>external system</i>"]
    ST["STUN servers<br/><i>external system, public</i>"]
    S["Voice Code<br/><i>this system</i>"]
    AS["Audio service<br/><i>external system</i>"]
    AB["Agent Broker<br/><i>external system</i>"]
    H["Hugging Face<br/><i>external system</i>"]
    K["Credential daemon<br/><i>host daemon of maya-auth</i>"]
    V[("Vault<br/><i>repository tool</i>")]
    DK["Docker engine<br/><i>host</i>"]

    O -->|speaks, types, reads, listens| D
    AU -->|speaks, types, reads, listens| APP
    D <-->|voice and text, Discord gateway| S
    APP -->|login, HTTPS| CA
    CA -->|login, HTTP| S
    APP -->|signalling, WSS| CA
    CA -->|signalling, WebSocket| LK
    APP <-->|audio and room data, UDP| LK
    APP -->|public address, STUN| ST
    S <-->|participant, WebSocket and UDP| LK
    LK -->|public address, STUN| ST
    S -->|clips, HTTP on 127.0.0.1| AS
    S -->|commands, events, HTTPS| AB
    S -->|downloads models, HTTPS| H
    S -->|gets secrets, Unix socket| K
    K -->|reads| V
    DK -->|starts, restarts| S
```

- **Owner:** Speaks and types in Discord. Maintains the system through the Discord text channels.
- **App user:** A user of the user store (section 8.8). The owner is one of them. Speaks, types and maintains through the app.
- **Android app:** The phone app of an app user. It logs in at livekit_bot and joins the LiveKit room of its user.
- **Discord:** Carries the voice channel, the text channel, the log channel and the command channel.
- **Caddy:** The reverse proxy of the target host. It gives HTTPS with a public certificate for the login endpoint and for the signalling of the LiveKit server.
- **LiveKit server:** The WebRTC server. It carries the audio and the data of each room. The deployment project of the target host holds it.
- **STUN servers:** Public servers. The LiveKit server finds its public address with them. The app uses them for its own candidates.
- **Audio service:** Changes each clip to text. On request, it tells who spoke.
- **Agent Broker:** Gives the agents by their names, with their sessions, chats, commands and events.
- **Hugging Face:** The source of the voices and of the voice activity detection model.
- **Credential daemon:** The vaultkeeper daemon of maya-auth on the host. It gives the granted secrets of the vault through the socket CREDENTIALS_SOCKET (section 8.5).
- **Vault:** The secrets of the voice client, in the vault VAULT of maya-auth. The local configuration of the host names it.
- **Docker engine:** Starts and restarts the container with the restart policy of the Compose file.

## 4. Containers (C4 level 2)

```mermaid
flowchart TD
    D["Discord"]
    APP["Android app<br/><i>external system</i>"]
    CA["Caddy<br/><i>external system</i>"]
    LK["LiveKit server<br/><i>external system</i>"]
    AS["Audio service<br/><i>external system</i>"]
    AB["Agent Broker<br/><i>external system</i>"]
    K["Credential daemon<br/><i>external system</i>"]
    H["Hugging Face<br/><i>external system</i>"]
    subgraph S["Voice Code"]
        VC["gustaw_voice_code<br/><i>Python, Pycord, LiveKit SDK, Piper, Silero, SQLite, client library of the Agent Broker</i><br/>components process, voice_client, discord_bot and livekit_bot"]
    end
    DK["Docker engine<br/><i>Compose, restart policy</i>"]

    D <-->|voice, text, Discord gateway| VC
    APP -->|login, HTTPS| CA
    CA -->|POST /v1/login, HTTP| VC
    VC <-->|room participant, WebSocket on 127.0.0.1, UDP media| LK
    APP -->|signalling, WSS| CA
    CA -->|signalling, WebSocket| LK
    APP <-->|room participant: audio and room data, UDP| LK
    VC -->|clips, HTTP on 127.0.0.1| AS
    VC -->|commands, HTTPS, basic auth| AB
    AB -->|events, SSE over HTTPS| VC
    VC -->|secrets, Unix socket| K
    VC -->|downloads models, HTTPS| H
    DK -->|starts, restarts| VC
```

| Container | Technology | Responsibility | Folders |
| --- | --- | --- | --- |
| gustaw_voice_code | Python, Pycord, LiveKit Python SDK, Piper, Silero VAD, aiohttp, SQLite, client library of the Agent Broker | One process with four components. process starts the process and the front ends. voice_client does the voice work for each conversation. It has the segmenter helper, the call to the audio service, the owner check and the guard. It has the agent selection, the commands, the speech output, the history and the command-line mode. discord_bot connects Discord to the API of voice_client. livekit_bot connects the app to the API of voice_client through the LiveKit server. | `components/process`, `components/voice_client`, `components/discord_bot`, `components/livekit_bot` |

- The container runs on the target machine with the host network.
- It has its own Docker image, configuration files, state folder, log file and watchdog.
- Docker Compose defines the container with the restart policy `unless-stopped` (section 9.2).

## 5. Components (C4 level 3)

The project has four components in one container and one process:

- process (`components/process`): the start of the process. It loads the configuration and the secrets one time and makes the voice client. It starts each front end that the configuration turns on (section 5.4).
- voice_client (`components/voice_client`): the voice client. Its API has no dependency on a front end. Another program can use each function of the voice client through this API (section 6.2.1).
- discord_bot (`components/discord_bot`): the Discord front end. It connects Discord to the API of voice_client. It holds no function of the voice client.
- livekit_bot (`components/livekit_bot`): the front end of the app. It connects the LiveKit rooms and the login endpoint to the API of voice_client. It holds no function of the voice client.

process depends on voice_client and on both front ends. Each front end depends on voice_client. voice_client depends on no front end. The packages are `gustaw_voice_code_process`, `gustaw_voice_code_voice_client`, `gustaw_voice_code_discord_bot` and `gustaw_voice_code_livekit_bot`.

### 5.1 voice_client

voice_client has a shared part and a conversation part. The process has one shared part. The shared part has one conversation part for each open conversation.

```mermaid
flowchart TD
    P["process<br/><i>section 5.4</i>"]
    FE["Front end<br/><i>discord_bot, livekit_bot, or another program</i>"]
    AS["Audio service"]
    AB["Agent Broker"]
    HF["Hugging Face"]
    K["Credential daemon"]
    subgraph VC["voice_client"]
        CLI["cli"]
        FRO["frontend<br/><i>protocols FrontEndStart and RunningFrontEnd</i>"]
        subgraph SH["shared part"]
            API["shared API<br/><i>client, shared, section 6.2.1</i>"]
            SPE["speech<br/><i>interfaces of the engines, parts of a sentence, speech items</i>"]
            ENG["engines, sounds<br/><i>Piper, Silero</i>"]
            ML["multilingual<br/><i>wordfreq</i>"]
            TRN["transcriber<br/><i>provider, HTTP</i>"]
            BL["broker link<br/><i>broker client, broker stream, agent control</i>"]
            STF["state file"]
            HS[("history store<br/><i>SQLite</i>")]
            DL["downloader, plan"]
            INF["config, settings, logs, credentials, gitinfo"]
        end
        subgraph CV["conversation part, one for each conversation"]
            CAPI["conversation API<br/><i>conversation, section 6.2.1</i>"]
            PIPE["pipeline<br/><i>states, jobs, delivery, replies</i>"]
            SEG["segmenter<br/><i>one for each speaker</i>"]
            OWN["owner check"]
            GRD["guard"]
            AGS["agent selection<br/><i>current agent, agent sessions, agent chats</i>"]
            CMD["commands"]
            FB["feedback<br/><i>sentences, cues, messages</i>"]
            OUT["output channels<br/><i>voice, recording, history, channels of the front end</i>"]
            REC["recording"]
        end
    end

    P -->|front end start| FRO
    FE -->|implements| FRO
    P -->|load the models, start, stop| API
    P -->|command-line mode| CLI
    P --> DL
    P --> INF
    FE -->|open a conversation, configuration, status| API
    FE -->|utterances, typed commands, commands, connection, history| CAPI
    FE -->|audio of a speaker| SEG
    OUT -->|speech, speech items, sounds, text outputs| FE
    PIPE -->|states, agent and agent chat| FE
    API --> CAPI
    CAPI --> PIPE
    CAPI --> CMD
    CAPI -->|start and end a recording| REC
    CAPI -->|last entries| HS
    PIPE --> TRN
    TRN -->|HTTP| AS
    PIPE --> OWN
    PIPE --> GRD
    PIPE --> AGS
    PIPE --> FB
    PIPE --> REC
    CMD --> AGS
    CMD --> BL
    CMD -->|configuration, log levels| INF
    AGS --> BL
    AGS -->|commands, session stream, HTTPS, SSE| AB
    AGS --> STF
    FB --> OUT
    FB -->|sentences| API
    API -->|parts, on the speech worker| SPE
    API -->|cleanup| HS
    SPE -->|word frequencies| ML
    ENG -->|implements the interfaces| SPE
    SEG -->|voice activity| SPE
    OUT --> REC
    OUT --> HS
    BL -->|HTTPS, SSE| AB
    CLI -->|only the agent selection| AGS
    CLI --> INF
    DL --> INF
    DL -->|model files, HTTPS| HF
    INF -->|secrets, Unix socket| K
```

Shared part:

| Component | Responsibility |
| --- | --- |
| shared API (`client`, `shared`) | The class of the shared part (section 6.2.1). Opens and gives the conversations by their keys. Loads the models one time. Gives the log lines of the agents to its listeners, the status and the configuration. `shared` holds what the conversations use together; `client` adds the conversations, the cleanup and the start of a process. |
| `speech` | The interfaces of the engines (`VoiceSynthesizer`, `VoiceActivity`), the set `Engines` of a process, the parts of the speech of a sentence and the speech items. It loads no audio library: the tests give fake engines. |
| `frontend` | The protocols `FrontEndStart` and `RunningFrontEnd`: what a front end gives to process (section 5.4). |
| `transcriber` | Sends each utterance to the audio service with HTTP (REQ-020, REQ-022, REQ-023). Behind the interface `Transcriber`; tests give a fake. One for all conversations. |
| `engines` | Piper (speech) and Silero (voice activity detection), each behind an interface of `speech`. Only this module and `sounds` load the audio libraries. Loads all models at start (REQ-006). Speaks a sentence with parts in other languages (REQ-154). The conversations share the loaded models and the one speech worker. |
| `multilingual` | Finds the parts of a sentence in another language, by the word frequencies of each language (REQ-154). Behind the interface `WordFrequency`; tests give a fake. |
| broker link (`agent_client`, class `BrokerLink`) | The one broker client of the process and the broker stream. Lists the agents. Starts, stops and restarts an agent. Reads and sets the configuration of an agent (REQ-153, REQ-064, REQ-066). Gives the `log` events of the agents to the listeners of the shared part and to the conversations, and the `lifecycle` notices to the conversations of that agent. |
| `state` | The state file of all conversations (section 8.1). Reads the entry of a conversation and writes only that entry. |
| `history` | The history store: one SQLite file for all conversations (section 8.7). Adds an entry, reads the last entries of a conversation, deletes old entries (REQ-183 to REQ-185). Sets a damaged file aside. |
| `sounds` | Makes sounds 1, 2 and 3 in code. |
| `plan` | Gives the model folders and files of each stage and language (REQ-006, REQ-077). |
| `downloader` | Downloads the model files from Hugging Face repositories at fixed revisions, or from URLs. Marks each completed download (REQ-077). |
| `cli` | The command-line mode (UI-04). A front end with text only. It uses the agent selection with the state file entry of the conversation `cli/<DISCORD_USER>`; it makes no pipeline and loads no model. The entry point of the process gives it the configuration and the user. |
| `settings` | The configuration keys of voice_client: validators, keys that apply at once (section 8.4). Loads the default file of voice_client and the default files of the other components. |
| `pcm` | The audio type of the API: mono 16-bit PCM with its sample rate. |
| `resample` | Converts the parts of one output to the one sample rate of a front end, with soxr. One resampler for each output. A part with another rate starts a new resampler after the rest of the one before. The front ends use it; the voice client does not. |
| `config` | Reads the default values and the local values (YAML) and merges them. Writes changes only to the local file and keeps its comments. Checks the types and the validators. |
| `credentials` | Makes the one credential store of maya-auth of the process and preloads each configured secret at the start (section 8.5). Gives a secret by its name. |
| `logs` | Log lines with time, level, component and message. Each record is one line: a line break in a message is written as the two characters `\n`; a traceback keeps its lines. The log file gets all levels. One level for each component selects the lines that go out. Log file rotation. |
| `gitinfo` | Uptime, git commit and free memory for the status. The version for the start line. |
| `tls` | The TLS context for the connections to public services: the downloader and discord_bot use it (section 9.2). |

Conversation part:

| Component | Responsibility |
| --- | --- |
| conversation API (`conversation`) | The class of a conversation and the protocol `FrontEnd` (section 6.2.1). The only entry of a front end for the work of one conversation. |
| pipeline (`conversation`) | The states Listening, Working and Speaking of the conversation. The queue of the jobs. The delivery of the commands (REQ-027). The replies and the narration. |
| `segmenter` | A helper that a front end calls. A provider, selected by SEGMENTER_PROVIDER (`silero`). **MISSING:** the selection ([#61](https://github.com/npstash/gustaw_voice_code/issues/61)). Finds the start and the end of each utterance in 16 kHz mono PCM (REQ-015, REQ-016, REQ-145). Cuts the audio after the last speech. One segmenter for each speaker of the conversation. |
| owner check | When OWNER_FILTER_ENABLED (false) is true, accepts a spoken command only from OWNER_IDENTITY (empty) (REQ-143). **MISSING:** the implementation ([#16](https://github.com/npstash/gustaw_voice_code/issues/16)). |
| `guard` | Checks and removes the guard phrase (REQ-021). |
| agent selection (`agent_client`, class `AgentClient`) | The current agent of the conversation, its agent session of each agent and its current agent chat (REQ-140 to REQ-142, REQ-160, REQ-188, REQ-189). The session client and its stream. Commands and their delivery (REQ-027). The streams (QAS-004, QAS-007). |
| `commands` | The list of the commands of the conversation and their handlers (UI-02, REQ-178). It acts on the agent selection of the conversation. A global command acts on the broker link or the configuration (REQ-167). |
| `feedback` | Spoken output as a stream of parts with PREBUFFER (REQ-034), status cues and spoken messages (REQ-033 to REQ-044). Gives the parts of its speech to the shared speech worker. Gives the speech or the speech items to the front end. Drops the speech of the conversation during a hold (REQ-190). |
| `outputs` | The output channels of the conversation (section 6.2.1). |
| `recording` | Makes the recordings of the conversation for debugging: the audio of each utterance and a transcript (REQ-155 to REQ-158). The shared part deletes old recordings. |

- The client library of the Agent Broker gives the TLS context, the event streams and the check of the messages. voice_client has no own code for them.
- The text after the guard goes to the agent. The voice client does not change the text. The command has the mode `voice`. The agent repairs the recognition errors, e.g. with the rule voice-mode of maya-agent-kit.
- All models of the voice client stay in memory from the start (REQ-006). Nothing is loaded on demand.
- The voice client removes no noise. The audio service transcribes only the speech parts of an utterance.

Conversations:

- A conversation has a key: `<front end ID>/<user ID>`, e.g. `discord/<user>` or `livekit/<user>`. The front end IDs are `discord`, `livekit` and `cli`.
- The same key always gives the same conversation of the process. A conversation stays open until the process ends. Its connection can end and start again.
- A conversation has one user. Each agent session of the conversation names this user at the Agent Broker.
- discord_bot opens one conversation for DISCORD_USER. Each allowed Discord user is a speaker of it (REQ-165).
- livekit_bot opens one conversation for each user that connects, at the first connect (REQ-163).
- The open of a conversation makes the conversation and gives it. The start of the conversation reads its entry of the state file and takes the agent session; a front end calls it one time before the first use. An open conversation keeps its `FrontEnd`.
- A conversation has two options. The history store is on or off for its whole life. The speech side is `service` or `app` for each connection.
- The conversations share the models, the transcriber, the broker link, the configuration and the log. They share nothing else.

Segmenter:

- SEGMENTER_PROVIDER (`silero`) selects the provider. The provider `silero` is the implementation below.
- A front end makes one segmenter for each speaker of a conversation and gives it the audio of that speaker. The segmenter tells the front end when an utterance ends. The front end ends the utterance and gives it to the conversation.

Voice activity detection:

- Engine: Silero VAD (ONNX, onnxruntime, CPU). One model; one state for each speaker.
- Frames of VAD_FRAME (32 ms). A frame is speech if the probability is at least VAD_THRESHOLD (0.3).
- Silero ignores steady car noise. webrtcvad marked all car noise as speech (benchmark of 2026-10-27).

Speech output:

- Engine: Piper (ONNX, onnxruntime, CPU). Medium voices. Each voice of SENTENCE_VOICES is in memory; a voice that is only in VOICES is downloaded and not loaded (REQ-154). Each voice uses SPEECH_THREADS (4) threads of onnxruntime; the threads do not spin while they wait. More threads do not make the speech faster (measurement of 2026-12-08), and the other processes of the host keep their cores.
- One speech worker thread makes all speech of all conversations, one part at a time. A part is the speech of a sentence, or of one span of a sentence with the method `split` (REQ-154).
- The worker takes the parts from one queue in the order of their arrival. A conversation puts its next part into the queue only after its part before is made. Thus the parts of two conversations alternate.
- A conversation waits while the worker makes a part of another conversation. Thus its first speech can start later than REPLY_TO_SPEECH_MAX (0.25 s) while another conversation makes speech. QAS-002 applies only without such concurrent speech.
- The channel `voice` cuts a text into sentences and gives the parts of each sentence to the speech worker, in order. A part enters the buffer only when it is complete. The channel starts the stream to the front end when the buffer holds at least PREBUFFER (1000 ms), or when all parts are made. The worker makes the next parts while the stream plays (REQ-034).
- The front end plays the parts of one output as one stream. The output lock of the conversation stays with one output until the playback of its last part ends.
- A text of 26 s of mixed speech was made in 0.6 to 2.6 s with 2 to 4 cores (measurement of 2026-12-08, not on the target machine). Thus the speech worker stays far before the playback.
- The first sentence of a reply was made in 0.18 to 0.28 s on the target machine (QAS-002).
- The speech and the sounds are mono PCM with the sample rate of their source. The API gives the sample rate with each audio.
- With the speech side `app`, the channel `voice` makes no speech. It cuts the text into sentences and finds the parts in another language. It gives one speech item for each sentence to the front end (REQ-180).
- During a hold, the channel `voice` gives no part to the speech worker. At the start of a hold, it stops the work for the output that plays and for each output that waits. The stop of a replay stops the work for it too (REQ-192). The worker can finish the part that it makes at that time; no output waits for that part (REQ-190).

Recording (REQ-155 to REQ-158):

- The front end starts a recording at the start of a voice connection of the conversation. It ends the recording at the end of the connection (API "Connection"). The command-line mode starts no recording.
- A recording is the folder `recordings/<UTC yyyymmdd-HHMMSS>_<id>/` in the state folder (section 8.6). `recording` makes the folder at the first entry. Folders have the mode 0700, files 0600.
- The pipeline records each input: the audio of the utterance as `0001.wav`, `0002.wav`… (16 kHz mono PCM16, the audio of the transcription request), and a line in `transcript.jsonl`. A typed command has no audio. A failed transcription is an input with an empty text. An utterance that the segmenter drops as noise is a line `discarded` with its audio and no `raw_text`: it was not transcribed.
- The output channel `recording` writes a line for each output with a text: reply, notice, cue and message. It accepts no sound.
- Each line of `transcript.jsonl` is a JSON object: `time` (UTC, ISO 8601), `conversation` (the key of the conversation), `kind` (`input`, `discarded`, `reply`, `notice`, `cue` or `message`), `text`, `raw_text` (inputs from speech only), `models` (inputs from speech only: the text of each model of the audio service, by the configuration ID of the model), `language`, `audio` (inputs from speech only), `agent_session` (the agent session ID of the current agent) and `agent_chat` (the ID of the current agent chat of that agent session; `null` while it is not known).
- RECORDING_ENABLED (true), RECORDING_RETENTION (30 days) and RECORDING_STORAGE_MAX (500 MB) are read at each use: a change applies at once.
- The cleanup of the shared part runs at the start and then each RECORDING_CLEANUP_INTERVAL (24 h). It deletes whole recordings of all conversations, oldest first, and never a current recording. It deletes each folder of an earlier version in `sessions/` that is older than RECORDING_RETENTION (30 days). A failure of the recording or of the cleanup is a WARNING; the command continues.

History (REQ-183 to REQ-185):

- The output channel `history` of a conversation with the history store writes each conversation entry: an input (spoken or typed), a reply and a notice. It writes no cue, no message and no sound.
- A spoken command that does not go to the agent because the models give different words is an entry `not_sent` (REQ-161).
- The channel writes also when the conversation has no connection (QAS-018).
- A conversation reads its last HISTORY_LOAD (50) entries through the conversation API (section 6.2.1).
- The cleanup of the shared part deletes the entries older than HISTORY_RETENTION (30 days), at the start and then each HISTORY_CLEANUP_INTERVAL (24 h).
- A failure of a write to the history store is a WARNING; the command continues. A failure of a read is an ERROR and gives no entries. After each failure, the output gets its answer without an entry key: no other channel waits for it.

Parts in another language (REQ-154):

- The pipeline gives each sentence and the language of its output to `multilingual`, unless the MULTILINGUAL_METHOD of the language is `none`.
- `multilingual` gives each word a language. A word is in another language when its Zipf frequency there is at least FOREIGN_MARGIN (1.0) higher than in the language of the sentence. The frequencies come from `wordfreq`.
- An identifier is English: a word with `_`, `/` or `.` inside, a CamelCase word, or a word with letters and digits. A word that no language knows, a number and a word of one letter keep the language of the sentence.
- Neighbouring words of one other language make one part. The punctuation stays in the language of the sentence.
- A sentence with no part in another language is spoken as before.
- SENTENCE_VOICES of the sentence language gives the voice of each language. A change of VOICES or SENTENCE_VOICES applies after a restart.
- `split`: Piper speaks each part with the voice of its language. `engines` cuts the silence at the ends of each part to SPLIT_PAD (40 ms) and joins the parts at the sample rate of the voice of the sentence.
- `phonemes`: the voice of the part language makes the phonemes of the part with its espeak rules. The rules are those of the accent of that voice, e.g. `en-us`. This voice makes no sound. The voice of the sentence speaks the sentence, with the part as raw phonemes (`[[ ]]` of Piper). The voices of Piper share one phoneme set.
- A speech item (speech side `app`) gives the parts and their languages for all three methods. The app speaks them with its own speech engine.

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
        FEN["front end start"]
    end
    VC["voice_client<br/><i>shared API, conversation discord/DISCORD_USER, segmenter</i>"]
    P["process"]

    D <-->|voice channel audio, Pycord| CAP
    CAP -->|audio of each speaker| AUD
    AUD -->|16 kHz mono| BOT
    BOT <-->|text, command and log channels, gateway| D
    BOT -->|segmenter of each speaker, utterances, typed commands, connection| VC
    VC -->|speech, sounds, replies, events| BOT
    BOT -->|stream of each output| AUD
    AUD -->|48 kHz stereo| CAP
    BOT -->|text of the command channel| MEN
    MEN -->|commands of the conversation| VC
    MEN -->|answers| BOT
    VC -->|log records, logs handler| LC
    LC -->|batches of log lines| BOT
    P --> FEN --> BOT
```

| Component | Responsibility |
| --- | --- |
| `bot` | The Discord bot: the presence in the voice channel, the text channel, typed commands, reactions, the bot watchdog (QAS-008). Opens the conversation `discord/<DISCORD_USER>` with no history store (REQ-165). Connects Discord to the conversation API. Starts the connection of the conversation when it joins the voice channel, and ends it when it leaves. Ends an utterance (see below). |
| `capture` | Receives the audio of each speaker from Pycord. Plays the stream of each output into the voice channel: Pycord reads a frame of 20 ms each 20 ms; without audio, an open stream gives silence and counts the underrun. |
| `audio` | Converts 48 kHz stereo to 16 kHz mono with soxr. Converts the stream of parts of voice_client to 48 kHz stereo for the playback, with one resampler of voice_client for each output. |
| `menus` | The command channel (UI-02). Shows the list of the commands of the conversation as numbered text, and its menus. Changes a text `[number] [value]` into a command run of the conversation API (REQ-178). Holds no command logic. |
| `logchannel` | A log handler of `logs`. It gets the log lines of the process and the `log` events of the agents. It gives them in batches to `bot`. `bot` posts them in the log channel. The component of an agent line is the name of the agent. Merges similar lines. Drops the lowest level when too many lines wait (REQ-087). |
| `install_pycord` | Installs Pycord from the archive of the pinned commit, with a patch. |
| `settings` | The configuration keys of discord_bot: validators, keys that apply at once, the allowed users, the vault reference of the bot token (section 8.4). |
| front end start (`frontend`) | The entry of discord_bot for process: its default file, its secret references and its check of DISCORD_USER. It starts and stops the bot with the shared API of voice_client. |

End of an utterance:

- `bot` gives the audio of each speaker, as 16 kHz mono, to the segmenter of that speaker.
- `bot` ends the utterance when the segmenter finds its end, or when Discord sends no more frames of the speaker for SILENCE_TIMEOUT (2000 ms).
- Then `bot` plays sound 2 and gives the utterance to the conversation.

### 5.3 livekit_bot

```mermaid
flowchart TD
    CA["Caddy"]
    LK["LiveKit server"]
    US[("users.yaml")]
    P["process"]
    subgraph LB["livekit_bot"]
        FEN["front end start<br/><i>frontend</i>"]
        LOG["login endpoint<br/><i>aiohttp, login limit</i>"]
        TOK["token maker<br/><i>livekit-api</i>"]
        UP["user store provider<br/><i>provider file</i>"]
        RL["room link<br/><i>one room for each user, reconnect loop</i>"]
        RS["room server<br/><i>sdk, livekit_sdk: LiveKit Python SDK</i>"]
        subgraph CO["connection, one for each user"]
            CON["presence and Hello"]
            AIN["audio in"]
            AOUT["audio out"]
            CS["content sender"]
            HR["history reader"]
            SP["speech item path"]
            RPC["requests<br/><i>RPC handlers</i>"]
        end
    end
    VC["voice_client<br/><i>shared API, conversations livekit/user</i>"]

    P --> FEN
    FEN --> LOG
    FEN --> RL
    CA -->|POST /v1/login| LOG
    LOG -->|check a user| UP
    UP -->|reads| US
    LOG -->|join the room of the user| RL
    LOG --> TOK
    RL --> TOK
    RL -->|join, leave| RS
    RL <-->|session of the room, room still needed| CON
    RS <-->|participant: WebSocket, UDP| LK
    RS -->|join and leave of the app, loss of the room| CON
    RS -->|audio frames, mute| AIN
    RS -->|RPC calls of the app| RPC
    CON -->|administrator flag, user exists| UP
    CON -->|open a conversation, connection| VC
    RPC -->|Hello| CON
    RPC -->|playback reports| SP
    RPC -->|typed commands, command runs| VC
    AIN -->|segmenter, utterances| VC
    VC -->|speech parts| AOUT
    VC -->|speech items| SP
    VC -->|outputs, states, command output| CS
    CON -->|start items| CS
    CON -->|start items| HR
    HR -->|last entries| VC
    HR --> CS
    CON -->|sounds| SP
    CON -->|track speech| AOUT
    CS -->|text streams| RS
    SP -->|text streams| RS
    AOUT -->|track speech| RS
```

| Component | Responsibility |
| --- | --- |
| login endpoint (`login`, `addresses`) | The HTTP endpoint `POST /v1/login` (section 6.1). Checks the user with the user store provider. Counts the failed logins of each address and of each user ID; blocks an address and limits a user ID to its known addresses (REQ-170, flow 7.13). `addresses` gives the address of a login: the sender of the connection, or the client that a trusted proxy names. Limits the memory of the counts and the log lines of refused logins. Asks the room link to join the room of the user. Gives the token of the token maker. |
| token maker (`tokens`) | Makes the token of the app for one room and one identity with TOKEN_TTL (60 s) (REQ-169). Makes the token of livekit_bot for each room that it joins. Uses the API key and the API secret of the LiveKit server (section 8.5). |
| user store provider (`users`) | The interface of the user store: check a user ID and a password, find a user with its administrator flag. USER_STORE_PROVIDER (`file`) selects the provider. The provider `file` reads USERS_FILE (`users.yaml`) again when the file changed (section 8.8). It compares the passwords in constant time. No text of the file goes to the log. |
| room link (`rooms`) | Joins and leaves the room of each user as the participant LIVEKIT_IDENTITY (`voice_code.bot`). Keeps the list of the rooms that it must be in. Has its own reconnect loop: after each loss of a room, it tries again every LIVEKIT_REJOIN (5 s), with no limit (REQ-187, QAS-017). Leaves a room ROOM_KEEP (60 s) after the last connection of the user (REQ-171). Makes one join of a room at a time. After each join it checks that the room is still in the list; else it leaves the room again. |
| connection (`connection`) | One object for each user of the app, for the life of the process: the `FrontEnd` of the conversation of the user and the receiver of the events of its room. Opens the conversation `livekit/<user>` with the history store at the first connect. Starts and ends the connection of the conversation with its speech side. Reads the administrator flag from the user store, and ends the connection of a deleted user (section 8.8). A new participant of the same identity replaces the earlier one (REQ-172). The parts audio in, audio out, content sender, history reader, speech item path and requests are in this module. |
| audio in (`connection`, `livekit_sdk`) | `livekit_sdk` reads the audio track of the app with `AudioStream` at 16 kHz mono. `connection` gives the frames to the segmenter of the user. Ends an utterance when the segmenter finds its end, or when no frame came for SILENCE_TIMEOUT (2000 ms). DTX, mute and a broken path all give no frames. Attaches the stream again after each new track (REQ-173, REQ-175). |
| audio out (`connection`, `livekit_sdk`) | Publishes the audio track `speech` with speech side `service`, and waits at most SUBSCRIBE_WAIT (5 s) until the app gets it: the first sound must not play before. The room must take the track in PUBLISH_TIMEOUT (10 s) (section 6.1). Plays the stream of parts of each output with one `AudioSource` of SPEECH_RATE (48000 Hz) mono and one producer task. Converts each part to this rate with one resampler of voice_client for each output. Reports the end of the playback to the conversation (REQ-174). |
| content sender (`connection`, `messages`) | Turns the outputs, the states and the command outputs of the conversation into content items (section 8.9). It sends no log lines; the status of a state item can be an ERROR line of the current agent (REQ-167). Sends each item as one text stream with the topic `voice_code.content`, in order, with an increasing `seq`. |
| history reader (`connection`) | At each connect, reads the last HISTORY_LOAD (50) entries through the conversation API. Gives them to the content sender before each new entry (REQ-184). |
| speech item path (`connection`) | With speech side `app`: sends the sounds one time at the connect (REQ-182) and each speech item with the topic `voice_code.speech`. Matches each playback report to its item. Reports the start and the end of each output to the conversation (REQ-180, REQ-181). At the start of a hold, it forgets the output that waits for its reports (REQ-191). |
| requests (`connection`, `messages`) | The RPC methods of livekit_bot: `voice_code.hello`, `voice_code.typed`, `voice_code.run`, `voice_code.playback`, `voice_code.hold` and `voice_code.replay` (section 6.1). `messages` holds the schemas of section 8.9 and checks each payload against its schema. |
| room server (`sdk`, `livekit_sdk`) | `sdk` is the interface of a room server for livekit_bot: join a room, the events of a room, send a text, play audio, answer an RPC call. `livekit_sdk` implements it with the LiveKit Python SDK; only this module loads the SDK. The tests give a fake room server. |
| front end start (`frontend`) | The entry of livekit_bot for process: its default file, its secret references and its check of LIVEKIT_PUBLIC_URL. It starts and stops the login endpoint and the room link with the shared API of voice_client. It leaves the room of a deleted user. When it stops, it leaves each room: the apps see the end at once. |
| `settings` | The configuration keys of livekit_bot and their validators (section 8.4). A change of each key applies after a restart. |

- livekit_bot uses only the conversation API and the shared API of voice_client. Each behaviour of a conversation comes from voice_client.
- livekit_bot keeps no state on disk. The login counts, the blocks, the limits and the known addresses are in memory: a restart of the process clears them.
- The LiveKit Python SDK gives up after about 50 s of outage, and a room that it got back did not always carry the text streams (integration test of 2026-12-15). Thus the room link does not use its reconnect: when the SDK reports a broken connection, livekit_bot leaves the room, ends the connection of the conversation and joins again with its own loop.
- After a restart of the process, the list of the rooms is empty. livekit_bot joins a room again only at a login. The app sees that livekit_bot left the room and logs in again.
- The track IDs change after a full reconnect. The audio in and the audio out attach again to the new tracks.

### 5.4 process

| Component | Responsibility |
| --- | --- |
| `__main__` | The entry point of the image. No argument starts the process. `cli` starts the command-line mode of voice_client. `download` only downloads the models. |
| start (`start`) | Loads the default files of all components and the local file of the host. Preloads the secrets of voice_client and of each front end that is on. Downloads the models. Makes the shared part of voice_client and loads the models one time. Starts each front end that DISCORD_ENABLED (true) and LIVEKIT_ENABLED (false) turn on, and tells it if it is the only one. Stops all front ends when one ends, and ends with the exit code of that front end: 1 after an error, RESTART_EXIT_CODE (3) after Restart bot (REQ-166). On SIGTERM, e.g. of a deploy, it stops each front end and ends with 0. |
| `settings` | The configuration keys of process: the section `frontends` (section 8.4). |

- A front end gives process one front end start (sections 5.2, 5.3). process calls no other part of a front end.
- The version of a release is the version of `components/process/pyproject.toml` (section 9.4).
- The `Dockerfile` of the image and `run.sh` with the commands on the host are in `components/process`.

## 6. Interfaces

### 6.1 Container interfaces

**Voice client: Agent Broker.** The voice client uses the client library of the Agent Broker (API of the Agent Broker, sections 6.1.1 and 6.1.3). HTTPS to BROKER_URL (`https://localhost:38443`), with the login of the Agent Broker (section 8.5). The voice client trusts the certificate of the Agent Broker (section 9.2). It uses:

| Part | Use |
| --- | --- |
| Broker client | One for the process, made with BROKER_URL and CLIENT_ID (`voice_code`). Reads the broker stream. Lists the agents (commands 1 and 6). Starts, stops and restarts an agent (commands 2 to 4). Reads and sets the configuration of an agent (commands 7 and 9). Lists the agent chats of a user (command 11). Creates an agent session of the user of a conversation, with a new agent chat. Returns a session client for a stored agent session ID. Deletes an agent session of another user (REQ-142). |
| Session client | One for each conversation and its current agent. Sends the commands with the mode (`voice` or `text`). Sets the instructions. Selects a new agent chat (command 10) or an existing agent chat (command 11). Gives the events of the session stream. Closes after a change of agent. |

Use of the Agent Broker:

- The log level command sets the key `logging.levels.<component>` of each component of the current agent of the conversation (REQ-064).
- The voice client uses the client library of the Agent Broker (API of the Agent Broker, section 6.1.3).
- One broker client with CLIENT_ID (`voice_code`). It reads the broker stream: the lifecycle and log events of the agents. A `lifecycle` notice of an agent goes to each conversation with that current agent. A `log` event goes to the log listeners. It names no agent session: it can come from the work of another user. Thus an ERROR line is a status only for the conversations of an administrator: each open one whose current agent is that agent (REQ-037, REQ-167). The conversation reads its administrator flag when the line comes. Then it tells its front end the new latest status.
- AGENT (`claude`) gives the default agent of each conversation. A command of a conversation changes its current agent (REQ-141, UI-02). The state file holds the current agent of each conversation.
- Each conversation names its own user at the Agent Broker: the user that the front end gives when it opens the conversation. discord_bot gives DISCORD_USER (empty). An empty value stops the start of discord_bot with an ERROR in the log (REQ-142). A value that is not a user ID of the Agent Broker stops it too. The client library checks the user ID.
- The state file holds one agent session ID for each conversation and each agent that the conversation used.
- For the current agent, the conversation takes its stored agent session ID. Without it, or for a gone agent session, it creates an agent session of its user. The new agent session has a new agent chat. The conversation stores the new ID (REQ-142).
- The answer to the instructions of a stored agent session gives its user. A stored agent session of another user than the user of the conversation is treated as gone. No event and no command of a stored agent session goes through before its user is known: when the Agent Broker does not answer at the open, the voice client reads the user later, and at each connect of the session stream. The voice client sends `DELETE /agents/{agent}/sessions/{id}`, writes a WARNING with both users and creates a new agent session. The agent chat of the deleted agent session stays at the agent (REQ-142). Two conversations never share an agent session.
- The agent session is gone when the Agent Broker answers `404` for the session stream or for a command. After a `404` for a command, the voice client drops that command and says so (REQ-142).
- The command-line mode selects the agent, the user and the agent session with the same rules. It has its own conversation `cli/<DISCORD_USER>`.
- Each agent session has one current agent chat. The agent chat holds the workspace, the model and the messages. The conversation keeps the current agent chat in memory. It reads the agent chat from these sources:
  - the answer to a new agent session, and the answer to a selected agent chat;
  - the answer to the instructions of a stored agent session; if the setting fails and the agent session is not gone, `GET /agents/{agent}/sessions/{id}`;
  - `GET /agents/{agent}/sessions/{id}` at each connect of the session stream: a connect gives no event `chat`;
    a newer agent chat from another source wins over this answer;
  - the event `chat`.
- The workspace of a new agent chat is WORKSPACE (`voice_code_workspace`), one value for each agent. Its folder is below the folder of the user of the conversation at the agent (API of the Agent Broker, section 6.1.1). For the default value only, the voice client sends `force`.
- The model of a new agent chat is AGENT_MODEL (`default`), one value for each agent. With `default`, the voice client reads DEFAULT_MODEL of the agent from `GET /agents/{agent}/models` and sends it. The voice client stores no model.
- The voice client gives its instructions with a new agent session. It gives them as a setting of a stored agent session when it opens it (REQ-159). The agent applies a setting only when it differs. SYSTEM_PROMPT and AGENT_KITS apply after a restart.
- The command New chat makes a new agent chat the current agent chat of the agent session of the conversation (REQ-160). The new agent chat gets WORKSPACE and AGENT_MODEL of the agent. The agent session, its ID and its session client stay. The earlier agent chat stays at the agent.
- New chat with no open agent session opens the stored agent session first. If it must create an agent session, the new agent session has a new agent chat already. Then it makes no second agent chat.
- While a command runs, the Agent Broker answers the new agent chat with `409` `busy`. The command output shows a line that tells it. Nothing changes. Another `409` gives the line "no new chat" with the error.
- The command Chats reads `GET /agents/{agent}/chats?user={user}` with the user of the conversation (REQ-188). It sorts the agent chats by `last_modified`, the newest first, and shows CHAT_LIST_MAX (20) of them.
- A selected agent chat goes to `POST /agents/{agent}/sessions/{id}/chat` with its ID (REQ-189, flow 7.12). The answer `Session` gives the new current agent chat. `409` `busy`, `409` `chat_in_use` and `404` `not_found` give a line and no change.
- A `404` for the agent session gives a new agent session with a new agent chat. If the stream reader made a new agent session already, the conversation uses that agent session.
- The event `chat` of the session stream gives the new current agent chat, e.g. after `/clear` of the agent. The conversation keeps it and writes its ID and its workspace to the log at INFO. The event gives no output. livekit_bot sends the new state (REQ-176). The `lifecycle` notices stay outputs (section 8.2).
- The voice client sends no effort and no tool policy. The defaults of the agent apply.
- One session client is open for each conversation at a time. After a change of agent, the old session client stays until it expects no more events, at most OLD_SESSION_WAIT (600 s). Then it closes (section 7.6).
- A change to another agent session of the same agent is out of scope.

**Voice client: audio service.** HTTP, `POST /v1/audio/transcriptions` at AUDIO_SERVICE_URL (`http://127.0.0.1:38445`) (API of the audio service, section 6.1.1). Form fields:

| Field | Value |
| --- | --- |
| `file` | The utterance, WAV with 16 kHz mono PCM |
| `model` | TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) |
| `prompt` | VOCABULARY_PROMPT |
| `priority` | `true`, always |
| `audio_preprocessing` | `true`, always |
| `speakers` | `identify` only when the owner check is on ("Owner check" below); no field when it is off |
| `response_format` | `verbose_json`, always |

Use of the audio service:

- The audio service does the speech to text (API of the audio service, section 6.1.1). The voice client loads no speech recognition model.
- The transcriber sends `POST /v1/audio/transcriptions` to AUDIO_SERVICE_URL (`http://127.0.0.1:38445`). Section 6.1 gives the fields.
- TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) is the ID of a configuration or an alias of the audio service. The voice client sends it for each clip. It does not select the model by the length of the clip (REQ-023).
- Each request is a priority request. With `audio_preprocessing`, the audio service transcribes only the speech parts of the clip.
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

**livekit_bot: login endpoint.** HTTP/1.1 with JSON bodies, on each address of LOGIN_LISTEN (`127.0.0.1`), port LOGIN_PORT (38447). Caddy gives the public HTTPS with its certificate on a host name of the target host (section 9.5). livekit_bot has no other route. The schemas are in section 8.9.

| Operation | Description |
| --- | --- |
| `POST /v1/login` | Body `LoginRequest`. Checks the block of the address and the limit of the user ID (REQ-170, flow 7.13), then the user ID and the password with the user store (REQ-168, REQ-169). Joins the room of the user if livekit_bot is not in it (flow 7.7). Answer `200` `LoginResult`: the public address of the LiveKit server, the room, the identity and a token with TOKEN_TTL (60 s). |
| Errors | `LoginError` with `error` and `message`. `400` `bad_request`: no JSON, a missing field, a body over LOGIN_BODY_MAX (4 KiB), a body that is not complete in LOGIN_BODY_TIMEOUT (5 s), or a user ID that is not valid; it counts no failed login. `401` `invalid_login`: an unknown user ID or a wrong password, one answer for both; it counts one failed login of the address and one of the user ID. `429` `blocked`: the address is blocked, or the user ID is limited and the address is no known address of it; the header `Retry-After` gives the seconds until the end. `503` `unavailable`: no connection to the LiveKit server, a failed join of the room, or a user store that is not readable. |

- livekit_bot compares the password in constant time. An unknown user ID takes the same time as a wrong password.
- The address of a login is the sender of the TCP connection. Only when the sender is in LOGIN_TRUSTED_PROXIES (empty), the header `X-Forwarded-For` counts: the address is the last one of the header that is not in LOGIN_TRUSTED_PROXIES. A proxy writes the address of its sender at the end of the header: a client cannot give that address. A sender that is not in LOGIN_TRUSTED_PROXIES and sends no such header is the client.
- An IPv4 address in the IPv6 form counts as the IPv4 address. The addresses of one IPv6 network with a prefix of 64 bits count as one address: one client has all the addresses of such a network.
- The address of the client is not known in two cases: a sender that is not in LOGIN_TRUSTED_PROXIES sends the header, or the header of a sender in LOGIN_TRUSTED_PROXIES is missing, holds a text that is no address, or holds only trusted proxies. Such a sender is a proxy, and all its clients would count as its one address: the failed logins of one client would block each client.
- For a login with no known address, the block and the count of an address do not apply. The limit of the user ID applies, and no address is a known address for it. The login makes no known address.
- Each such login gives a WARNING with the cause, the key `login.trusted_proxies` and the address of the sender. The sender is a proxy of the host, not a client. The line counts as a line of a refused login: it comes again as long as the cause stays, at most LOGIN_LOG_LINES (5) lines in LOGIN_LOG_INTERVAL (60 s).
- The cost: a program that reaches an address of LOGIN_LISTEN directly gets no block of its address when it sends the header. LOGIN_LISTEN is not reachable from the internet (section 9.5).
- A network with the prefix length 0 in LOGIN_TRUSTED_PROXIES stops the start: each sender would be a trusted proxy. At its start, the endpoint writes LOGIN_TRUSTED_PROXIES to the log at INFO.
- Block of an address: a failed login counts for its address in a sliding time of LOGIN_WINDOW (30 min). The failed login number LOGIN_ATTEMPTS_MAX (5) of an address starts a block of LOGIN_BLOCK (30 min). Each login from a blocked address gives `429`, for each user ID and each password.
- Limit of a user ID: a failed login counts also for its user ID, from all addresses, in the same sliding time. The failed login number LOGIN_USER_ATTEMPTS_MAX (20) of a user ID starts a limit of LOGIN_BLOCK (30 min). A login of a limited user ID gives `429`, but not from a known address of the user ID.
- A known address of a user ID is the address of a login of that user ID that succeeded. livekit_bot keeps the last LOGIN_KNOWN_ADDRESSES_MAX (20) of each user ID.
- A login with `429` is not checked with the user store, counts nothing and does not extend a block or a limit. During a limit, a failed login from a known address counts only for the address.
- A login that succeeds changes no count. Thus a user cannot clear the count of an address for guesses of the password of another user ID.
- An unknown user ID gets the same counts, the same limit and the same answers as a user ID of the user store. The table of flow 7.13 shows each case; the remaining risk is in REQ-170 and in section 11.
- The counts and the blocks of the addresses hold at most LOGIN_TRACKED_MAX (100000) addresses. The counts and the limits of the user IDs hold at most LOGIN_TRACKED_MAX (100000) user IDs. An ended entry goes at the next login. When one of the two is full, its oldest count goes, then its oldest block or limit. The count and the limit of a user ID of the user store always stay.
- Limit of the memory: a flood of random user IDs that fills LOGIN_TRACKED_MAX (100000) in one LOGIN_BLOCK (30 min) ends the limit of an unknown user ID early, but not the limit of a known one. The answers then show that a user ID exists. A flood from as many addresses ends the block of an address early; the limit of each user ID of the user store still holds (section 11).
- The log gets each login that succeeds at INFO with its user ID. It gets the start of a block at WARNING with the address, and the start of a limit at WARNING with the user ID. No other line holds the address of a client. It never gets a password or a token.
- A log line holds a user ID only when the user store has it: a person can type a password into the field of the user ID. For each other user ID the line has the text `an unknown user ID`.
- The log gets at most LOGIN_LOG_LINES (5) lines of refused logins in LOGIN_LOG_INTERVAL (60 s). Then one WARNING gives the number of the others. While the flood goes on, the log gets only this number. The start of a block counts as such a line. The start of a limit of a user of the user store always comes into the log.
- A body that is not readable, e.g. a client that ends in the body or a wrong content encoding, gives `400` `bad_request`. A request that is no valid HTTP gets the answer of the HTTP server. The log gets only the class and the place of such an error, never a text of the request or a traceback. These lines count as refused logins.
- After a body that is not complete, livekit_bot closes the connection in LOGIN_LINGER (1 s).
- A connection that gives no complete request in LOGIN_IDLE_TIMEOUT (15 s) closes with no answer. This limits the time for the headers of a request. It closes also an idle connection of the proxy.
- The endpoint listens with no TLS on each address of LOGIN_LISTEN. An address that is not available gives an ERROR. livekit_bot tries it again every LOGIN_LISTEN_RETRY (30 s); the process and discord_bot continue. Only when livekit_bot is the only front end and no address is available, the start fails.

**livekit_bot: room protocol.** The app and livekit_bot are the participants of the room of a user. The messages and their schemas (section 8.9) do not depend on LiveKit. LiveKit carries them as text streams and RPC: both keep the order. livekit_bot sends no data packets: Android can deliver them out of order.

| Participant | Identity | Publishes |
| --- | --- | --- |
| The app | The user ID | The audio track `microphone`: Opus, with DTX and redundant audio (RED) as the SDK defaults. RPC calls to livekit_bot. |
| livekit_bot | LIVEKIT_IDENTITY (`voice_code.bot`) | The audio track `speech`, only with the speech side `service`. Text streams to the app. Answers to the RPC calls. |

- The room of a user is `voice_code.<user ID>`. A token of the app allows only its room, with its user ID as identity: join, publish from the source `microphone`, publish data and subscribe.
- The token of livekit_bot allows the room that it joins: join, publish audio, publish data and subscribe. livekit_bot makes a new token for each join.
- A join with an identity that is already in the room ends the earlier participant. Thus a new connection of the user replaces the earlier one (REQ-172, flow 7.10).
- A `.` is not a character of a user ID. Thus no user ID is LIVEKIT_IDENTITY.

| Message | Direction | Carrier | Schema | Description |
| --- | --- | --- | --- | --- |
| Hello | app → livekit_bot | RPC `voice_code.hello` | `Hello` → `Welcome` | The first call after each join. Gives the protocol version and the speech side (REQ-179). The answer gives the conversation. Then livekit_bot sends the start items (flow 7.7). Before Hello, livekit_bot sends no item and plays no audio. |
| Typed command | app → livekit_bot | RPC `voice_code.typed` | `TypedCommand` → `Accepted` | A typed command of the conversation (REQ-177). The answer comes at once. The content items `entry` and `delivery` follow. |
| Command run | app → livekit_bot | RPC `voice_code.run` | `CommandRun` → `Accepted` | Runs a command of the list of the conversation, with its choice and its value (REQ-178). The content item `command_output` gives the output. |
| Playback report | app → livekit_bot | RPC `voice_code.playback` | `PlaybackReport` → `Accepted` | The start or the end of the playback of a speech item (REQ-181). |
| Hold | app → livekit_bot | RPC `voice_code.hold` | `Hold` → `Accepted` | The start or the end of a hold of the speech, e.g. for a phone call of the user (REQ-191, flow 7.14). |
| Replay | app → livekit_bot | RPC `voice_code.replay` | `Replay` → `Accepted` | The start or the stop of the replay of a conversation entry (REQ-193, flow 7.15). |
| Content item | livekit_bot → app | Text stream, topic `voice_code.content` | `ContentItem` | One item in each text stream: `state`, `entry`, `history_end`, `delivery`, `catalog` or `command_output` (REQ-176, REQ-184). |
| Speech item | livekit_bot → app | Text stream, topic `voice_code.speech` | `SpeechItem` | One item in each text stream: `speech` or `sounds` (REQ-180, REQ-182). Only with the speech side `app`. |

- LiveKit keeps the order of the text streams of one sender, but an SDK can give two text streams, or two RPC calls, to its handlers at the same time. Thus no side depends on the arrival order of two streams or of two calls. The receiver puts the content items in the order of `seq`, and the speech items of one output in the order of `index`.
- `seq` is 1 for the first content item of each load and increases by 1 for each sent item, with no gap and no reuse. An item that is not sent takes no number.
- livekit_bot answers each RPC call from the state at the arrival of the call. The playback reports of one output can come in each order: the end of the last item ends the output.
- Each Hello starts the connection again: the Welcome, then the start items with `seq` from 1. A second Hello on the same connection is allowed, e.g. after a reconnect of the SDK of the app, after the error `no_hello`, when the first item of a load did not come, or when livekit_bot joined the room again. A repeated Hello runs no command again and gives the start items of its own load only. The audio track `speech` stays.
- Each accepted Hello gets a load number: `load` of the Welcome. One counter of the process gives the numbers; a number is never used again in the life of the process. Each content item and each speech item carries the `load` of the Hello that was the last one when the item was made. livekit_bot sends no item of an earlier load after a new Hello: a sender of an earlier load stops. The app drops an item whose `load` is not the `load` of its last Welcome.
- A new Hello ends the output that plays or waits for a playback report, as a replaced connection does (REQ-172): the output is not sent again. Its reply is a history entry of the new load. The delivery result of a typed command of an earlier load is not sent; the command is a history entry of the new load.
- The LiveKit server tells livekit_bot the join of a participant some time after the join (about 3 s in the integration test, with no STUN server). LiveKit sends a text stream only to a participant that the sender knows. Thus a Hello can come before the join event of its app. livekit_bot answers it at once and sends the start items when it knows the participant: at once for the first Hello after a join event in the last FRESH_PRESENCE (10 s); else after the next join event, at most JOIN_EVENT_WAIT (10 s) with no known participant and PRESENCE_GRACE (2 s) with an older one. A join event in JOIN_EVENT_WAIT (10 s) after a Hello is the participant of that Hello: it ends no connection. If the start items went before it, livekit_bot writes a WARNING and sends nothing again: the app can have no items, and a new Hello gives them. A second Hello with a known participant can come from an app that replaces it, and the events of the room can come after the Hello. Thus, when the known participant leaves in JOIN_EVENT_WAIT (10 s) after such a Hello, the connection stays and the start items wait for the join event. Without a join event in this time, the connection ends. A repeated Hello of the same app waits PRESENCE_GRACE (2 s) for its start items. A later join event is a new connection: it ends the earlier one and waits for its Hello (flow 7.10).
- The SDK can give a call to livekit_bot after the leave event of its app. livekit_bot then knows an app only from a call, and no leave event comes for it. Thus an app that is known only from a call must get its join event in JOIN_EVENT_WAIT (10 s); each Hello starts this time again. Without the join event, the connection ends, no start item is sent and ROOM_KEEP (60 s) starts.
- While livekit_bot is not in the room, e.g. it leaves a lost room, it refuses each call with `bad_request`: no item can follow a Welcome. The app sends Hello again.
- A new entry waits for its history write before livekit_bot selects its load. Thus an entry that comes with no connection, and whose write ends after the history read of the next Hello, goes out as a new entry of that Hello. An entry that the read holds is not sent again.
- An output that comes before the end of the first load waits for it: an entry waits for `history_end`, the speech waits for the sounds or the track `speech`. When the step does not come in LOAD_WAIT (20 s), or the load ends, the output ends and is not sent. A WARNING tells the timeout. An entry stays in the history.
- The room must take an item in SEND_TIMEOUT (10 s), and an audio part in the length of the part and PLAY_MARGIN (10 s). The playback of an output must end in the length of its audio and PLAY_MARGIN (10 s). The room must take the track `speech` in PUBLISH_TIMEOUT (10 s). Else the connection is lost: livekit_bot writes a WARNING, leaves the room and joins again (flow 7.11). The item is not sent again; an entry stays in the history.
- A speech item that the room did not take ends its output at once: no playback report can come for it.
- Each text of a message of the app and of the Agent Broker that UTF-8 cannot hold, e.g. a half of a surrogate pair, gets the replacement character U+FFFD when it enters.
- An RPC call that livekit_bot refuses gives an RPC error with a code of section 8.9 and a short message. The app shows the message.
- livekit_bot answers each RPC call in RPC_ANSWER_MAX (1 s). Each long work goes on after the answer and gives content items.
- A text stream holds one item of at most 1 MiB. A larger item is not sent: livekit_bot writes a WARNING. An `entry` with a text over ENTRY_TEXT_MAX (256 KiB) is cut, with the mark `(cut)` at the end.
- The mute of the track `microphone` is a track event of LiveKit, not a message (REQ-175). The state item shows it.
- A hold needs a Hello before it. The value that the hold has changes nothing. The answer comes at once; a state item with the new `hold` follows. The hold belongs to the connection: each Hello and each end of the connection ends it. The app sends `voice_code.hold` with `active` true again after each Welcome while its phone call is active.
- At the start of a hold, livekit_bot clears the audio of the track `speech` that waits. With the speech side `app`, the app stops its speech and drops the speech items that it has. livekit_bot forgets the output that waits for its playback reports: a later report for it, also `failed`, changes nothing. The app sends the hold before it stops its speech.
- During a hold, livekit_bot plays no audio and sends no speech item: no output waits for the room or for a playback report. Thus PLAYBACK_REPORT_TIMEOUT (300 s) and PLAY_MARGIN (10 s) do not run. SEND_TIMEOUT (10 s) applies to the content items as before: a room that takes no item is a lost connection, also in a hold.
- The first outputs after a Hello wait for the first load. A hold that comes in this time drops them.
- Sound 1 at the end of the first load comes only when the state is not Speaking.
- A replay needs a Hello before it. The ID is the `id` of a content item `entry`: the ID of the history store. livekit_bot reads the entry from the history store before it answers. A state item with the new `replay` follows. The value `null` tells that the replay ended or was stopped.
- The stop of a replay that does not play or wait changes nothing. At the stop of a replay that plays, livekit_bot clears the audio of the track `speech` that waits. With the speech side `app`, the app stops its speech of the replay.
- A livekit_bot before the version 0.1.3 does not know `voice_code.hold`, and one before 0.2.0 does not know `voice_code.replay`: it refuses the call with `bad_request`. Before 0.2.0, a hold keeps outputs and plays them after its end.
- Without a Hello in HELLO_WAIT (10 s) after the join, livekit_bot writes a WARNING and waits further. It sends nothing.

**livekit_bot: LiveKit server.** livekit_bot is a participant of the LiveKit server through the LiveKit Python SDK. The deployment project of the target host holds the server (section 9.5).

| Use | Description |
| --- | --- |
| Signalling | WebSocket to LIVEKIT_URL (`ws://127.0.0.1:7880`), with a token of livekit_bot for each room. A join without an answer in JOIN_TIMEOUT (15 s) failed. |
| Media | UDP to the media port of the server. ICE over TCP is not used. |
| Tokens | livekit_bot makes all tokens with the API key and the API secret of the server (section 8.5). It calls no server API. |
| Public address | LIVEKIT_PUBLIC_URL (empty) is the address of the signalling for the app, through Caddy. The local file of the host gives it. `LoginResult` gives it to the app. |

- The SDK gives the audio of the app with `AudioStream` at 16 kHz mono, in frames of 10 ms. Silence (DTX), mute and a broken path all give no frames. livekit_bot finds a mute and a loss from the events and the connection state, not from the frames.
- The SDK plays the audio of livekit_bot from `AudioSource`. The source takes only frames with the sample rate and the channels of its creation: SPEECH_RATE (48000 Hz), mono. The voices have other rates, and one output can have parts of different rates: livekit_bot converts each part. At the end of an output it also plays the rest of the resampler; a cut output leaves no rest. One producer task writes the frames. `clear_queue()` stops a playback at once. `wait_for_playout` is a local timer: the end of a playback is an estimate.
- A lone participant keeps a room open. livekit_bot leaves the room of a user ROOM_KEEP (60 s) after its last connection (REQ-171).
- livekit_bot does not use the reconnect of the SDK. When the SDK reports a broken connection, livekit_bot leaves the room and joins again every LIVEKIT_REJOIN (5 s) (flow 7.11).

**Commands: configuration.** The configuration commands of each front end change the files of section 8.4 (REQ-101 to REQ-105).

When a change applies:

- A change by hand applies after a restart of the container.
- A change from a menu applies at once, except for the keys in the table below.
- The process keeps the start values of these keys until it restarts. The menus show when each change applies.

| Container | Keys that apply only after a restart |
| --- | --- |
| process, voice_client, discord_bot, livekit_bot | All keys, except: `discord.text_channel_id`, `discord.command_channel_id`, `discord.allowed_user_ids`, `discord.typed_mode`, `guard.*`, `transcription.agree_below_ms`, `feedback.narration_first_s`, `feedback.narration_interval_s`, `feedback.status_cooldown_s`, `feedback.multilingual.<language>.method`, `outputs.*`, `debug.recording.*`, `history.retention_days`, `agents.chat_list_max`, `watchdog.*`, `logging.levels.*` |

- The voice client refuses a value that stops its next start, e.g. a model name that is not in `models`.

**gustaw_voice_code: command line.**

| Operation | Description |
| --- | --- |
| `run.sh cli` | Host: the command-line mode in a container of the image of the deploy folder: commands on standard input, events on standard output (UI-04). |
| `run.sh qas` | Host: the tests on the target machine in a container of the image of the deploy folder (QAS-001, QAS-002, QAS-014). The report goes to the state folder. Then the bot flow tests of discord_bot (mark `voice`) in a second container of the image. |
| `run.sh download` | Host: only the model download (REQ-077), in a container of the image of the deploy folder. |
| `run.sh test` | Installs the test dependencies in a venv and runs the tests. CI uses it. |

**process, voice_client, discord_bot and livekit_bot: tests.** `run.sh test` of each component runs its tests.

**gustaw_voice_code: release and deploy.** A tag `gustaw_voice_code-vX.Y.Z` builds the image and the deploy bundle (section 9.4). `deploy.sh` of the folder of gustaw_voice_code in the deployment project deploys a release (section 7.4).

### 6.2 Component interfaces

#### 6.2.1 API of voice_client

The API of voice_client is the only entry of a front end. It has no dependency on a front end. It has a shared part and a conversation part. No function exists for one front end only: a need of one front end is an option of a conversation. The implementation selects the names of the operations.

Shared part, one for the process:

| Function | Description |
| --- | --- |
| Start and stop | Loads the models one time. Opens the broker link and the broker stream. Starts the cleanup of the recordings and of the history. Stops them and each conversation. |
| Open a conversation | Takes the front end ID, the user ID, the history option, the administrator flag, an optional reader of the present administrator flag, and the `FrontEnd` of the conversation. Gives the conversation of the key `<front end ID>/<user ID>`: the open one, or a new one. A new conversation reads its entry of the state file. A user ID that is not valid gives an error and no conversation. An open conversation keeps its `FrontEnd` and takes the new administrator flag. |
| Log lines of the agents | Gives each `log` event of the broker stream to the listeners, one time for the process. discord_bot listens for its log channel. |
| Restart | Records that Restart bot ran. The front end that ran the command sends its answer, then ends with RESTART_EXIT_CODE (3). |
| Conversations | Gives the open conversations and their state, e.g. for the health line. |
| Configuration | Reads and sets the keys of all components (section 8.4). |
| Status | The status lines of the process. |
| Sounds | The PCM of sounds 1, 2 and 3. |

Conversation part, one for each conversation:

| Function | Description |
| --- | --- |
| Segmenter | Makes a segmenter for a speaker of the conversation (section 5.1). The front end gives it 16 kHz mono PCM. |
| Utterance | Takes a finished utterance of a speaker as 16 kHz mono PCM. Runs the transcriber, the owner check and the guard, and sends the command with the mode `voice` (section 7.1). |
| Speech while working | Takes the audio of a speaker while the agent works. Speech gives the latest status at once (REQ-037). |
| End sound | Plays sound 2: the front end ended an utterance (REQ-030). |
| Typed command | Takes a text and its mode. Sends it as a command (section 7.2). Gives the delivery events of the command: waiting, accepted, failed with its reason. Gives an output `input` with the mode `text`. |
| Connection | Starts and ends a voice connection of the conversation, with its speech side: `service` or `app` (REQ-179). The start starts a recording (REQ-155). Without a connection, the channel `voice` delivers nothing. The front end calls it when it joins and leaves, e.g. the voice channel or the room. |
| Hold | Starts or ends a hold of the speech of the connection (REQ-190). Each front end can use it; livekit_bot uses it for the app (REQ-191), discord_bot does not use it. During a hold, the channel `voice` plays nothing and makes no speech: it drops each output. The start cancels the playback call of the output that plays, and drops the outputs that wait. The end speaks none of them. The other channels get each output at once. The sender of an output does not wait for the hold. The state is Listening or Working, never Speaking. The end of the connection ends the hold. A hold that starts in the state Speaking gives the next state at once: no sound 1 comes before it. The value that the hold has changes nothing. Without a connection, the call changes nothing. |
| Replay | Starts or stops the replay of a history entry, by its ID (REQ-192). Each front end with a history store can use it; discord_bot has no history store. The start reads the entry of this conversation from the history store, and gives its text as a `reply` to the channel `voice` only. It is refused for an unknown ID, during a hold and without a connection. One replay exists at a time. The stop, a hold and the end of the connection cancel it, also while it waits for the history store or for its turn. Gives the ID of the entry that plays or waits. |
| Commands | Gives the list of the commands of the conversation (REQ-178, UI-02). Runs a command with a choice and a value. Gives the output: lines and the choices of the next step; the choice 0 is Back; no choices means that the command ended. A choice must be a choice of the last output of the same command. A check tells before the run if a run is refused: an unknown command, an unknown choice, or a global command without the administrator flag of the conversation (REQ-167). discord_bot adds the line that tells what to send. |
| Agent and agent chat | Gives the current agent, its state and the current agent chat of the conversation. |
| History | Gives the last HISTORY_LOAD (50) entries of the history of the conversation, the oldest first (REQ-184). Empty without a history store. |
| Start | Reads the entry of the state file, takes the agent session of the current agent and starts the pipeline. The front end calls it one time after the open. After an error, a second call starts again: livekit_bot writes an ERROR and starts the conversation again at the next Hello or typed command. A command that comes before the first start waits for it. When the start fails, each waiting command and each new one fails with the reason `unreachable`, until the next start. |
| Output callbacks | The `FrontEnd` of the conversation gets: the speech and the sounds to play, as one stream of mono PCM parts for each output; the speech items of each output with the speech side `app`, with a callback for the start of the playback; each change of the state; each change of the agent, of its state, of the agent chat, of the latest status, of the hold or of the replay. A cancel of the playback call, or of the call with the speech items, is the start of a hold or the stop of a replay: the front end stops the playback at once. |
| Output channels | The front end gives its own output channels, e.g. the text channel. The voice client adds the channel `voice`, the channel `recording`, and the channel `history` when the history store is on (section 5.1). |

- The front end plays the audio of the output callbacks. It converts the audio to its own format.
- The API gives one output at a time, as a stream of parts. The front end plays the parts without pauses. When the next part is not there yet, it plays silence until the part comes. It reports the end of the playback when the stream ends and its last part was played.
- With the speech side `app`, the API gives the speech items of one output to the front end. The front end returns when the app reports the end of the last item, or when the connection ends. It reports the start of the first item (REQ-181).
- The administrator flag is an option of the conversation. discord_bot gives `true`. livekit_bot gives the flag of the user store, and reads it again at each join, at each call of the app and when a command runs (section 8.8). The conversation asks the reader of the front end for the present flag when an ERROR log line of its current agent comes: livekit_bot reads the user store then. Without a reader, the flag is the last value that the front end gave.
- The command-line mode is a front end of this API too (`cli`).

**Output channels.** An output is one item for the user. Its kind is `reply`, `notice`, `message` (a message of the voice client, section 8.3), `cue` (a status cue), `sound` or `input` (a command of the user as text). An `input` has the mode `voice` (spoken) or `text` (typed). An output channel has an ID, a default gap, and the kinds that it accepts. The voice client gives each output of a conversation to each channel of that conversation that accepts it.

- Each channel delivers one output at a time, in the order of the outputs. An output takes its turn in each channel when it is sent, before the channel does its work for it, e.g. the speech. Thus an output whose speech is ready first does not go first. The channel makes the speech of the next output while the earlier one plays. The turn of an output ends also when the output fails, is dropped or is cancelled.
- The sender of an output can drop it while it waits: `send` takes a function `wanted`. Each channel asks it after the wait for its turn and after the gap. An output that is not wanted any more is not delivered and starts no gap. A delivery that started ends normally.
- `feedback` drops the status cues in this way (`drop_cues`) when the conversation gets a reply, or a notice that ends the work (`command_failed`, `command_dropped`, `lifecycle`). The cue can wait for its speech, for its channel or for the gap; with the speech side `app`, its speech items are not sent. `feedback` also forgets the latest status: no cue of the ended work follows. A cue that plays, or whose speech items the app has, ends first (REQ-033).
- The channel `recording` has no gap: it can hold the line of a cue that the channel `voice` dropped.
- A channel starts an output no earlier than its gap after the end of its last output. The gap is the key `outputs.<ID>.gap_s` (section 8.4), or the default gap of the channel.
- The channel `voice` accepts each kind but `input`. It plays the speech or gives the speech items, as the speech side of the connection says. Without a connection it makes no speech and delivers nothing. When the speech side changes while an output waits for the channel, the channel makes the output again for the new side. During a hold it delivers nothing (function "Hold"). A dropped output is a delivered output for the gap of the channel.
- The text channel of discord_bot (ID `text`) accepts only `reply`, `notice` and an `input` with the mode `voice`; it writes an `input` as a quote block.
- The content channel of livekit_bot (ID `content`) accepts `reply`, `notice` and `input`. It sends each one as a content item `entry` (REQ-176). It sends nothing without a connection.
- The channel `recording` accepts each kind with a text but `input`: the pipeline records each input itself, with its audio.
- The channel `history` accepts `reply`, `notice` and `input`. It writes each one as an entry of the history store (section 8.7). It gives the key of the entry to the output: the generation of the history file and the ID. The content channel sends the ID with the entry.
- A spoken `input` that did not go to the agent has a mark. Its text is the texts of the models. The text channel of discord_bot writes it with `(not sent)` before the text.
- A channel that fails writes a WARNING to the log. The other channels continue.

#### 6.2.2 Internal interfaces

| Component | Interface | Used by |
| --- | --- | --- |
| `settings` | Load the default and local configuration; keys that apply at restart; resolve a path | process `start`, `cli` |
| `config` | Configuration file: get, set, items, save; validators | `settings`, shared API |
| `credentials` | The typed section `credentials`; the one credential store of the process with its preload | process `start`, `cli` |
| `logs` | Logger of a component; set and read levels; setup; handlers; the last lines that go out | all |
| `gitinfo` | Uptime, git commit, version, free memory | shared API |
| `segmenter` | Feed audio, check time; returns an utterance | front end, through the conversation API |
| `transcriber` | Utterance in; text and the detected language out; on request, the speaker identity | pipeline |
| owner check | Accept or reject a transcription result | pipeline |
| `engines` | Voices and voice activity detection; speech of a sentence with parts in other languages | `feedback`, `segmenter` |
| `multilingual` | Sentence and its language in; parts with their languages out | pipeline, `feedback` |
| `guard` | Apply the guard phrase to a text | pipeline |
| `feedback` | Say a text as a stream of parts, as speech items, or as a message key; a sound; status cues | pipeline |
| `sounds` | PCM of sounds 1, 2 and 3 | shared API, `feedback` |
| `resample` | Convert the parts of one output to one sample rate | `audio` of discord_bot, `livekit_sdk` |
| `recording` | Start and end a recording; record an input or an output; delete old recordings | pipeline, conversation API, shared API |
| `speech` | Interfaces of the voices and of the voice activity detection; parts of a sentence | shared API, `engines`, `segmenter` |
| `frontend` | The protocols of a front end start and of a running front end | process `start`, each front end |
| `history` | Add an entry; read the last entries of a conversation; delete old entries | channel `history`, conversation API, shared API |
| `state` | Read and write the entry of one conversation in the state file; migration of the file | agent selection |
| `plan` | Model names and files of each language | shared API, `downloader` |
| broker link | List the agents; control an agent; configuration of an agent; agent chats of a user; create, open and delete an agent session; broker stream callback | agent selection, `commands` |
| agent selection | Current agent and its change; agent session and current agent chat; new or selected agent chat; send a command; wait for a state; event callback | pipeline, `commands`, `cli` |
| `commands` | The command list of a conversation; run a command | conversation API |
| `downloader` | Fetch the model files | process `start` |
| `capture` | Audio sink and audio source for Pycord | `bot` |
| `audio` | Downmix, resample, conversion for Discord | `capture`, `bot` |
| `menus` | Handle a text of the command channel | `bot` |
| `logchannel` | Log handler that sends batches to a channel | `bot` |
| `bot` | Run the bot | discord_bot `frontend` |
| front end start (each front end) | Default file, secret references, checks, start and stop with the shared API | process `start` |
| `login` | Handle `POST /v1/login` | aiohttp server of livekit_bot |
| `tokens` | Make a token for a room, an identity and grants | `login`, `rooms` |
| `users` | Check a user ID and a password; find a user with its administrator flag | `login`, `connection` |
| `rooms` | Join and leave the room of a user; reconnect loop | `login`, `connection`, livekit_bot `frontend` |
| room server (`sdk`) | Join a room; the events of a room; send a text; play audio; leave | `rooms`, `connection` |
| `connection` | Start and end a connection of a user; replace an earlier connection; room events | `rooms`, room server |
| audio in | Attach to the audio track of the app; give frames to the segmenter | `connection` |
| audio out | Publish the track `speech`; play a stream of parts | `connection`, through the `FrontEnd` |
| content sender | Send a content item to the app | `connection`, channel `content` |
| history reader | Send the last entries at a connect | `connection` |
| speech item path | Send the sounds and the speech items; match the playback reports | `connection`, through the `FrontEnd` |
| requests | Handle the RPC methods of section 6.1 | room server |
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
    DB->>VC: end sound
    VC->>DB: sound 2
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
    participant DB as discord_bot
    participant VC as Voice client
    participant AB as Agent Broker
    U->>D: types a message in the text channel
    D->>DB: message
    DB->>VC: typed command (mode TYPED_MODE)
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode TYPED_MODE)
    opt the session is busy
        AB-->>VC: 409 busy, or state working
        VC-->>DB: delivery event: waits in the queue
        DB->>D: reaction ⏳, no time limit
        AB-->>VC: state idle
        VC-->>DB: delivery event: waits no more
        DB->>D: remove ⏳
        VC->>AB: POST .../commands (the same ID)
    end
    loop other reason, up to DELIVERY_TIMEOUT
        AB-->>VC: no connection, 503 agent_unavailable, or state stopped
        VC->>DB: every DELIVERY_NOTICE_INTERVAL: speech of the reason and "please wait, retrying"
        DB->>D: speech in the voice channel
        VC->>AB: POST .../commands (the same ID)
    end
    alt accepted
        AB-->>VC: 202 accepted
        VC-->>DB: delivery event: accepted
        DB->>D: reaction 👍
        AB-->>VC: SSE reply
        VC->>DB: reply as text, and its speech
        DB->>D: text in the text channel, speech in the voice channel
    else DELIVERY_TIMEOUT ends
        VC->>DB: speech of the reason and "command delivery failed"
        DB->>D: speech, no reaction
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
- The session client of the client library tries again every RECONNECT_INTERVAL (5 s). The API of the Agent Broker, section 12, defines it. The key `server.reconnect_s` gives the value to the client library.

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
    participant FE as Front end
    participant VC as Voice client
    participant AB as Agent Broker
    U->>FE: 9 (server configuration)
    FE->>VC: run the command Server configuration
    VC->>AB: GET /agents/{agent}/config
    AB-->>VC: ConfigValues
    VC-->>FE: numbered parameters
    FE-->>U: numbered parameters
    U->>FE: [number] [value]
    FE->>VC: run the command with the choice and the value
    VC->>AB: PUT /agents/{agent}/config/{key}
    AB-->>VC: ConfigSetResult
    VC-->>FE: answer
    FE-->>U: answer
```

- The front end is the command channel of discord_bot or the view Commands of the app. Only an administrator gets this command (REQ-167).
- `{agent}` is the current agent. The server log levels of menu 7 also act on the current agent (REQ-064).

### 7.6 Change of agent

```mermaid
sequenceDiagram
    actor U as User
    participant FE as Front end
    participant VC as Voice client, conversation
    participant AB as Agent Broker
    U->>FE: command 6 (Agent)
    FE->>VC: run the command Agent
    VC->>AB: GET /agents
    AB-->>VC: AgentList
    VC-->>FE: numbered agents
    U->>FE: number and name of an agent
    FE->>VC: run the command Agent with the choice
    VC->>VC: make the new agent the current agent of the conversation, store it in the state file
    VC->>VC: take the stored agent session ID of the conversation for the new agent
    opt a stored agent session ID
        VC->>AB: PUT /agents/{agent}/sessions/{id}/settings (instructions)
        AB-->>VC: Session with its user and its current chat
        opt the user of the agent session is not the user of the conversation
            VC->>AB: DELETE /agents/{agent}/sessions/{id}
            VC->>VC: WARNING with both users, the agent session is gone
        end
    end
    opt no stored agent session ID, or the agent session is gone
        opt AGENT_MODEL of the agent is default
            VC->>AB: GET /agents/{agent}/models
            AB-->>VC: ModelList with DEFAULT_MODEL
        end
        VC->>AB: POST /agents/{agent}/sessions (client CLIENT_ID, user of the conversation, new chat with WORKSPACE and the model, force only for the default)
        AB-->>VC: 201 Session with its current chat
        VC->>VC: store the new agent session ID for the conversation and the agent
    end
    VC->>AB: new session client: GET /agents/{agent}/sessions/{id}/events
    AB-->>VC: state
    VC->>VC: the old session client stays until it expects no more events, then closes
```

- The old session client waits at most OLD_SESSION_WAIT (600 s) for the reply of a running command. It gives no later event.
- When a conversation opens, it takes the agent session of its current agent with the same steps (REQ-142).
- The front end shows the list and sends the choice: the `menus` of discord_bot as text, the app with a touch (UI-02). An unknown name gives an error line and no change.
- The agent session is gone when the Agent Broker answers `404` for the session stream or for a command.
- The other conversations keep their current agents and their agent sessions.

### 7.7 Connect of the app and first load

Login and join:

```mermaid
sequenceDiagram
    actor U as App user
    participant APP as App
    participant CA as Caddy
    participant LB as livekit_bot
    participant LK as LiveKit server
    participant VC as Voice client
    U->>APP: Connect
    APP->>CA: POST /v1/login (LoginRequest), HTTPS
    CA->>LB: POST /v1/login, HTTP
    LB->>LB: check the block, the user ID and the password
    opt livekit_bot is not in the room of the user
        LB->>LK: join the room voice_code.user as LIVEKIT_IDENTITY
        LK-->>LB: joined
    end
    LB-->>CA: 200 LoginResult (public URL, room, identity, token)
    CA-->>APP: 200 LoginResult
    APP->>CA: join the room with the token, WSS
    CA->>LK: signalling, WebSocket
    APP->>LK: publish the track microphone, UDP
    LK-->>LB: join event of the app, track subscribed
    LB->>LB: read the administrator flag from the user store
    LB->>VC: open and start the conversation livekit/user (history store on)
```

First load:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client
    APP->>LK: RPC voice_code.hello (protocol, speech side)
    LK->>LB: RPC voice_code.hello
    LB->>VC: start the connection with the speech side
    LB-->>LK: Welcome (load, conversation, administrator, speech side)
    LK-->>APP: Welcome
    opt the join event of the app did not come yet
        LB->>LB: wait at most JOIN_EVENT_WAIT, or PRESENCE_GRACE with an older participant
        LK-->>LB: join event of the app
    end
    LB->>LK: text streams with this load: catalog, then state
    LB->>VC: last HISTORY_LOAD entries
    VC-->>LB: entries, oldest first
    LB->>LK: one entry item for each entry, then history_end
    opt speech side app
        LB->>LK: speech item sounds (sounds 1, 2 and 3)
    end
    opt speech side service
        LB->>LK: publish the track speech
        LB->>LB: wait at most SUBSCRIBE_WAIT until the app has the track
    end
    VC->>LB: sound 1, state Listening
    LB->>LK: sound 1 (audio or speech item), state
    LK->>APP: each text stream and the track speech, in their order
```

- The LiveKit server carries each message between the app and livekit_bot. Caddy carries the login and the signalling of the app.
- The app sends Hello after each join, also after a rejoin. Each Hello sends the start items again. The app replaces its content with them (flow 7.10).
- The content items of one load have an increasing `seq`, from 1 after each Hello.
- A Hello can come before the join event of its app (section 6.1). Each output waits for the end of the first load, at most LOAD_WAIT (20 s).
- A login gives a new token. The SDK of the app resumes a short break with the same connection, without a login (QAS-003 of the app).

### 7.8 Spoken command through the room, speech on the service

From the utterance to the command:

```mermaid
sequenceDiagram
    actor U as App user
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    participant AS as Audio service
    participant AB as Agent Broker
    U->>APP: speaks
    APP->>LK: audio of the track microphone, Opus over UDP
    LK->>LB: audio of the track microphone
    LB->>LB: AudioStream 16 kHz mono, segmenter of the user, end of the utterance
    LB->>VC: end sound, then the utterance
    VC->>LB: sound 2, state Working
    LB->>LK: sound 2 on the track speech, content item state
    LK->>APP: sound 2, content item state
    VC->>AS: POST /v1/audio/transcriptions
    AS-->>VC: result
    VC->>VC: owner check, guard
    VC->>LB: output input (mode voice)
    LB->>LK: content item entry (spoken)
    LK->>APP: content item entry (spoken)
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode voice)
    AB-->>VC: 202 accepted
    VC->>LB: sound 3
    LB->>LK: sound 3 on the track speech
    LK->>APP: sound 3
```

From the reply to the speech:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    participant AB as Agent Broker
    AB-->>VC: SSE reply
    VC->>VC: history entry of the reply
    VC->>LB: output reply
    LB->>LK: content item entry (reply)
    LK->>APP: content item entry (reply)
    VC->>LB: speech parts of the reply, state Speaking
    LB->>LK: speech on the track speech, content item state
    LK->>APP: speech, content item state
    LB->>VC: end of the playback
    VC->>LB: sound 1, state Listening
    LB->>LK: sound 1, content item state
    LK->>APP: sound 1, content item state
```

- The status cues and the messages go the same way as the speech of the reply. They are no content entries. The latest status is a field of the state item.
- The history channel writes the input and the reply also when the connection ends before them (QAS-018).
- The end of the playback is an estimate of the SDK of livekit_bot (`wait_for_playout`), not a report of the app.

### 7.9 Spoken command through the room, speech on the app

The speech items:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    participant AB as Agent Broker
    Note over APP,VC: the utterance and the command as in flow 7.8
    AB-->>VC: SSE reply
    VC->>LB: output reply
    LB->>LK: content item entry (reply)
    LK->>APP: content item entry (reply)
    VC->>VC: cut into sentences, parts in another language
    VC->>LB: speech items of the output
    LB->>LK: speech item 0, then speech item 1 (last)
    LK->>APP: speech items 0 and 1, in their order
```

The playback reports:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    APP->>APP: speech engine of the app speaks item 0
    APP->>LK: RPC voice_code.playback (item 0, started)
    LK->>LB: playback report
    LB->>VC: start of the playback
    APP->>LK: RPC voice_code.playback (item 0, ended)
    LK->>LB: playback report
    APP->>APP: speech engine of the app speaks item 1
    APP->>LK: RPC voice_code.playback (item 1, started), then (item 1, ended)
    LK->>LB: playback reports
    LB->>VC: end of the playback
    VC->>VC: wait OUTPUT_GAP
    VC->>LB: sound 1 as a speech item
    LB->>LK: speech item sound 1
    LK->>APP: speech item sound 1
    APP->>LK: RPC voice_code.playback (started, then ended)
    LK->>LB: playback reports
```

- The app reports the start and the end of each speech item. The start of the first item and the end of the last item go to the conversation.
- The voice client makes no audio for the conversation. livekit_bot publishes no track `speech`.
- The app plays a sound from the audio that it got at the connect (REQ-182).
- No report of the end in PLAYBACK_REPORT_TIMEOUT (300 s) ends the output with a WARNING (REQ-180).

### 7.10 Connection replaced by a second device

```mermaid
sequenceDiagram
    participant A1 as App on device 1
    participant A2 as App on device 2
    participant CA as Caddy
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    Note over A1,VC: device 1 is connected, a command of the conversation runs
    A2->>CA: POST /v1/login
    CA->>LB: POST /v1/login
    LB-->>CA: 200 LoginResult
    CA-->>A2: 200 LoginResult
    A2->>CA: join with the same identity, WSS
    CA->>LK: signalling, WebSocket
    LK-->>CA: disconnect device 1, reason duplicate identity
    CA-->>A1: disconnected, reason duplicate identity
    LK-->>LB: participant of device 1 left, participant of device 2 joined
    LB->>VC: end the connection of device 1
    VC->>VC: end a waiting output of device 1, end the recording
    A1->>A1: show replaced by another device, no rejoin
    A2->>LK: RPC voice_code.hello
    LK->>LB: RPC voice_code.hello
    LB->>VC: start the connection of device 2
    LB-->>LK: Welcome, then the start items of flow 7.7
    LK-->>A2: Welcome and the start items
    Note over VC,A2: the running command continues, its reply goes to device 2
```

- The conversation stays the same. Its agent session and its running command continue (REQ-172).
- The order of the Hello of device 2, the leave of device 1 and the join event of device 2 can differ: section 6.1 gives the behaviour.
- A join with an identity in the room ends the earlier participant: verified with LiveKit server 1.14.0 and two clients of the Python SDK (integration test of 2026-12-15).

### 7.11 Reconnect of livekit_bot after a restart of the LiveKit server

```mermaid
sequenceDiagram
    participant APP as App
    participant CA as Caddy
    participant LK as LiveKit server
    participant LB as livekit_bot, room link
    participant VC as Voice client
    LK--xLB: the connection of each room breaks
    LK--xAPP: the connection ends
    LB->>LB: leave each room at the first break, do not wait for the SDK
    LB->>VC: end the connection of each conversation
    loop every LIVEKIT_REJOIN, no limit, for each room of the list
        LB->>LK: join the room
        LK--xLB: refused, the server is down
    end
    LB->>LK: join the room
    LK-->>LB: joined
    alt the room is not in the list any more
        LB->>LK: leave the room
    else the room is in the list
        APP->>CA: POST /v1/login
        CA->>LB: POST /v1/login
        LB-->>CA: 200 LoginResult
        CA-->>APP: 200 LoginResult
        APP->>CA: join the room with the token, WSS
        CA->>LK: signalling, WebSocket
        LK-->>LB: join event of the app, new track
        LB->>LB: attach the audio stream of the new track
        APP->>LK: RPC voice_code.hello
        LK->>LB: RPC voice_code.hello
        LB->>VC: start the connection of the conversation
    end
```

- The list of the rooms holds each room with a connection or a login in the last ROOM_KEEP (60 s).
- The room link does not use the reconnect of the SDK for an outage. The SDK gives up after about 50 s. When the SDK reports a broken connection, livekit_bot leaves the room at once.
- After a restart of the process the list is empty: livekit_bot is in no room until a login. When the process ends cleanly (Restart bot, SIGTERM), livekit_bot leaves each room first. The app sees that livekit_bot left and logs in again.
- ROOM_KEEP (60 s) can remove a room from the list during the outage. The next login joins it again.
- One join of a room runs at a time: two joins with one identity end each other. A login waits for an open join of its room.
- A login during the outage gives `503` `unavailable` (REQ-187).

### 7.12 Switch of the agent chat

```mermaid
sequenceDiagram
    actor U as User
    participant FE as Front end
    participant VC as Voice client, conversation
    participant AB as Agent Broker
    U->>FE: command 11 (Chats)
    FE->>VC: run the command Chats
    VC->>AB: GET /agents/{agent}/chats?user={user of the conversation}
    AB-->>VC: ChatList
    VC-->>FE: numbered agent chats, the last changed first, the current one marked
    U->>FE: number of an agent chat
    FE->>VC: run the command Chats with the choice
    VC->>AB: POST /agents/{agent}/sessions/{id}/chat (chat ID)
    alt accepted
        AB-->>VC: Session with the new current chat
        AB-->>VC: SSE event chat
        VC-->>FE: line with the new agent chat, new state
    else 409 busy or chat_in_use, or 404 not_found
        AB-->>VC: ErrorResponse
        VC-->>FE: line with the reason, no change
    end
```

- The agent session and its ID stay. The next command of the conversation goes to the selected agent chat (REQ-189).

### 7.13 Failed login and block

The block of an address:

```mermaid
sequenceDiagram
    participant APP as App
    participant CA as Caddy
    participant LB as livekit_bot, login endpoint
    participant US as User store
    APP->>CA: POST /v1/login (user, wrong password)
    CA->>LB: POST /v1/login, X-Forwarded-For with the address of the app
    LB->>LB: Caddy is a trusted proxy: the address is the last one of the header
    LB->>LB: the address is not blocked, the user ID is not limited
    LB->>US: check the user ID and the password
    US-->>LB: no
    LB->>LB: count a failed login of the address and of the user ID
    LB-->>CA: 401 invalid_login
    CA-->>APP: 401 invalid_login
    Note over APP,LB: the failed login number LOGIN_ATTEMPTS_MAX of the address in LOGIN_WINDOW
    LB->>LB: block the address for LOGIN_BLOCK, WARNING in the log
    LB-->>CA: 401 invalid_login
    CA-->>APP: 401 invalid_login
    APP->>CA: POST /v1/login (each user, also the right password)
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB-->>CA: 429 blocked, Retry-After
    CA-->>APP: 429 blocked, Retry-After
    Note over APP,LB: after LOGIN_BLOCK
    APP->>CA: POST /v1/login (user, right password)
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB->>US: check
    US-->>LB: yes
    LB->>LB: the address is a known address of the user ID
    LB-->>CA: 200 LoginResult
    CA-->>APP: 200 LoginResult
```

The limit of a user ID, with failed logins from many addresses:

```mermaid
sequenceDiagram
    participant APP as Apps at many addresses
    participant CA as Caddy
    participant LB as livekit_bot, login endpoint
    participant US as User store
    Note over APP,LB: the failed login number LOGIN_USER_ATTEMPTS_MAX of the user ID in LOGIN_WINDOW
    LB->>LB: limit the user ID for LOGIN_BLOCK, WARNING in the log
    APP->>CA: POST /v1/login (user, each password), from an address that is not known
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB-->>CA: 429 blocked, Retry-After
    CA-->>APP: 429 blocked, Retry-After
    APP->>CA: POST /v1/login (user, right password), from a known address of the user ID
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB->>US: check
    US-->>LB: yes
    LB-->>CA: 200 LoginResult
    CA-->>APP: 200 LoginResult
```

The answer to a login in each state (section 6.1):

| State | Login | Answer |
| --- | --- | --- |
| No block and no limit | Each user ID from each address | The check of the user store: `200` or `401` |
| The address A is blocked | Each user ID from A, also with the right password | `429` |
| The address A is blocked | Each user ID from another address | The check of the user store |
| The user ID U is limited | U from an address that is no known address of U, also with the right password | `429` |
| The user ID U is limited | U from a known address of U | The check of the user store; a failed login counts for the address |
| The user ID U is limited | Another user ID from each address | The check of the user store |
| Each state | A login with no known address of the client (section 6.1) | No block of an address applies and no address is counted. `429` when its user ID is limited, else the check of the user store |

What a person gets:

| Person | Result |
| --- | --- |
| A stranger guesses from one address, fast or one try each 15 s | The address is blocked after LOGIN_ATTEMPTS_MAX (5) failed logins. The user logs in from each other address. |
| A stranger and the user have the same address, e.g. one NAT | The block of the address refuses the user too, for LOGIN_BLOCK (30 min). |
| The user types a wrong password LOGIN_ATTEMPTS_MAX (5) times in LOGIN_WINDOW (30 min) | The address of the user is blocked. A login from another address works. |
| Strangers guess the password of one user ID from many addresses | The user ID is limited after LOGIN_USER_ATTEMPTS_MAX (20) failed logins. The user logs in only from a known address. |

- The counts, the blocks, the limits and the known addresses live in the memory of the process. A restart of the process clears them.
- A connection that exists continues during a block and during a limit.

### 7.14 Hold of the speech during a phone call

The start of the hold and an output during it, with the speech side `service`:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    participant AB as Agent Broker
    Note over APP,VC: a reply plays, the state is Speaking
    APP->>LK: RPC voice_code.hold (active true)
    LK->>LB: hold (active true)
    LB->>VC: hold of the conversation starts
    VC->>LB: cancel of the playback of the reply
    LB->>LK: clear the audio of the track speech
    VC->>VC: drop the reply, state Listening, no sound 1
    VC->>LB: state Listening, hold true
    LB->>LK: Accepted, content item state
    LK->>APP: Accepted, content item state
    AB-->>VC: SSE notice (background result)
    VC->>LB: output notice
    LB->>LK: content item entry (notice)
    LK->>APP: content item entry (notice)
    VC->>VC: drop the speech of the notice, no speech is made
```

The end of the hold:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    APP->>LK: RPC voice_code.hold (active false)
    LK->>LB: hold (active false)
    LB->>VC: hold of the conversation ends
    VC->>LB: state Listening, hold false
    LB->>LK: Accepted, content item state
    LK->>APP: Accepted, content item state
```

- The hold is the operation "Hold" of the conversation API (section 6.2.1). The channel `voice` of the conversation does the work (REQ-190).
- With the speech side `app`, the conversation cancels the wait for the playback reports in place of the audio. The app stops its speech itself (REQ-191).
- The content items of the entries go to the app during the hold, as in flow 7.8. Only the speech is dropped.
- A Hello or the end of the connection ends the hold. The app sends the hold again after each Welcome while the call is active. The speech waits for the first load (section 6.1): thus nothing is played before this hold.

### 7.15 Replay of an entry

With the speech side `service`, while no other output plays:

```mermaid
sequenceDiagram
    participant APP as App
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as Voice client, conversation
    participant HS as History store
    APP->>LK: RPC voice_code.replay (entry, active true)
    LK->>LB: replay (entry, active true)
    LB->>VC: start the replay
    VC->>HS: read the entry of the conversation
    HS-->>VC: text and language
    VC->>LB: state Speaking, replay is the ID
    LB->>LK: Accepted, content item state
    LK->>APP: Accepted, content item state
    VC->>VC: wait for the turn and OUTPUT_GAP, make the speech
    VC->>LB: audio of the entry
    LB->>LK: audio in the track speech
    LK->>APP: audio of the entry
    alt the playback ends
        VC->>LB: replay is null
    else the app stops it
        APP->>LK: RPC voice_code.replay (entry, active false)
        LK->>LB: replay (entry, active false)
        LB->>VC: stop the replay
        VC->>LB: cancel of the playback, replay is null
        LB->>LK: clear the audio of the track speech
    end
    LB->>LK: content item state
    LK->>APP: content item state
    VC->>LB: sound 1, then state Listening
```

- An unknown ID gives the RPC error `unknown_entry`. A hold gives the RPC error `speech_off`.
- A reply that comes during the replay waits for its end. Its entry goes to the app at once.

## 8. Data model

### 8.1 State of the voice client

Shared state of the process:

| Item | Where | Content |
| --- | --- | --- |
| Loaded models | memory | The Piper voices of SENTENCE_VOICES, the word frequencies of each language, the Silero model |
| Log buffer | memory | Up to LOG_BUFFER_LINES (500) lines that wait for the log channel, and the counts of the dropped lines |
| Open conversations | memory | The conversation of each key |
| Login counts, blocks and limits | memory, livekit_bot | The times of the failed logins of each address and of each user ID in LOGIN_WINDOW (30 min), the end of each block and of each limit, for at most LOGIN_TRACKED_MAX (100000) addresses and as many user IDs. The last LOGIN_KNOWN_ADDRESSES_MAX (20) known addresses of each user ID |
| Rooms | memory, livekit_bot | The rooms that livekit_bot must be in, with the time of the last connection |

State of each conversation:

| Item | Where | Content |
| --- | --- | --- |
| Key and user | memory | `<front end ID>/<user ID>` and the user ID |
| Options | memory | The history store on or off; the administrator flag; the speech side of the connection |
| Hold | memory | The hold of the speech of the connection, on or off |
| Replay | memory | The ID of the history entry that is replayed or waits for it, or none |
| Connection | memory | No connection, or a voice connection with its speech side |
| Conversation state | memory | Listening, Working or Speaking |
| Current language | memory | The language of the last reply, at start DEFAULT_LANGUAGE (`en`) |
| Latest status | memory | The last `status` event of the agent session |
| Current agent | state file | The name of the current agent of the conversation |
| Agent session IDs | state file | One agent session ID for each agent that the conversation used |
| Current agent chat | memory | The current agent chat of the agent session of the current agent: its ID, title, workspace and model |
| Session clients | memory | The session client of the current agent; for a short time after a change of agent, also the old one |
| Current recording | memory | The folder of the recording of the voice connection, or none |
| Waiting output | memory | With the speech side `app`: the speech items of the output that waits for its playback reports |

**State file.** The JSON file `state/agents.json` in the state folder (section 8.6):

```json
{
  "version": 2,
  "conversations": {
    "discord/<user ID>": {"agent": "claude", "sessions": {"claude": "<agent session ID>"}},
    "livekit/<user ID>": {"agent": null, "sessions": {}}
  }
}
```

| Field | Content |
| --- | --- |
| `version` | `2`. A file without `version` is of version 1. |
| `conversations` | An object with one entry for each conversation key |
| `conversations.<key>.agent` | The current agent of the conversation; `null` for AGENT |
| `conversations.<key>.sessions` | The agent session ID of each agent of the conversation, by the name of the agent |

- A write changes only the entry of one conversation. It locks the file `state/agents.json.lock`, reads the file, changes the entry, writes a temporary file and replaces the file. Thus two processes, e.g. the service and the command-line mode, do not lose an entry.
- Migration of version 1: the file holds `agent` and `sessions` at the top level. The first open of the conversation `discord/<DISCORD_USER>` takes them as its entry. The same write removes them and writes `version` 2. Until then, each write keeps them.
- A file that is not readable starts empty, with a WARNING, as before.

### 8.2 Message schemas

The Agent Broker owns the message schema: `messages.schema.json` (API of the Agent Broker, section 8.2). Voice Code keeps no copy. The client library of the Agent Broker reads the file from its installed package. A message that does not agree with its schema is an error.

Notice kinds of the session stream that the voice client handles:

| Kind | Meaning |
| --- | --- |
| `lifecycle` | The session started, was resumed, is new, stopped, crashed, or was interrupted. |
| `command_failed` | A command ended with an error result. `text` holds the error text of the agent. |
| `command_dropped` | The agent dropped the open command. |
| `background_result` | The result of a turn that the agent started itself while no command was open, e.g. after a background task. It has no `command_id`. |

Each notice has the `language` that the Agent Broker gives. A notice of the agent session of a conversation goes to each output channel of that conversation that accepts notices. A `lifecycle` notice of the broker stream goes to each conversation with that current agent.

The event `chat` of the session stream gives the new current agent chat of the agent session (section 6.1). It goes to no output channel. livekit_bot sends a new state item (REQ-176).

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

Each component has a committed default file with its own sections. The host has one local file for all (REQ-101):

- The default values: `config/config.yaml` of each component, committed, in the image. Each section belongs to one component.
- The local values: `local.yaml` in the configuration folder `${HOST_CONFIG_HOME}/gustaw_voice_code/` of the process user, on the host (section 8.6). It holds only the keys that differ from the defaults, for all components. The configuration commands write only this file (REQ-103). The owner can edit it by hand.

At start, the process merges the default files of all components. The local values replace the defaults of the same keys. A local key that no default file has gets a WARNING and is not used (REQ-105). A relative path starts at the configuration folder. The files hold no secrets. The default files name no vault and no system of the vault. The local file of the host names the vault and the system of each secret. The committed default files `config/config.yaml` of each component are the reference.

| Section | Component | Content |
| --- | --- | --- |
| `discord` | discord_bot | Guild ID; IDs of the voice, text, log and command channels; ALLOWED_USERS (the owner), TYPED_MODE (`text`), DISCORD_USER (empty); the system and the environment variable of the Discord bot token |
| `watchdog` | discord_bot | HEARTBEAT (60 s), VOICE_REJOIN (10 s) |
| `segmenter` | voice_client | VAD_THRESHOLD (0.3), SILENCE_TIMEOUT (2000 ms), POST_SPEECH_AUDIO (150 ms), MIN_UTTERANCE (250 ms), MAX_UTTERANCE (90000 ms). discord_bot reads SILENCE_TIMEOUT through the API for the end of the Discord frames. |
| `guard` | voice_client | GUARD_ENABLED (false), GUARD_PHRASE (`do it`) |
| `language` | voice_client | DEFAULT_LANGUAGE (`en`). SUPPORTED_LANGUAGES (`en`, `pl`) has no key. |
| `transcription` | voice_client | AUDIO_SERVICE_URL (`http://127.0.0.1:38445`), TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`), VOCABULARY_PROMPT, AGREE_BELOW (1000 ms) |
| `vad` | voice_client | The Silero model |
| `feedback` | voice_client | VOICES of each language, SPEECH_THREADS (4), MULTILINGUAL_METHOD and SENTENCE_VOICES of each sentence language, NARRATION_FIRST (3 s), NARRATION_INTERVAL (15 s), STATUS_COOLDOWN (10 s) |
| `outputs` | voice_client | OUTPUT_GAP of each output channel, by channel ID: `voice` (1 s), `text` (0 s) |
| `debug` | voice_client | Options for debugging: RECORDING_ENABLED (true), RECORDING_RETENTION (30 days), RECORDING_STORAGE_MAX (500 MB) |
| `history` | voice_client | HISTORY_RETENTION (30 days), HISTORY_LOAD (50 entries). The section belongs to voice_client: a section has one owner. livekit_bot reads HISTORY_LOAD through the API. |
| `logging` | voice_client | The level of each component of all components: LOG_LEVEL (INFO). It selects the lines that go to the log channel. |
| `models` | voice_client | Each model: a Hugging Face repository with a fixed revision and an optional list of its files, or a list of file URLs with SHA-256 |
| `credentials` | voice_client | VAULT, CREDENTIALS_SOCKET, and the system, the key and the environment variable of each secret of voice_client. The local file gives VAULT, CREDENTIALS_SOCKET and the systems. A front end keeps the references of its secrets in its own section. |
| `server` | voice_client | BROKER_URL (`https://localhost:38443`), the certificate of the Agent Broker, the reconnect interval, CLIENT_ID (`voice_code`) |
| `agents` | voice_client | AGENT (`claude`), WORKSPACE (`voice_code_workspace`), AGENT_MODEL (`default`), and a mapping of agent names to the workspace or the model of an agent that differs; SYSTEM_PROMPT and AGENT_KITS; CHAT_LIST_MAX (20) |
| `frontends` | process | DISCORD_ENABLED (true), LIVEKIT_ENABLED (false) |
| `livekit` | livekit_bot | LIVEKIT_URL (`ws://127.0.0.1:7880`), LIVEKIT_PUBLIC_URL (empty), TOKEN_TTL (60 s), ROOM_KEEP (60 s), LIVEKIT_REJOIN (5 s), PLAYBACK_REPORT_TIMEOUT (300 s); `livekit.api_key` and `livekit.api_secret`: the system, the key and the environment variable of the API key and of the API secret of the LiveKit server. With livekit_bot on, an empty LIVEKIT_PUBLIC_URL or one that is not a `wss://` address stops the start. |
| `login` | livekit_bot | LOGIN_LISTEN (`127.0.0.1`), a list, LOGIN_PORT (38447), LOGIN_ATTEMPTS_MAX (5), LOGIN_USER_ATTEMPTS_MAX (20), LOGIN_BLOCK (30 min), LOGIN_TRUSTED_PROXIES (empty), a list of addresses or networks. A value that is no address and no network stops the start. |
| `users` | livekit_bot | USER_STORE_PROVIDER (`file`), USERS_FILE (`users.yaml`) |
| The implementation selects it | voice_client | SEGMENTER_PROVIDER (`silero`), OWNER_IDENTITY (empty), OWNER_FILTER_ENABLED (false) |

### 8.5 Secrets

The process gets its secrets from the credential store of maya-auth. Each process has one store and one preload:

- At the start, the process makes the store with `CredentialStoreFactory.default` and CREDENTIALS_SOCKET.
- The preload reads each secret of `credentials.secrets` one time, by VAULT, the system and the key. Each front end that is on adds its secrets: discord_bot the Discord bot token, livekit_bot the API key and the API secret of the LiveKit server.
- The store asks its sources in this order: the credential daemon at CREDENTIALS_SOCKET, the vault, the environment variable of the secret or the file of `<variable>_FILE`.
- A missing secret stops the start. The error goes to the log.
- The local file must give the system of each secret, also when the environment variable gives the value. An empty system, the committed default, stops the start.
- Later reads give the preloaded value. Each caller calls `get_secret` of the store with VAULT and the system and the key of a typed secret reference.

| Secret | Vault key | Environment variable | Used by |
| --- | --- | --- | --- |
| Discord bot token | `token` | `GUSTAW_VOICE_CODE_DISCORD_BOT_TOKEN` | discord_bot |
| Login of the Agent Broker | `username`, `password` | `GUSTAW_VOICE_CODE_BROKER_USERNAME`, `GUSTAW_VOICE_CODE_BROKER_PASSWORD` | voice_client |
| Hugging Face token | `token` | `GUSTAW_VOICE_CODE_HF_TOKEN` | `downloader` of voice_client |
| API key and API secret of the LiveKit server (`livekit.api_key`, `livekit.api_secret`) | `api_key`, `api_secret` | `GUSTAW_VOICE_CODE_LIVEKIT_API_KEY`, `GUSTAW_VOICE_CODE_LIVEKIT_API_SECRET` | `tokens` of livekit_bot |

- The vault holds only the secrets of gustaw_voice_code. It shares no system with another service. The login of the Agent Broker is a copy of the login in the vault of the Agent Broker. The API key and the API secret are a copy of the keys of the LiveKit server: the owner makes them one time and puts them into both places (section 9.5).
- The passwords of the user store are no secret of the vault. They are in USERS_FILE (`users.yaml`) as plain text (section 8.8). This is an accepted exception ([#44](https://github.com/npstash/gustaw_voice_code/issues/44)).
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
| `users.yaml` | `${HOST_CONFIG_HOME}/gustaw_voice_code/` | The user store of the provider `file` (section 8.8). Mode 640, owner the service user. Not in git |
| `state/agents.json` | `${HOST_STATE_HOME}/gustaw_voice_code/` | JSON: the current agent and the agent session IDs of each conversation (section 8.1) |
| `state/history.sqlite` | `${HOST_STATE_HOME}/gustaw_voice_code/` | The history store of all conversations (section 8.7). Mode 0600 |
| `state/history.sqlite.damaged-<UTC yyyymmdd-HHMMSS>` | `${HOST_STATE_HOME}/gustaw_voice_code/` | A damaged history file (section 8.7). The process does not read or delete it |
| `recordings/` | `${HOST_STATE_HOME}/gustaw_voice_code/` | The recordings, one folder for each recording (section 5.1, REQ-155) |
| `sessions/` | `${HOST_STATE_HOME}/gustaw_voice_code/` | The recordings of earlier versions. The cleanup deletes them by age (REQ-157) |
| `models/` | `${HOST_CACHE_HOME}/gustaw_voice_code/` | The model files of the downloader, one folder for each model |

### 8.7 History store

One SQLite file `state/history.sqlite` in the state folder holds the history of all conversations (REQ-183). Only conversations with the history store write to it. The file uses the write-ahead log. One writer thread of the process writes; a read runs in its own connection.

```mermaid
erDiagram
    ENTRY {
        integer id PK "increasing, the order of the entries"
        text conversation "the key of the conversation"
        text time "UTC, ISO 8601 with milliseconds"
        text kind "spoken, not_sent, typed, reply or notice"
        text text "the text of the entry"
        text original "the transcription before the guard, the texts of the models, or null"
        text language "the language of the text, or null"
        text notice_kind "notice only: the notice kind of section 8.2"
        text agent "the current agent at the time of the entry"
        text agent_session "the agent session ID"
        text agent_chat "the agent chat ID, or null"
        text command_id "the command ID, or null"
    }
    META {
        text key PK "schema_version"
        text value "1"
    }
```

- An index on `conversation` and `id` gives the last entries of a conversation.
- `text` of a reply and of a notice is the text that the Agent Broker gave, not changed. This is the original text (QAS-018).
- A read gives the last HISTORY_LOAD (50) entries of one conversation, the oldest first.
- The cleanup deletes the entries with a `time` older than HISTORY_RETENTION (30 days).
- When SQLite tells that the file is damaged or no database, the store gives it the name `history.sqlite.damaged-<UTC yyyymmdd-HHMMSS>`, writes an ERROR and starts a new file. The write runs again in the new file. The IDs of the new file start again: each new file gives the store a new generation in the process. The content channel compares the IDs of one generation only. Another error, e.g. a full disk, does not move the file.
- The file has the mode 0600. Only a write makes the file: a read opens it without the right to make it. The history goes to no other system than the app of its user.

### 8.8 User store file

The provider `file` reads USERS_FILE (`users.yaml`) in the configuration folder (section 8.6). `local.yaml` selects only the provider (USER_STORE_PROVIDER).

```yaml
users:
  <user ID>:
    password: "<password>"
    administrator: true
```

| Key | Content |
| --- | --- |
| `users` | An object with one entry for each user, by the user ID |
| `users.<user ID>` | A user ID of 1 to 32 characters of `a-z`, `0-9`, `_` and `-` |
| `users.<user ID>.password` | The password as plain text, at least PASSWORD_MIN (8 characters) |
| `users.<user ID>.administrator` | Optional, default `false`. `true` gives the global commands, and an ERROR log line of the current agent as a status (REQ-167). No log line goes to the app as a log line |

- The file has the mode 640. Its owner is the service user. It is not in git. A file that each user of the host can read gives a WARNING at a read of a changed file, at most one time in USER_STORE_ERROR_REPEAT (60 s).
- The deployment project keeps a copy with `<SECRET>` in place of each password.
- The provider reads the file again at the next use when its modification time or its size changed. A file that is not valid, e.g. no YAML or no UTF-8, gives `503` `unavailable` and an ERROR in the log; the provider keeps no earlier content. This applies to each error of the YAML library.
- An ERROR gives only the class of the error, its line and its column. It never gives a text of the file: the text can hold a password. The same ERROR comes again after USER_STORE_ERROR_REPEAT (60 s) at the earliest.
- A user with a password shorter than PASSWORD_MIN (8 characters) is not valid: the provider writes an ERROR with the number of the entry and skips the user. A password that UTF-8 cannot hold is not valid too.
- livekit_bot reads the administrator flag at each join of the app, at each call of the app and again when a command runs. Thus a removed flag applies at once to an open connection.
- livekit_bot refuses each call of a deleted user at once with `not_allowed`. It checks the user of each app in the room every USER_CHECK (5 s). After USER_MISSES (2) checks in a row without the user, it leaves the room. One miss is not enough: the file can be half-written while someone edits it. No login is possible. The conversation and its history stay.
- While the file is not valid, a connection stays, but no user has a global command.
- A changed password applies at the next login. It does not end a connection.

### 8.9 Room messages

The schemas of the login endpoint and of the room protocol (section 6.1). Each message is a JSON object, UTF-8. A field with `?` can be missing or `null`. A message with an unknown field is valid: the receiver ignores the field. A message with a missing required field or a wrong type is refused.

**Login endpoint:**

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `LoginRequest` | `user` | string | The user ID |
| | `password` | string | The password |
| `LoginResult` | `url` | string | LIVEKIT_PUBLIC_URL (empty): the address of the signalling for the app |
| | `room` | string | The room of the user: `voice_code.<user ID>` |
| | `identity` | string | The user ID |
| | `token` | string | The token of the app (section 6.1) |
| | `expires_in_s` | integer | TOKEN_TTL (60 s): the time in which a join is possible |
| `LoginError` | `error` | string | `bad_request`, `invalid_login`, `blocked` or `unavailable` |
| | `message` | string | A short text for the user |
| | `retry_after_s` | integer? | `blocked` only: the seconds until the end of the block |

**Calls of the app (RPC payloads and answers):**

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `Hello` | `protocol` | integer | The version of the room protocol: `1` |
| | `speech_side` | string? | `service` or `app`; missing gives `service` (REQ-179) |
| | `app_version` | string? | The version of the app, for the log |
| `Welcome` | `protocol` | integer | `1` |
| | `load` | integer | The load number of this Hello (section 6.1) |
| | `conversation` | string | The key of the conversation, `livekit/<user ID>` |
| | `user` | string | The user ID |
| | `administrator` | boolean | The user gets the global commands (REQ-167) |
| | `speech_side` | string | The speech side of the connection |
| `TypedCommand` | `request` | string | An ID that the app makes, 1 to 64 characters |
| | `text` | string | The text of the command |
| `CommandRun` | `request` | string | An ID that the app makes, 1 to 64 characters |
| | `command` | string | The ID of a command of the catalog |
| | `choice` | integer? | The number of a choice of the last output of this command |
| | `value` | string? | The value of the choice, e.g. a log level or a configuration value |
| `PlaybackReport` | `output` | string | The output ID of the speech item |
| | `index` | integer | The index of the speech item |
| | `event` | string | `started`, `ended` or `failed`; `failed` counts as `ended` and gives a WARNING. A report for an output that a hold stopped changes nothing |
| `Hold` | `active` | boolean | `true` starts the hold of the speech, `false` ends it |
| `Replay` | `entry` | integer | The `id` of a content item `entry`, at least 1 |
| | `active` | boolean | `true` starts the replay, `false` stops it |
| `Accepted` | `request` | string? | The ID of the call; `null` for a playback report, a hold and a replay |

RPC errors of livekit_bot:

| Code | Name | Meaning |
| --- | --- | --- |
| 2001 | `bad_request` | The payload does not agree with its schema, the caller is not the user of the room, or livekit_bot is not in the room |
| 2002 | `no_hello` | A call other than Hello before Hello, e.g. a hold |
| 2003 | `unsupported_protocol` | The protocol version of Hello is not `1` |
| 2004 | `not_allowed` | A global command of a user that is not an administrator, or a call of a user that does not exist any more |
| 2005 | `unknown_command` | The command ID or the choice is not in the catalog of the conversation |
| 2006 | `unknown_entry` | The history of the conversation has no text with the ID of the replay |
| 2007 | `speech_off` | A replay during a hold |

**Content items** (topic `voice_code.content`). Each item has the fields of the envelope and the fields of its type:

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| Envelope | `type` | string | The type of the item |
| | `load` | integer | The load number of the Hello of the item (section 6.1) |
| | `seq` | integer | 1 for the first item of a load, then +1 for each item, with no gap: the receiver puts the items in this order |
| | `time` | string | UTC, ISO 8601 with milliseconds: the time of the event |
| `state` | `state` | string | `Listening`, `Working` or `Speaking` |
| | `muted` | boolean | The track `microphone` of the app is muted |
| | `hold` | boolean | A hold of the speech is active (REQ-191) |
| | `replay` | integer? | The ID of the entry whose replay plays or waits; `null` without a replay (REQ-193) |
| | `agent` | string | The current agent of the conversation |
| | `agent_state` | string? | `idle`, `working` or `stopped`; `null` without a connection to the agent |
| | `chat` | `AgentChat`? | The current agent chat |
| | `status` | string? | The text of the latest status while the agent works. For an administrator, it can be an ERROR log line of the current agent (REQ-167) |
| | `status_language` | string? | The language of `status` |
| `entry` | `id` | integer? | The ID of the history entry; `null` when the store failed |
| | `kind` | string | `spoken`, `not_sent`, `typed`, `reply` or `notice` |
| | `text` | string | The text; for `not_sent`, the texts of the models |
| | `original` | string? | As the column `original` of section 8.7 |
| | `language` | string? | The language of the text |
| | `notice_kind` | string? | `notice` only: the notice kind of section 8.2 |
| | `agent` | string | The current agent at the time of the entry |
| | `history` | boolean | `true` for an entry of the history at the connect |
| `history_end` | `count` | integer | The number of history entries that the app got before this item |
| `delivery` | `request` | string | The `request` of the `TypedCommand` |
| | `result` | string | `waiting`, `accepted` or `failed` |
| | `reason` | string? | `waiting`: `busy`. `failed`: `unreachable`, `busy`, `stopped`, `refused` or `session_gone` (REQ-027) |
| `catalog` | `commands` | list of `Command` | The commands of the conversation, in the order of UI-02 |
| `command_output` | `request` | string | The `request` of the `CommandRun` |
| | `command` | string | The ID of the command |
| | `lines` | list of string | The output lines, as in the command channel without the list of the commands |
| | `choices` | list of `Choice` | The choices of the next step; empty at the end of the command |

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `AgentChat` | `id` | string | The agent chat ID |
| | `title` | string? | The title that the agent gave |
| | `workspace` | string | The workspace of the agent chat |
| `Command` | `id` | string | `status`, `start_agent`, `stop_agent`, `restart_agent`, `restart_bot`, `agent`, `log_levels`, `configuration`, `server_configuration`, `new_chat` or `chats` |
| | `number` | integer | The number of UI-02 |
| | `title` | string | The name of UI-02, e.g. `New chat` |
| | `global` | boolean | A global command (REQ-167) |
| `Choice` | `number` | integer | The number of the choice; `0` is Back |
| | `label` | string | The text of the choice, e.g. the name of an agent |
| | `current` | string? | The current value, e.g. of a configuration key |
| | `note` | string? | A short note about the choice: `now` or `restart` tells when a change of a configuration key applies |
| | `input` | string | `none`: the choice alone runs the step; `text`: the step needs a `value` |

**Speech items** (topic `voice_code.speech`, only with the speech side `app`):

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `speech` | `type` | string | `speech` |
| | `load` | integer | The load number of the Hello of the item |
| | `output` | string | The ID of the output, unique in the conversation |
| | `index` | integer | 0 for the first item of the output, then +1 |
| | `last` | boolean | The last item of the output |
| | `kind` | string | `reply`, `notice`, `message`, `cue` or `sound` |
| | `text` | string | The sentence; empty for a sound |
| | `language` | string | The language of the sentence |
| | `parts` | list of `SpeechPart` | The parts of the sentence in their order; one part with the language of the sentence when no part is in another language |
| | `sound` | integer? | `sound` only: 1, 2 or 3 |
| | `replay` | integer? | The ID of the conversation entry that the output speaks again; `null` for each other output (REQ-193) |
| `sounds` | `type` | string | `sounds` |
| | `load` | integer | The load number of the Hello of the item |
| | `sounds` | list of `Sound` | Sounds 1, 2 and 3 |
| `SpeechPart` | `text` | string | The text of the part |
| | `language` | string | The language of the part |
| `Sound` | `number` | integer | 1, 2 or 3 |
| | `wav` | string | The sound as a WAV file, mono 16-bit PCM, in base64 |

## 9. Deployment

- The deployment follows the rule docker-deployment of the workspace. The service name is `gustaw_voice_code`.
- The deployment project of the host keeps the host files: `local.yaml`, the certificate of the Agent Broker, `compose.override.yaml`, the grants override and `deploy.sh`. It records the changes to the OS of the target machine.
- `local.yaml` of each host gives `server.ca_file` (the certificate of the Agent Broker in the configuration folder), `discord.user` (DISCORD_USER), `credentials.vault`, `credentials.socket` and the system of each secret (section 8.5). With livekit_bot on, it gives also `frontends.livekit`, `livekit.public_url` (LIVEKIT_PUBLIC_URL), `login.listen` (LOGIN_LISTEN) and `login.trusted_proxies` (LOGIN_TRUSTED_PROXIES) (section 9.5).
- In the Discord Developer Portal, turn on the Message Content intent of the bot.
- The bot needs these permissions in the Discord server: View Channels, Send Messages, Add Reactions, Read Message History, Connect and Speak. If the channels are private, give the bot access to them.
- At the first start, the voice client downloads its models into the cache folder: the Piper voices and the Silero model.
- Restart bot ends the process with the exit code 3, with both front ends. Docker starts it again.

Commands on the host, in the container of the deploy folder (`components/process/run.sh`):

| Command | Use |
| --- | --- |
| `run.sh cli` | The command-line mode, without Discord, without LiveKit and without audio (UI-04) |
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
        subgraph BR["Docker, bridge networks of their Compose projects"]
            LK["LiveKit server container<br/><i>deployment project</i>"]
            CA["Caddy container<br/><i>deployment project</i>"]
        end
        K["Credential daemon<br/><i>host daemon of maya-auth</i>"]
        DP -->|deploy-release.sh, sync-config.sh, up| UP
        UP -->|deploy folder, image from the registry| VC
        VC -->|HTTPS| AB
        VC -->|HTTP| AS
        VC -->|secrets, Unix socket| K
        VC <-->|signalling on 127.0.0.1, UDP media| LK
        CA -->|login, HTTP to LOGIN_PORT| VC
        CA -->|signalling, WebSocket| LK
    end
    R["Router<br/><i>forwards TCP 443 and UDP media</i>"]
    R --> CA
    R --> LK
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
- The container uses the network of the host. It has no GPU device and no CPU limit.
- The voice client connects to the Agent Broker at BROKER_URL (`https://localhost:38443`). It connects to the audio service at AUDIO_SERVICE_URL (`http://127.0.0.1:38445`). The firewall of the host is off.
- The container runs as the service user `gustaw`: `SERVICE_USER` of `config/service.env` in the folder of gustaw_voice_code in the deployment project. Without it, the container runs as the user of `prepare.sh`. The process never runs as root.
- The container has a read-only rootfs and `no-new-privileges`. The credential daemon refuses a caller without them. HOME is the `tmpfs` `/home/gustaw_voice_code` of the process user. `/tmp` is a `tmpfs` of the process user too.
- The voice client trusts the certificate of the Agent Broker from `server.ca_file` of the local configuration. It checks the certificate and the host name.
- Connections to public services (Discord, Hugging Face) use the certificate check of the OS through `truststore`.
- livekit_bot listens on LOGIN_PORT (38447) on each address of LOGIN_LISTEN (`127.0.0.1`). Caddy reaches it through the gateway of the default Docker bridge: the local file of the host adds that address. Caddy is the trusted proxy of the endpoint: the local file gives LOGIN_TRUSTED_PROXIES (section 9.5).
- livekit_bot connects to the LiveKit server at LIVEKIT_URL (`ws://127.0.0.1:7880`) and to its UDP media port.

| Mount (host → container) | Access |
| --- | --- |
| `${HOST_CONFIG_HOME}/gustaw_voice_code/` → `/home/gustaw_voice_code/.config/gustaw_voice_code/` | Read-write: the menus write `local.yaml` |
| `${HOST_STATE_HOME}/gustaw_voice_code/` → `/home/gustaw_voice_code/.local/state/gustaw_voice_code/` | Read-write |
| `${HOST_CACHE_HOME}/gustaw_voice_code/` → `/home/gustaw_voice_code/.cache/gustaw_voice_code/` | Read-write |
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
| `gustaw-agent-broker-client` | Voice client | Broker client and session client, and the message schema as package data. A release wheel, pinned by URL. It needs an Agent Broker of version 0.1.0 or later. |
| `maya-auth` | Voice client | The credential store. A release wheel, pinned by URL. |
| Credential daemon (maya-auth) | Voice client | Secrets, through CREDENTIALS_SOCKET. The daemon must have the socket protocol of maya-auth 0.0.5. |
| `aiohttp` | Voice client | HTTP client and server, SSE; the login endpoint of livekit_bot |
| `livekit` 1.3.0 | livekit_bot | The LiveKit Python SDK: rooms, audio tracks, text streams, RPC. The wheel does not depend on the Python version. `requirements-sdk.txt` of livekit_bot: only the image installs it |
| `livekit-api` 2.0.1 | livekit_bot | Tokens of the LiveKit server. It needs no server: `requirements.txt` of livekit_bot and of process |
| `sqlite3` of Python | Voice client | The history store |
| `ruamel.yaml` | Voice client | Configuration |
| `jsonschema` | Voice client | Check of the messages |
| `truststore` | Voice client | Certificate check of the OS |
| `pytest` | Voice client | Tests |
| Ubuntu packages | Voice client | `python3`, `python3-venv`, `ca-certificates`, `git`, `libopus0`. No Intel GPU runtime. |
| Docker Engine, Compose | Host | Container |

- The archive of Pycord has no git data, and its package list does not include three voice packages. `install_pycord.py` gives the version and adds the packages.
- Each component has `requirements.txt` with the server layer and `requirements-dev.txt` for the tests. `requirements-audio.txt` of voice_client and discord_bot holds Discord, the resampler and the model libraries; `requirements-sdk.txt` of livekit_bot holds the LiveKit SDK and the resampler. The test requirements of livekit_bot hold the resampler too. `requirements-audio.txt` of process names them all for the image. The test path installs only `requirements.txt` and `requirements-dev.txt`.

### 9.4 Images

- A tag `gustaw_voice_code-vX.Y.Z` starts the release workflow. The tests of all components run first. The tag version must equal the version of `components/process/pyproject.toml`.
- The workflow builds the image `ghcr.io/npstash/gustaw_voice_code:X.Y.Z` from the files of the tag and pushes it also as `latest`. The package is public.
- The release has the deploy bundle `gustaw_voice_code-deploy-X.Y.Z.tar.gz` and `SHA256SUMS`. The bundle has `compose.yaml` with the image of the version, `prepare.sh` and the grants files of the project, if they exist.
- The build context is the repository. The image holds no secret, no vault and no file of another repository. The other projects come as release wheels, pinned by URL.
- The code is in `/opt/gustaw_voice_code` of the image.
- The `Dockerfile` names the base image `ubuntu:26.04` by tag in `BASE_IMAGE`. The workflow pulls the tag and builds from its digest. Each build upgrades the apt packages from the live Ubuntu archive. Python 3.14 of Ubuntu; a venv with the pinned requirements.
- `prepare.sh` makes the host folders and the deploy folder `${HOME}/containers/gustaw_voice_code/` with `compose.yaml` and `.env`. It copies the grants files into the deploy folder.

### 9.5 LiveKit server and public path

The LiveKit server is an external image. The deployment project of the target host holds all its files and the configuration of Caddy. This section gives what livekit_bot and the app need.

| Need | Value |
| --- | --- |
| Signalling for livekit_bot | Port 7880/tcp of the LiveKit server on `127.0.0.1` of the host: LIVEKIT_URL (`ws://127.0.0.1:7880`) |
| Signalling for the app | Port 7880/tcp of the LiveKit server on the gateway of the default Docker bridge, and a host name of Caddy with a WebSocket proxy to it. LIVEKIT_PUBLIC_URL gives it as a `wss://` address |
| Login for the app | A second host name of Caddy with a proxy to LOGIN_PORT (38447) of livekit_bot |
| Media | Port 7882/udp of the LiveKit server on each interface. The router forwards it. The TCP media port 7881 and the TURN ports are not published |
| Public address | The LiveKit server finds it through public STUN at its start. A change of the address of the home line needs a restart of its container |
| API key and API secret | The LiveKit server reads them from a secrets file in its configuration folder. voice code reads its copy from its vault (section 8.5) |

- Caddy reaches a port of the host through the gateway of the default Docker bridge (`host.docker.internal`). Thus LOGIN_LISTEN of the host has `127.0.0.1` and the address of that gateway. The signalling port 7880 is published there too.
- livekit_bot sees the address of the container of Caddy in its Docker network as the sender of each login. LOGIN_TRUSTED_PROXIES of the host is the subnet of that Docker network, as one entry. It is not the one address of the container: Docker can give the container another address of the subnet at a restart.
- The configuration of the host gives this subnet two times, with the same value: to the Docker network of Caddy, and to livekit_bot in LOGIN_TRUSTED_PROXIES. Docker does not select it: else it can give the network another subnet when it makes the network again.
- Caddy must give the address of its client in `X-Forwarded-For`. This is its default: it replaces the header of a client that is not in its own `trusted_proxies`. Do not put a public network into `trusted_proxies` of Caddy. Caddy must see the address of each client: its access log shows it.
- A check after a deploy: the INFO line of the start of the endpoint names the subnet, and a login through Caddy gives no WARNING `the address of a login is not known`. This WARNING names the address of the sender: its subnet is the value for LOGIN_TRUSTED_PROXIES.
- Each container of this Docker network, and each process of the host that sends from an address of the subnet, can give an address in the header (section 11).
- Not verified on the target host: the address of the sender that livekit_bot sees, and that Caddy sees the address of each client.
- The host names, the address of the gateway and the subnet are host values. Only the deployment project holds them.
- `users.yaml` is a file with secrets. The owner puts it into the configuration folder by hand, with the mode 640 and the owner `gustaw`. The deployment project keeps a copy with `<SECRET>` in place of each password. `config/deploy-files.txt` does not list it. The user of the owner has `administrator: true`; the other users have no flag.
- The mounts of the container do not change: `users.yaml` is in the configuration folder, `history.sqlite` in the state folder.
- Not verified until the first deploy: that voice code on the host reaches the media port while the LiveKit server announces the public address. The fallback, the host network for the LiveKit server, needs a new confirmation.

## 10. Architecture decisions

The full reasons are in the ADRs and the [ADL](ADL.md).

- [ADR-20261003-server_client_split](adr/ADR-20261003-server_client_split.md): Split the system into a Claude server and a voice client.
- [ADR-20261027-move_to_nuc15](adr/ADR-20261027-move_to_nuc15.md): Move Voice Code to nuc15, Ubuntu and Docker, with new speech models.
- [ADR-20261115-service_split](adr/ADR-20261115-service_split.md): Use an agent broker and an audio service; move the Claude server to its own project.
- [ADR-20261214-session_chat_user](adr/ADR-20261214-session_chat_user.md): The voice client names a user; a session has a current chat; New chat keeps the session.
- [ADR-20261214-conversations_livekit_bot](adr/ADR-20261214-conversations_livekit_bot.md): Conversations, users and a LiveKit front end for an Android app.

## 11. Open issues

The open issues are in the [GitHub issues](https://github.com/npstash/gustaw_voice_code/issues) of the repository.

- **MISSING:** the selection of the segmenter with SEGMENTER_PROVIDER (REQ-145, [#61](https://github.com/npstash/gustaw_voice_code/issues/61)).
- **MISSING:** the health line of each conversation and of livekit_bot (REQ-093, [#62](https://github.com/npstash/gustaw_voice_code/issues/62)). discord_bot writes the only health line, for its own conversation.
- The passwords of the user store are plain text on the target host ([#44](https://github.com/npstash/gustaw_voice_code/issues/44)).
- The remaining risk of the login limit (REQ-170, flow 7.13, [#56](https://github.com/npstash/gustaw_voice_code/issues/56)):
  - One address gets 240 password checks in a day. Many addresses together get 960 password checks of one user ID in a day.
  - A person with 4 or more addresses can keep a user ID limited to its known addresses. The user then cannot log in from a new address. After a restart of the process, no address is known.
  - The clients of one shared address share its block. A person at a known address of a user ID is held only by the block of the address, and can see there that the user ID exists.
  - Each sender in LOGIN_TRUSTED_PROXIES can give each address: a container in the Docker network of Caddy, or a process of the host with an address of that network.
  - A host with a proxy and an empty or wrong LOGIN_TRUSTED_PROXIES blocks no address: only the limit of each user ID holds, and each login gives a WARNING.
  - A program on the host that sends `X-Forwarded-For` directly to an address of LOGIN_LISTEN gets no block of its address.
- A flood that fills LOGIN_TRACKED_MAX (100000) can show that a user ID exists, and ends the block of an address early (section 6.1).
- Nothing separates the users at the agents. The Agent Broker trusts its clients for the user, and the users of one agent share its container ([gustaw_agent_broker#16](https://github.com/npstash/gustaw_agent_broker/issues/16)).

Not verified (LiveKit spike of 2026-12-14: an S23 with Android 16, ICE over TCP through USB):

- UDP media, Wi-Fi, a mobile network, a cell change, Bluetooth devices, the car, echo by ear and long runs.
- That voice code on the host reaches the UDP media port while the LiveKit server announces the public address (section 9.5).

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
| SPLIT_PAD | 40 | ms | — | Silence kept at each end of a part of the method `split` |
| SPEECH_THREADS | 4 | threads | client `feedback.speech_threads` | Threads of onnxruntime for each Piper voice; applies after Restart bot |
| LIVEKIT_URL | `ws://127.0.0.1:7880` | — | livekit_bot `livekit.url` | Address of the signalling of the LiveKit server for livekit_bot |
| LIVEKIT_PUBLIC_URL | empty | — | livekit_bot `livekit.public_url` | Address of the signalling of the LiveKit server for the app, through Caddy. The local configuration of the host gives it |
| LIVEKIT_IDENTITY | `voice_code.bot` | — | — | Identity of livekit_bot in each room |
| LOGIN_LISTEN | `127.0.0.1` | — | livekit_bot `login.listen` | Addresses of the login endpoint; a list |
| LOGIN_PORT | 38447 | — | livekit_bot `login.port` | Port of the login endpoint |
| LOGIN_BODY_MAX | 4 | KiB | — | Maximum size of the body of a login |
| LOGIN_BODY_TIMEOUT | 5 | s | — | Maximum time to get the body of a login |
| LOGIN_LINGER | 1 | s | — | Time until the connection of a body that is not complete closes |
| LOGIN_IDLE_TIMEOUT | 15 | s | — | Time after which a connection of the login endpoint with no complete request closes |
| LOGIN_TRACKED_MAX | 100000 | entries | — | Maximum addresses with a count of failed logins or a block; the same maximum of user IDs with a count or a limit |
| LOGIN_LOG_LINES | 5 | lines | — | Log lines of refused logins in LOGIN_LOG_INTERVAL |
| LOGIN_LOG_INTERVAL | 60 | s | — | Time after which one log line gives the number of the other refused logins |
| LOGIN_LISTEN_RETRY | 30 | s | — | Interval of the tries to open an address of LOGIN_LISTEN that is not available |
| USER_CHECK | 5 | s | — | Interval of the check that the user of a connection exists |
| USER_MISSES | 2 | checks | — | Checks in a row without the user that end its connection |
| SEND_TIMEOUT | 10 | s | — | Maximum time to send one item into the room |
| PLAY_MARGIN | 10 | s | — | Time that the playback of an audio can take more than its length |
| USER_STORE_ERROR_REPEAT | 60 | s | — | Minimum time until the same ERROR of the user store comes again |
| LOAD_WAIT | 20 | s | — | Maximum wait of an output for the end of the first load |
| RPC_ANSWER_MAX | 1 | s | — | Maximum time of livekit_bot to answer an RPC call |
| HELLO_WAIT | 10 | s | — | Time after a join until livekit_bot writes a WARNING for a missing Hello |
| FRESH_PRESENCE | 10 | s | — | Time after a join event in which a Hello comes from that participant |
| JOIN_EVENT_WAIT | 10 | s | — | Maximum time from a Hello to the join event of its participant |
| PRESENCE_GRACE | 2 | s | — | Wait of a Hello for a join event when livekit_bot knows only an older participant |
| SPEECH_RATE | 48000 | Hz | — | Sample rate of the track `speech`, mono |
| SUBSCRIBE_WAIT | 5 | s | — | Maximum wait for the app to get the track `speech` before the first audio |
| PUBLISH_TIMEOUT | 10 | s | — | Maximum time of the room to take the track `speech` |
| JOIN_TIMEOUT | 15 | s | — | Maximum wait of livekit_bot for the answer of the LiveKit server to a join |
| ENTRY_TEXT_MAX | 256 | KiB | — | Maximum text of a content item `entry`; a longer text is cut |
| PASSWORD_MIN | 8 | characters | — | Minimum length of a password of the user store |
| RECORDING_CLEANUP_INTERVAL | 24 | h | — | Interval of the deletion of old recordings |
