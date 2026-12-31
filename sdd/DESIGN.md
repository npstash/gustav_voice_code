# Design — Voice Code

**SDD template version:** 2

## Terms

- **Verified fake:** a fake of an API that the owner of the API supplies and tests against the contract of the API.

## 1. Constraints

### 1.1 Design constraints

- **DC-01** — The target platform is Ubuntu Server 26.04 LTS. The container of the system runs in Docker. Python 3.14 is in the images; the tests need Python 3.12 or later.
- **DC-02** — pip installs the Python dependencies. The image adds the system packages.
- **DC-03** — The media path of the rooms is UDP only. ICE over TCP fails with the Android SDK of LiveKit 2.32.0.

### 1.2 PRD map

| Entry | DESIGN items |
| --- | --- |
| D-01 | none |
| D-02 | AC-01, AC-02 |
| D-03 | AC-04 |
| D-04 | 5.2, 5.5, KF-05 |
| D-07 | 5.5, 5.6, 6.1, KF-12, 9.5 |
| D-08 | 8.1, 8.7, 8.8, KF-16 |
| D-09 | 5.1, 6.1 |
| D-10 | 8.5, 8.8, 9.4 |
| D-11 | 9.2 |
| C-01 | 3, 9.3 |
| C-02 | 9.1, 9.2 |
| C-03 | 5.1, 6.1 |
| C-04 | AC-03 |
| DC-01 | 9.1, 9.4 |
| DC-02 | 9.3, 9.4 |
| DC-03 | 6.1, 9.5 |

## 2. Architecture choices

### AC-01 — The audio service makes the text; the models stay in memory

- **Scenarios:** QAS-001
- **Requirements:** REQ-006, REQ-020, REQ-023
- **ADRs:** [ADR-20261027-move_to_target_machine](adr/ADR-20261027-move_to_target_machine.md), [ADR-20261115-service_split](adr/ADR-20261115-service_split.md)

The voice client has no speech-to-text model. It sends each utterance in one HTTP request to the audio service, in the Docker network of the target host, with the model TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) and the priority flag. The voice client loads all its own models one time at the start and loads nothing on demand. The checks of the text, the owner check and the guard run in the voice client, on the result of the one request. Then the command goes to the Agent Broker.

```mermaid
sequenceDiagram
    participant FE as Front end
    participant VC as voice_client
    participant AS as Audio service
    participant AB as Agent Broker
    FE->>VC: utterance (16 kHz mono PCM), at the end of the utterance
    VC->>AS: POST /v1/audio/transcriptions (WAV, TRANSCRIPTION_MODEL, priority)
    AS-->>VC: result (text, language)
    VC->>VC: filters of made-up texts, guard
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode voice)
```

### AC-02 — The speech is a stream of parts from one speech worker

- **Scenarios:** QAS-002
- **Requirements:** REQ-006, REQ-034, REQ-154
- **ADRs:** [ADR-20261027-move_to_target_machine](adr/ADR-20261027-move_to_target_machine.md)

Each voice of VOICE_PAIRS is in memory from the start. The voice client cuts the spoken text of a reply into sentences. One speech worker makes the parts, one part at a time. The stream to the front end starts when the buffer holds PREBUFFER (1000 ms) of speech, or all parts of the text. The speech worker makes the next parts while the stream plays. Thus the time to the first speech depends on the first sentence, not on the length of the reply.

```mermaid
sequenceDiagram
    participant AB as Agent Broker
    participant VC as voice_client
    participant FE as Front end
    AB-->>VC: SSE reply
    VC->>VC: spoken text of the reply, cut into sentences
    VC->>VC: the speech worker makes parts until the buffer holds PREBUFFER
    VC->>FE: start of the stream of the parts
    VC->>VC: the speech worker makes the next parts while the stream plays
    VC->>FE: next parts, in order
```

### AC-03 — Each external part is behind an interface with a fake

- **Scenarios:** QAS-013
- **Requirements:** none
- **ADRs:** [ADR-20261003-server_client_split](adr/ADR-20261003-server_client_split.md)

The API of voice_client has no dependency on a front end. Each part that needs a library of Discord, of LiveKit or of audio, or a secret, is behind an interface. The tests give a fake for it. The modules that need these libraries are loaded only when a front end or the engines are made.

```mermaid
flowchart TD
    T["Tests in CI"]
    T --> SP["speech<br/><i>interfaces of the engines</i>"]
    T --> TR["transcriber<br/><i>interface</i>"]
    T --> RS["room server<br/><i>interface sdk</i>"]
    T --> BC["client library of the Agent Broker"]
    T --> CS["credential store of maya-creds"]
    SP -.->|in the tests| F1["fake engines"]
    SP -.->|in the image| R1["engines, sounds<br/><i>Piper, Silero</i>"]
    TR -.->|in the tests| F2["fake transcriber, fake audio service"]
    RS -.->|in the tests| F3["fake room server"]
    RS -.->|in the image| R3["livekit_sdk<br/><i>LiveKit Python SDK</i>"]
    BC -.->|in the tests| F4["verified fake of the Agent Broker"]
    CS -.->|in the tests| F5["fake credential store"]
```

### AC-04 — Silero finds the speech; one segmenter for each speaker cuts the utterance

- **Scenarios:** QAS-014
- **Requirements:** REQ-015, REQ-016
- **ADRs:** [ADR-20261027-move_to_target_machine](adr/ADR-20261027-move_to_target_machine.md)

The voice activity detection is the Silero model, with one state for each speaker. A frame of VAD_FRAME (32 ms) is speech if its probability is at least VAD_THRESHOLD (0.3). The segmenter of a speaker counts the time without speech. It keeps a pause that is shorter than SILENCE_TIMEOUT (1500 ms) inside the utterance. It ends the utterance after SILENCE_TIMEOUT (1500 ms) and cuts the audio POST_SPEECH_AUDIO (150 ms) after the last speech. Time without audio packets counts as time without speech.

```mermaid
sequenceDiagram
    participant FE as Front end
    participant SEG as segmenter
    participant SPE as speech
    participant CAPI as conversation API
    loop each audio packet of a speaker
        FE->>SEG: audio (16 kHz mono PCM), time
        SEG->>SPE: voice activity of each frame of VAD_FRAME
        SPE-->>SEG: speech, or no speech
    end
    SEG-->>FE: utterance, SILENCE_TIMEOUT after the last speech, cut POST_SPEECH_AUDIO after the last speech
    FE->>CAPI: utterance
```

## 3. System context (C4 level 1)

System boundary: the voice client and its front ends are inside the system. These are outside: the app, the LiveKit server and the reverse proxy; the Agent Broker, the audio service and PostgreSQL; the credential daemon, the vault of the project, hostops and Docker.

```mermaid
flowchart TD
    O["Owner<br/><i>person, Discord app on the phone</i>"]
    AU["App user<br/><i>person, Android app</i>"]
    APP["Android app<br/><i>external system, project gustav_voice_code_android</i>"]
    D["Discord<br/><i>external system</i>"]
    CA["Reverse proxy<br/><i>external system of the target host</i>"]
    LK["LiveKit server<br/><i>external system</i>"]
    ST["STUN servers<br/><i>external system, public</i>"]
    S["Voice Code<br/><i>this system</i>"]
    AS["Audio service<br/><i>external system</i>"]
    AB["Agent Broker<br/><i>external system</i>"]
    H["Hugging Face<br/><i>external system</i>"]
    PG[("PostgreSQL<br/><i>external system</i>")]
    AD["Administrator<br/><i>person, web browser</i>"]
    K["Credential daemon<br/><i>host daemon of maya-creds</i>"]
    HO["hostops<br/><i>host daemon of maya_hostops</i>"]
    V[("Vault<br/><i>repository tool</i>")]
    DK["Docker engine<br/><i>host</i>"]

    O -->|speaks, types, reads, listens| D
    AU -->|speaks, types, reads, listens| APP
    D <-->|voice and text, Discord gateway| S
    APP -->|login, HTTPS| CA
    AD -->|console, HTTPS| CA
    CA -->|login and console, HTTP| S
    APP -->|signalling, WSS| CA
    CA -->|signalling, WebSocket| LK
    APP <-->|audio and room data, UDP| LK
    APP -->|public address, STUN| ST
    S <-->|participant, WebSocket and UDP| LK
    LK -->|public address, STUN| ST
    S -->|clips, HTTP in the network gustav| AS
    S -->|commands, events, HTTP| AB
    S -->|accounts, history, PostgreSQL protocol| PG
    S -->|downloads models, HTTPS| H
    S -->|gets secrets, Unix socket| K
    K -->|reads| V
    S -->|restart of the LiveKit server, Unix socket| HO
    HO -->|restarts the container| LK
    DK -->|starts, restarts| S
    classDef external stroke-dasharray: 4 3
    class O,AU,AD,APP,D,CA,LK,ST,K,HO,V,PG external
```

- **Owner:** Speaks and types in Discord. Reads the log there.
- **App user:** A user with an account (section 8.8). The owner is one of them. Speaks and types through the app.
- **Administrator:** A user of the type `administrator`. Manages the accounts and the service in the console.
- **Android app:** The phone app of an app user. It logs in at livekit_bot and joins the LiveKit room of its user.
- **Discord:** Carries the voice channel, the text channel, the log channel and the command channel.
- **Reverse proxy:** The reverse proxy of the target host: Traefik. It gives HTTPS with a public certificate for the login endpoint, for the console and for the signalling of the LiveKit server.
- **LiveKit server:** The WebRTC server. It carries the audio and the data of each room. The deployment project of the target host holds it.
- **STUN servers:** Public servers. The LiveKit server finds its public address with them. The app uses them for its own candidates.
- **Audio service:** Changes each clip to text. On request, it tells who spoke.
- **Agent Broker:** Gives the agents by their names, with their sessions, chats, commands and events.
- **PostgreSQL:** The database server of the deployment. It holds one database of the voice client, with the accounts, the user settings, the agent sessions and the history (section 8.7).
- **Hugging Face:** The source of the voices and of the voice activity detection model.
- **Credential daemon:** The vaultkeeper daemon of maya-creds on the host. It gives the granted secrets of the vault through the socket CREDENTIALS_SOCKET (section 8.5).
- **hostops:** The host operation daemon of maya_hostops on the host. livekit_bot restarts the container of the LiveKit server through it (section 6.1).
- **Vault:** The secrets of the voice client, in the vault VAULT of maya-creds. The local file of process on the host names it.
- **Docker engine:** Starts and restarts the container with the restart policy of the Compose file.

## 4. Containers (C4 level 2)

```mermaid
flowchart TD
    D["Discord"]
    APP["Android app<br/><i>external system</i>"]
    CA["Reverse proxy<br/><i>external system</i>"]
    LK["LiveKit server<br/><i>external system</i>"]
    AS["Audio service<br/><i>external system</i>"]
    AB["Agent Broker<br/><i>external system</i>"]
    K["Credential daemon<br/><i>external system</i>"]
    HO["hostops<br/><i>external system</i>"]
    H["Hugging Face<br/><i>external system</i>"]
    PG[("PostgreSQL<br/><i>external system</i>")]
    BRW["Web browser<br/><i>external system</i>"]
    subgraph S["Voice Code"]
        VC["gustav_voice_code<br/><i>Python, Pycord, LiveKit SDK, Piper, Silero, client library of the Agent Broker</i><br/>components process, voice_client, web, discord_bot, livekit_bot and admin_console"]
    end
    DK["Docker engine<br/><i>Compose, restart policy</i>"]

    D <-->|voice, text, Discord gateway| VC
    APP -->|login, HTTPS| CA
    BRW -->|console, HTTPS| CA
    CA -->|POST /v1/login and /admin, HTTP| VC
    VC -->|accounts, agent sessions, history, PostgreSQL protocol| PG
    VC <-->|room participant, WebSocket in the network gustav, UDP media| LK
    APP -->|signalling, WSS| CA
    CA -->|signalling, WebSocket| LK
    APP <-->|room participant: audio and room data, UDP| LK
    VC -->|clips, HTTP in the network gustav| AS
    VC -->|commands, HTTP, basic auth| AB
    AB -->|events, SSE over HTTP| VC
    VC -->|secrets, Unix socket| K
    VC -->|restart of the LiveKit server, Unix socket| HO
    HO -->|restarts the container| LK
    VC -->|downloads models, HTTPS| H
    DK -->|starts, restarts| VC
    classDef external stroke-dasharray: 4 3
    class APP,CA,LK,PG,BRW,HO external
```

| Container | Technology | Responsibility | Folders |
| --- | --- | --- | --- |
| gustav_voice_code | Python, Pycord, LiveKit Python SDK, Piper, Silero VAD, aiohttp, psycopg, Jinja2, htmx, client library of the Agent Broker | One process with six components. process starts the process and the front ends. voice_client does the voice work for each conversation. It has the segmenter helper, the call to the audio service, the owner check and the guard. It has the agent selection, the commands, the speech output and the history. It has the accounts, the user sessions and the user settings. web has the web server and the limit of the failed logins. discord_bot connects Discord to the API of voice_client. livekit_bot connects the app to the API of voice_client through the LiveKit server. admin_console gives the console. | `components/process`, `components/voice_client`, `components/web`, `components/discord_bot`, `components/livekit_bot`, `components/admin_console` |

- The code of the container is Python: one package for each component, in `components/<component>/src/`.
- The container runs on the target machine in two Docker networks: `gustav`, the network of the gustav services, and `edge`, the network of the reverse proxy.
- It has its own Docker image, configuration files, state folder, log file and watchdog.
- Docker Compose defines the container with the restart policy `unless-stopped` (section 9.2).

## 5. Components (C4 level 3)

The project has six components in one container and one process:

- process (`components/process`): the start of the process. It loads the configuration of each component, opens the credential store one time, sets up the logs and makes the voice client. It starts the web server with the console, and each front end that the configuration turns on (section 5.4). It owns what the components share: the front ends that are on, the log levels and the credential store.
- voice_client (`components/voice_client`): the voice client. Its API has no dependency on a front end. Another program can use each function of the voice client through this API (section 6.2.1).
- web (`components/web`): the one web server of the process, and the login path with the limit of the failed logins (section 5.6).
- discord_bot (`components/discord_bot`): the Discord front end. It connects Discord to the API of voice_client. It holds no function of the voice client.
- livekit_bot (`components/livekit_bot`): the front end of the app. It connects the LiveKit rooms and the login endpoint to the API of voice_client. It holds no function of the voice client.
- admin_console (`components/admin_console`): the web pages of the console. It uses the shared API of voice_client (section 5.5).

process depends on each other component. web depends on voice_client. livekit_bot and admin_console depend on voice_client and web. discord_bot depends on voice_client only. voice_client depends on no other component. The packages are `gustav_voice_code_process`, `gustav_voice_code_voice_client`, `gustav_voice_code_web`, `gustav_voice_code_discord_bot`, `gustav_voice_code_livekit_bot` and `gustav_voice_code_admin_console`.

Each component has its own configuration: its committed default file and its own local file (section 8.4). A component reads and writes only its own files.

```mermaid
flowchart TD
    subgraph VCC["gustav_voice_code"]
        P["process"]
        DB["discord_bot"]
        LB["livekit_bot"]
        AC["admin_console"]
        VC["voice_client"]
        WB["web"]
    end
    P -->|makes, configurations, restart| AC
    AC -->|shared API| VC
    AC -->|routes, login path| WB
    P -->|front end start, configuration| DB
    P -->|front end start, configuration, web server| LB
    LB -->|route, login path| WB
    P -->|configuration, models, start, stop| VC
    P -->|configuration, start, stop| WB
    WB -->|password check, user session| VC
    DB -->|API of voice_client| VC
    LB -->|API of voice_client| VC
```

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
    PG[("PostgreSQL")]
    AC["admin_console"]
    WB["web<br/><i>section 5.6</i>"]
    subgraph VC["voice_client"]
        subgraph SH["shared part"]
            API["shared API<br/><i>client, shared, section 6.2.1</i>"]
            SPE["speech<br/><i>interfaces of the engines, parts of a sentence</i>"]
            ENG["engines, sounds<br/><i>Piper, Silero</i>"]
            ML["multilingual<br/><i>wordfreq</i>"]
            TRN["transcriber<br/><i>provider, HTTP</i>"]
            BL["broker link<br/><i>broker client, broker stream, agent control</i>"]
            USR["users<br/><i>accounts, passwords, user sessions</i>"]
            UST["user settings"]
            STF["conversation state"]
            HS["history store"]
            DBA["database<br/><i>psycopg, schema updates</i>"]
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
            FB["feedback<br/><i>sentences, cues, messages, word times</i>"]
            SF["speech filters<br/><i>one module for each filter</i>"]
            OUT["output channels<br/><i>voice, recording, history, channels of the front end</i>"]
            REC["recording"]
        end
    end

    P -->|load the models, start, stop| API
    P --> DL
    P --> INF
    FE -->|open a conversation, status| API
    FE -->|login without a password, password change| USR
    AC -->|agents, status| API
    AC -->|accounts| USR
    WB -->|password check of a login| USR
    USR -->|count of a wrong current password| WB
    API -->|user session| USR
    USR -->|accounts| DBA
    UST -->|values| USR
    UST -->|agents, models| BL
    STF --> DBA
    HS --> DBA
    DBA -->|PostgreSQL protocol| PG
    FE -->|utterances, typed commands, commands, connection, history| CAPI
    FE -->|audio of a speaker| SEG
    OUT -->|speech, sounds, text outputs| FE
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
    PIPE -->|spoken text| SF
    PIPE --> REC
    CMD --> AGS
    CMD -->|command Settings| UST
    PIPE -->|guard phrase, voice pair, start language| UST
    AGS -->|agent, model| UST
    AGS --> BL
    AGS -->|commands, session stream, HTTP, SSE| AB
    AGS --> STF
    FB --> OUT
    FB -->|sentences| API
    API -->|parts, on the speech worker| SPE
    API -->|cleanup| HS
    SPE -->|word frequencies| ML
    ENG -.->|implements the interfaces| SPE
    SEG -->|voice activity| SPE
    OUT --> REC
    OUT --> HS
    BL -->|HTTP, SSE| AB
    DL --> INF
    DL -->|model files, HTTPS| HF
    INF -->|secrets, Unix socket| K
```

Shared part:

| Component | Responsibility |
| --- | --- |
| shared API (`client`, `shared`) | The class of the shared part (section 6.2.1). Opens and gives the conversations by their keys. Loads the models one time. Gives the log lines of the agents to its listeners, the status and the configuration. Removes the data of a deleted user outside the database (REQ-204). `shared` holds what the conversations use together; `client` adds the conversations, the cleanup and the start of a process. |
| `speech` | The interfaces of the engines (`VoiceSynthesizer`, `VoiceActivity`), the set `Engines` of a process and the parts of the speech of a sentence, each with the times of its words (REQ-198). It loads no audio library: the tests give fake engines. |
| `timing` | The times of the spoken words (REQ-198): their positions in the spoken text and their times in the speech; the estimate for a voice without times; their JSON form. |
| `transcriber` | Sends each utterance to the audio service with HTTP (REQ-020, REQ-022, REQ-023). Behind the interface `Transcriber`; tests give a fake. One for all conversations. |
| `engines` | Piper (speech) and Silero (voice activity detection), each behind an interface of `speech`. Only this module and `sounds` load the audio libraries. Loads all models at start (REQ-006). Speaks a sentence with parts in other languages (REQ-154). Gives the time of each spoken word from the alignment of the voice (REQ-198). The conversations share the loaded models and the one speech worker. |
| `multilingual` | Finds the parts of a sentence in another language, by the word frequencies of each language (REQ-154). Behind the interface `WordFrequency`; tests give a fake. |
| broker link (`agent_client`, class `BrokerLink`) | The one broker client of the process and the broker stream. Lists the agents. Starts, stops and restarts an agent. Reads and sets the configuration of an agent (REQ-153, REQ-066). Lists the models of an agent and the workspaces of a user. Requests the deletion of a user at each agent; lists and drops the open deletions (REQ-204). Gives the `log` events of the agents to the listeners of the shared part and to the conversations, and the `lifecycle` notices to the conversations of that agent. |
| `database` (`database`, `schema`) | The connection to the database and its transactions. Waits for the database at the start and applies the missing schema updates (section 8.7). Tells its users when the database does not answer. |
| `users` (`users`, `accounts`, `passwords`) | The accounts, the logins and the user sessions (section 8.8, REQ-168, REQ-201, REQ-203, REQ-204). `accounts` reads and writes the accounts and the user settings in the database. `passwords` makes and checks the hashes and holds the password policy. The check of a password tells a wrong password apart from each other refusal. The limit of the failed logins is in web (section 5.6); a wrong current password at a change of the own password counts there. |
| `user_settings` | The user settings: the list with the permitted values, the change, and the value that applies (REQ-202). |
| `state` | The stored state of the conversations (section 8.1). Reads the entry of a conversation and writes only that entry. |
| `history` | The history store of all conversations in the database (section 8.7). Adds an entry, reads the last entries of a conversation, deletes old entries (REQ-183 to REQ-185). |
| `sounds` | Makes sounds 1 and 2 in code. |
| `plan` | Gives the model folders and files of each stage and language (REQ-006, REQ-077). |
| `downloader` | Downloads the model files from Hugging Face repositories at fixed revisions, or from URLs. Copies the model files of the host from their paths. Marks each completed file (REQ-077). |
| `settings` | The configuration of voice_client: its keys, their validators, the keys that apply at once and the check of the models (section 8.4). Loads the default file of voice_client and its local file `voice_client.yaml`. |
| `pcm` | The audio type of the API: mono 16-bit PCM with its sample rate. |
| `resample` | Converts the parts of one output to the one sample rate of a front end, with soxr. One resampler for each output. A part with another rate starts a new resampler after the rest of the one before. The front ends use it; the voice client does not. |
| `config` | The configuration of one component: reads its default values and its local values (YAML). Writes changes only to its local file and keeps its comments. Checks the types and the validators. Gives the console a copy to change; the component checks the changed copy and writes its own local file. Each component uses it. |
| `credentials` | The secret references of voice_client. Makes the credential store of maya-creds for process, and preloads the secrets that process gives (section 8.5). |
| `logs` | Log lines with time, level, component and message. Each record is one line: a line break in a message is written as the two characters `\n`; a traceback keeps its lines. The log file gets all levels. One level for each component selects the lines that go out. Log file rotation. |
| `gitinfo` | Uptime, git commit and free memory for the status. The version for the start line. |
| `tls` | The TLS context for the connections to public services: the downloader and discord_bot use it (section 9.2). |

Conversation part:

| Component | Responsibility |
| --- | --- |
| conversation API (`conversation`) | The class of a conversation and the protocol `FrontEnd` (section 6.2.1). The only entry of a front end for the work of one conversation. |
| pipeline (`conversation`) | The states Listening, Transcribing, Working and Speaking of the conversation. The queue of the jobs. The delivery of the commands (REQ-027). The replies and the narration. The context terms of the last reply for the prompt of each utterance (REQ-022). |
| `segmenter` | A helper that a front end calls. A provider, selected by SEGMENTER_PROVIDER (`silero`). Finds the start and the end of each utterance in 16 kHz mono PCM (REQ-015, REQ-016, REQ-145). Cuts the audio after the last speech. One segmenter for each speaker of the conversation. |
| owner check | When OWNER_FILTER_ENABLED (false) is true, accepts a spoken command only from OWNER_IDENTITY (empty) (REQ-143). |
| `guard` | Checks and removes the guard phrase (REQ-021). |
| agent selection (`agent_client`, class `AgentClient`) | The current agent of the conversation, its agent session of each agent and its current agent chat (REQ-140 to REQ-142, REQ-160, REQ-188, REQ-189, REQ-196). The session client and its stream. Commands and their delivery (REQ-027). The streams. |
| `commands` | The list of the commands of the conversation and their handlers (UI-02, REQ-178). It acts on the agent selection of the conversation and on the user settings. |
| `feedback` | Spoken output as a stream of parts with PREBUFFER (REQ-034), status cues and spoken messages (REQ-033 to REQ-044). Gives the parts of its speech to the shared speech worker. Gives the speech to the front end. Gives the times of the words of each sentence and of the whole speech (REQ-198). Drops the speech of the conversation during a hold (REQ-190). |
| speech filters (`speech_filters`) | Make the spoken text of a reply or a notice (REQ-197): one module for each filter of SPEECH_FILTERS behind one interface, and the pipeline of the configured filters. The pipeline knows the language of the text and the phrases of section 8.3. Each filter keeps the map from each character of the spoken text to the characters of the text of the entry that it comes from. |
| `outputs` | The output channels of the conversation (section 6.2.1). |
| `recording` | Makes the recordings of the conversation for debugging: the audio of each utterance and a transcript (REQ-155 to REQ-158). The shared part deletes old recordings. |

- The client library of the Agent Broker gives the event streams and the check of the messages. voice_client has no own code for them.
- The text after the guard goes to the agent. The voice client does not change the text. The command has the mode `voice`. The agent repairs the recognition errors by the rules for voice mode of SYSTEM_PROMPT (REQ-159). These rules do not depend on an agent kit.
- All models of the voice client stay in memory from the start (REQ-006). Nothing is loaded on demand.
- The voice client removes no noise. The audio service transcribes only the speech parts of an utterance.

Conversations:

- A conversation has a key: `<front end ID>/<user ID>`, e.g. `discord/<user>` or `livekit/<user>`. The front end IDs are `discord` and `livekit`.
- The same key always gives the same conversation of the process. A conversation stays open until the process ends. Its connection can end and start again.
- A conversation has one user. Each agent session of the conversation names this user at the Agent Broker.
- discord_bot opens one conversation for DISCORD_USER. Each allowed Discord user is a speaker of it (REQ-165).
- livekit_bot opens one conversation for each user that connects, at the first connect (REQ-163).
- The open of a conversation needs a valid session ID of a user session at the same front end (REQ-203). It makes the conversation and gives it. The start of the conversation reads its stored entry and takes the agent session; a front end calls it one time before the first use. An open conversation keeps its `FrontEnd` and takes the new user session. Each operation of a front end is refused when the user session ended.
- A conversation has two options for its whole life: the history store is on or off, and the command Settings is in the list or not.
- The conversations share the models, the transcriber, the broker link, the configuration and the log. They share nothing else.

Segmenter:

- SEGMENTER_PROVIDER (`silero`) selects the provider. The provider `silero` is the implementation below.
- A front end makes one segmenter for each speaker of a conversation and gives it the audio of that speaker. The segmenter tells the front end when an utterance ends. The front end ends the utterance and gives it to the conversation.

Voice activity detection:

- Engine: Silero VAD (ONNX, onnxruntime, CPU). One model; one state for each speaker.
- Frames of VAD_FRAME (32 ms). A frame is speech if the probability is at least VAD_THRESHOLD (0.3).
- Silero ignores steady car noise. webrtcvad marked all car noise as speech (benchmark of 2026-10-27).

Speech output:

- Engine: Piper (ONNX, onnxruntime, CPU). Medium voices. Each voice of VOICE_PAIRS is in memory, with the output that gives the time of each sound of its speech (REQ-198); a voice that is only in VOICES is downloaded or copied, and not loaded (REQ-154). Each voice uses SPEECH_THREADS (4) threads of onnxruntime; the threads do not spin while they wait. Each voice uses SPEECH_NOISE_W (0.333) in place of the random change of the sound lengths of the voice. More threads do not make the speech faster (measurement of 2026-12-08), and the other processes of the host keep their cores.
- One speech worker thread makes all speech of all conversations, one part at a time. A part is the speech of a sentence, or of one span of a sentence with the method `split` (REQ-154).
- The worker takes the parts from one queue in the order of their arrival. A conversation puts its next part into the queue only after its part before is made. Thus the parts of two conversations alternate.
- A conversation waits while the worker makes a part of another conversation. Thus its first speech can start later than REPLY_TO_SPEECH_MAX (0.25 s) while another conversation makes speech. QAS-002 applies only without such concurrent speech.
- The pipeline makes the spoken text of a reply and of a notice with the speech filters of SPEECH_FILTERS when the output comes (REQ-197). The output carries the text of the agent and the spoken text with its map to the text of the agent. The channel `voice` speaks the spoken text; each other channel uses the text of the agent. A replay makes the spoken text again from the text of the entry.
- The channel `voice` cuts the spoken text into sentences and gives the parts of each sentence to the speech worker, in order. A part enters the buffer only when it is complete. The channel starts the stream to the front end when the buffer holds at least PREBUFFER (1000 ms), or when all parts are made. The worker makes the next parts while the stream plays (REQ-034).
- The front end plays the parts of one output as one stream. The output lock of the conversation stays with one output until the playback of its last part ends.
- Each part has the times of its words (REQ-198): the positions of each word in the text of its sentence, and its start and its end in the audio of the part. The voice gives the time of each sound of the speech; `engines` joins the sounds into words and accounts for the silence that it cuts from a part of the method `split`. A voice without times, or a text whose sounds do not agree with its words, gives estimated times: the length of the speech split over the words by their character counts. The channel `voice` moves the positions to the whole spoken text and the times to the start of the speech of the output: the sum of the lengths of the parts before, which hold the pauses between the sentences. It adds the place of each word in the text of the output from the map of the spoken text (REQ-197). It gives the words of each sentence to the pipeline when the sentence is made, before the sentence enters the buffer, and the words of all parts that were made when the playback ends or a hold or a stop cuts it.
- The pipeline gives the words of each sentence to the front end with the ID of the history entry (API "Output callbacks"), stores the words of the output in the history store when the speech ends (section 8.7), and writes them into the recording. A replay gives the words to the front end and changes nothing in the history.
- A text of 26 s of mixed speech was made in 0.6 to 2.6 s with 2 to 4 cores (measurement of 2026-12-08, not on the target machine). Thus the speech worker stays far before the playback.
- The first sentence of a reply was made in 0.18 to 0.28 s on the target machine (QAS-002).
- The speech and the sounds are mono PCM with the sample rate of their source. The API gives the sample rate with each audio.
- During a hold, the channel `voice` gives no part to the speech worker. At the start of a hold, it stops the work for the output that plays and for each output that waits. The stop of a replay stops the work for it too (REQ-192). The worker can finish the part that it makes at that time; no output waits for that part (REQ-190).

Recording (REQ-155 to REQ-158):

- The front end starts a recording at the start of a voice connection of the conversation. It ends the recording at the end of the connection (API "Connection").
- A recording is the folder `recordings/<user ID>/<UTC yyyymmdd-HHMMSS>_<id>/` in the state folder (section 8.6). `recording` makes the folder at the first entry. Folders have the mode 0700, files 0600.
- The pipeline records each input: the audio of the utterance as `0001.wav`, `0002.wav`… (16 kHz mono PCM16, the audio of the transcription request), and a line in `transcript.jsonl`. A typed command has no audio. A failed transcription is an input with an empty text. An utterance that the segmenter drops as noise is a line `discarded` with its audio and no `raw_text`: it was not transcribed.
- The output channel `recording` writes a line for each output with a text: reply, notice, cue and message. It accepts no sound. The pipeline writes a line `speech_timing` when the speech of a reply or a notice ends (REQ-198).
- Each line of `transcript.jsonl` is a JSON object: `time` (UTC, ISO 8601), `conversation` (the key of the conversation), `kind` (`input`, `discarded`, `reply`, `notice`, `cue`, `message`, `kit_reply` or `speech_timing`), `text`, `raw_text` (inputs from speech only), `models` (inputs from speech only: the text of each model of the audio service, by the configuration ID of the model), `context_terms` (inputs that went to the audio service only: the context terms of the prompt, REQ-022), `language`, `audio` (inputs from speech only), `spoken_text` (reply and notice only: the text after the speech filters, REQ-197), `spoken_words` and `complete` (`speech_timing` only: the words of the speech with their times as in section 8.9, `SpokenWord`, and `false` when a hold or a stop cut the speech; `text` is the spoken text), `agent_session` (the agent session ID of the current agent) and `agent_chat` (the ID of the current agent chat of that agent session; `null` while it is not known).
- The start of a voice connection reads RECORDING_USERS (empty): the recording is on when the list has the username of the conversation. RECORDING_RETENTION (30 days) and RECORDING_STORAGE_MAX (500 MB) are read at each use.
- The cleanup of the shared part runs at the start and then each RECORDING_CLEANUP_INTERVAL (24 h). It deletes whole recordings of all conversations, oldest first, and never a current recording. It deletes each folder of an earlier version in `sessions/` that is older than RECORDING_RETENTION (30 days). A failure of the recording or of the cleanup does not stop the command.

History (REQ-183 to REQ-185):

- The output channel `history` of a conversation with the history store writes each conversation entry: an input (spoken or typed), a reply and a notice, with the spoken text of a reply and of a notice. It writes no cue, no message and no sound. The pipeline adds the spoken words of a reply or a notice when its speech ends (REQ-198).
- The channel writes also when the conversation has no connection (REQ-183).
- A conversation reads its last HISTORY_LOAD (50) entries through the conversation API (section 6.2.1).
- The cleanup of the shared part deletes the entries older than HISTORY_RETENTION (30 days), at the start and then each HISTORY_CLEANUP_INTERVAL (24 h).
- After a failure of a write to the history store, the command continues. A failure of a read gives no entries. After each failure, the output gets its answer without an entry key: no other channel waits for it.

Parts in another language (REQ-154):

- The pipeline gives each sentence and the language of its output to `multilingual`, unless the MULTILINGUAL_METHOD of the voice pair is `none`. The voice pair is the one of the user for the language of the sentence, read for each sentence (REQ-206).
- `multilingual` gives each word a language, as REQ-154 says, with FOREIGN_MARGIN (1.0) and OWN_COMMON_MIN (4.5). The frequencies come from `wordfreq`.
- An identifier has IDENTIFIER_LANGUAGE (`en`): a word with `_`, `/` or `.` inside, a CamelCase word, or a word with letters and digits. A word that no language knows, a number and a word of one letter keep the language of the sentence.
- Neighbouring words of one other language make one part. The punctuation stays in the language of the sentence.
- A sentence with no part in another language is spoken as before.
- The voice pair gives the voice of the sentence and the voice for the other language. A change of VOICES or VOICE_PAIRS applies after a restart.
- `split`: Piper speaks each part with the voice of the voice pair for its language. `engines` cuts the silence at the ends of each part to SPLIT_PAD (40 ms) and joins the parts at the sample rate of the voice of the sentence.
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
        FEN["front end start"]
    end
    VC["voice_client<br/><i>shared API, conversation of DISCORD_USER, segmenter</i>"]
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
| `bot` | The Discord bot: the presence in the voice channel, the text channel, typed commands, reactions, the bot watchdog. After the voice connection ends, the bot watchdog tries to join the voice channel again every VOICE_REJOIN (10 s) (REQ-200). Logs in DISCORD_USER without a password and opens its conversation with no history store (REQ-165, REQ-203). Gives DISCORD_GUARD_ENABLED (false) to the guard of the conversation at the start of the connection and at each utterance (REQ-208). Without a valid user session, it answers each request with the reason and logs in again at the next one. Connects Discord to the conversation API. Starts the connection of the conversation when it joins the voice channel, and ends it when it leaves. Ends an utterance (see below). |
| `capture` | Receives the audio of each speaker from Pycord. Plays the stream of each output into the voice channel: Pycord reads a frame of 20 ms each 20 ms; without audio, an open stream gives silence and counts the underrun. |
| `audio` | Converts 48 kHz stereo to 16 kHz mono with soxr. Converts the stream of parts of voice_client to 48 kHz stereo for the playback, with one resampler of voice_client for each output. |
| `menus` | The command channel (UI-02). Shows the list of the commands of the conversation as numbered text, and its menus. Changes a text `[number] [value]` into a command run of the conversation API (REQ-178). Holds no command logic. |
| `logchannel` | A log handler of `logs`. It gets the log lines of the process and the `log` events of the agents. It gives them in batches to `bot`. `bot` posts them in the log channel. The component of an agent line is the name of the agent. Merges similar lines. Drops the lowest level when too many lines wait (REQ-087). |
| `install_pycord` | Installs Pycord from the archive of the pinned commit, with a patch. |
| `settings` | The configuration of discord_bot in its default file and its local file `discord.yaml`: its keys, their validators, the keys that apply at once, the allowed users, the vault reference of the bot token and the gap of the text channel (section 8.4). |
| front end start (`frontend`) | The entry of discord_bot for process: its configuration, its secret references and its check of DISCORD_USER and of the Discord IDs. It starts and stops the bot with the shared API of voice_client. |

End of an utterance:

- `bot` gives the audio of each speaker, as 16 kHz mono, to the segmenter of that speaker.
- `bot` ends the utterance when the segmenter finds its end, or when Discord sends no more frames of the speaker for SILENCE_TIMEOUT (1500 ms).
- Then `bot` gives the utterance to the conversation.

### 5.3 livekit_bot

```mermaid
flowchart TD
    CA["Reverse proxy"]
    LK["LiveKit server"]
    P["process"]
    subgraph LB["livekit_bot"]
        FEN["front end start<br/><i>frontend</i>"]
        LOG["login endpoint"]
        TOK["token maker<br/><i>livekit-api</i>"]
        RL["room link<br/><i>one room for each user, reconnect loop</i>"]
        RS["room server<br/><i>sdk, livekit_sdk: LiveKit Python SDK</i>"]
        SR["server restart<br/><i>check of the public address</i>"]
        subgraph CO["connection, one for each user"]
            CON["presence and Hello"]
            AIN["audio in"]
            AOUT["audio out"]
            CS["content sender"]
            HR["history reader"]
            RPC["requests<br/><i>RPC handlers</i>"]
        end
    end
    VC["voice_client<br/><i>shared API, conversations of the app</i>"]
    WB["web<br/><i>web server, login path</i>"]
    HO["hostops"]

    P --> FEN
    FEN --> LOG
    FEN --> RL
    CA -->|POST /v1/login| WB
    WB -->|request of the web server| LOG
    LOG -->|login of a user| WB
    LOG -->|join the room of the user| RL
    LOG -->|check after the join| SR
    SR -->|announced addresses, leave each room| RL
    SR -->|restart of the container| HO
    LOG --> TOK
    RL --> TOK
    RL -->|join, leave| RS
    RL <-->|session of the room, room still needed| CON
    RS <-->|participant: WebSocket, UDP| LK
    RS -->|join and leave of the app, loss of the room| CON
    RS -->|audio frames, mute| AIN
    RS -->|RPC calls of the app| RPC
    CON -->|user session, open a conversation, connection| VC
    RPC -->|Hello| CON
    RPC -->|typed commands, command runs, user settings, password change| VC
    AIN -->|segmenter, utterances| VC
    VC -->|speech parts| AOUT
    VC -->|outputs, states, command output| CS
    CON -->|start items| CS
    CON -->|start items| HR
    HR -->|last entries| VC
    HR --> CS
    CON -->|track speech| AOUT
    CS -->|text streams| RS
    AOUT -->|track speech| RS
```

| Component | Responsibility |
| --- | --- |
| login endpoint (`login`) | The operation `POST /v1/login` of the web server of web (section 6.1). Logs in the user through the login path of web (REQ-169, REQ-170). Asks the room link to join the room of the user. Gives the session ID and the token of the token maker. Ends a user session with no Hello after SESSION_START_WAIT (60 s) (REQ-203). |
| token maker (`tokens`) | Makes the token of the app for one room and one identity with TOKEN_TTL (60 s) (REQ-169). Makes the token of livekit_bot for each room that it joins. Uses the API key and the API secret of the LiveKit server (section 8.5). |
| room link (`rooms`) | Joins and leaves the room of each user as the participant LIVEKIT_IDENTITY (`voice_code.bot`). Keeps the list of the rooms that it must be in. Has its own reconnect loop: after each loss of a room, it tries again every LIVEKIT_REJOIN (5 s), with no limit (REQ-187). Leaves a room ROOM_KEEP (60 s) after the last connection of the user (REQ-171). Makes one join of a room at a time. After each join it checks that the room is still in the list; else it leaves the room again. |
| connection (`connection`) | One object for each user of the app, for the life of the process: the `FrontEnd` of the conversation of the user and the receiver of the events of its room. Opens the conversation `livekit/<user ID>` with the user session of each Hello, and with the history store. Starts and ends the connection of the conversation. Ends the connection when the user session ends (section 8.8). A new participant of the same identity replaces the earlier one (REQ-172). The parts audio in, audio out, content sender, history reader and requests are in this module. |
| audio in (`connection`, `livekit_sdk`) | `livekit_sdk` reads the audio track of the app with `AudioStream` at 16 kHz mono. `connection` gives the frames to the segmenter of the user. Ends an utterance when the segmenter finds its end, or when no frame came for SILENCE_TIMEOUT (1500 ms). DTX, mute and a broken path all give no frames. Attaches the stream again after each new track (REQ-173, REQ-175). |
| audio out (`connection`, `livekit_sdk`) | Publishes the audio track `speech`, and waits at most SUBSCRIBE_WAIT (5 s) until the app gets it: the first sound must not play before. The room must take the track in PUBLISH_TIMEOUT (10 s) (section 6.1). Plays the stream of parts of each output with one `AudioSource` of SPEECH_RATE (48000 Hz) mono and one producer task. Converts each part to this rate with one resampler of voice_client for each output. Reports the end of the playback to the conversation (REQ-174). |
| content sender (`connection`, `messages`) | Turns the outputs, the states and the command outputs of the conversation into content items (section 8.9). It sends no log lines; the status of a state item can be an ERROR line of the current agent (REQ-167). Sends each item as one text stream with the topic `voice_code.content`, in order, with an increasing `seq`. |
| history reader (`connection`) | At each connect, reads the last HISTORY_LOAD (50) entries of the configuration of livekit_bot through the conversation API. Gives them to the content sender before each new entry (REQ-184). |
| requests (`connection`, `messages`) | The RPC methods of livekit_bot: `voice_code.hello`, `voice_code.typed`, `voice_code.run`, `voice_code.replay`, `voice_code.settings`, `voice_code.set_setting` and `voice_code.change_password` (section 6.1). The participant attributes of the app, among them the hold of the speech `voice_code.hold` (section 6.1). `messages` holds the schemas of section 8.9 and checks each payload against its schema. |
| room server (`sdk`, `livekit_sdk`) | `sdk` is the interface of a room server for livekit_bot: join a room, the events of a room, send a text, play audio, answer an RPC call. `livekit_sdk` implements it with the LiveKit Python SDK; only this module loads the SDK. The tests give a fake room server. |
| server restart (`server_restart`, `addresses`) | After the join of each login, compares the public IPv4 address that the LiveKit server announces with the address of the host name of LIVEKIT_PUBLIC_URL. Restarts the server through hostops when they differ (REQ-209, KF-17). |
| front end start (`frontend`) | The entry of livekit_bot for process: its configuration, its secret references and its check of LIVEKIT_PUBLIC_URL. It gives the web server the route of the login endpoint, and starts and stops the room link with the shared API of voice_client. It leaves the room of a user whose user session ended. When it stops, it leaves each room: the apps see the end at once. |
| `settings` | The configuration of livekit_bot: its keys and their validators, in its default file and its local file `livekit.yaml` (section 8.4). A change of each key applies after a restart. |

- livekit_bot uses only the conversation API and the shared API of voice_client. Each behaviour of a conversation comes from voice_client.
- livekit_bot keeps no state on disk.
- The LiveKit Python SDK gives up after about 50 s of outage, and a room that it got back did not always carry the text streams (test with a real LiveKit server, 2026-12-15). Thus the room link does not use its reconnect: when the SDK reports a broken connection, livekit_bot leaves the room, ends the connection of the conversation and joins again with its own loop.
- After a restart of the process, the list of the rooms is empty. livekit_bot joins a room again only at a login. The app sees that livekit_bot left the room and logs in again.
- The track IDs change after a full reconnect. The audio in and the audio out attach again to the new tracks.

### 5.4 process

| Component | Responsibility |
| --- | --- |
| `__main__` | The entry point of the image. No argument starts the process. `download` only downloads the models. |
| start (`start`) | Loads the configuration of each component. Sets up the logs with the log levels of process. Opens the one credential store with VAULT and CREDENTIALS_SOCKET, and preloads the secrets of voice_client and of each front end that is on. Downloads the models. Makes the shared part of voice_client and loads the models one time. Makes the web server with the configuration of web, makes the console and starts the web server. Starts each front end that DISCORD_ENABLED (true) and LIVEKIT_ENABLED (false) turn on. Stops all front ends when one ends, and ends with the exit code of that front end: 0, or 1 after an error (REQ-166). At a restart from the console, it stops each front end RESTART_WAIT (1 s) after the answer and ends with RESTART_EXIT_CODE (3) (REQ-061). On SIGTERM, e.g. of a deploy, it stops each front end and ends with 0. |
| `settings` | The configuration of process: the sections `frontends`, `logging` and `credentials` (section 8.4). Loads the configuration of each component from its default file and its local file, and gives each one the check for the start. |
| `frontends` | The protocols `FrontEndStart` and `RunningFrontEnd`: what a front end gives to process. |

- A front end gives process one front end start (sections 5.2, 5.3). process calls no other part of a front end.
- process gives each component its own configuration. It checks the configuration of each front end that is on only.
- The version of a release is the version of `components/process/pyproject.toml` (section 9.4).
- The `Dockerfile` of the image and `run.sh` with the commands on the host are in `components/process`.

### 5.5 admin_console

```mermaid
flowchart TD
    BRW["Web browser"]
    subgraph AC["admin_console"]
        CON["console<br/><i>pages, forms, templates</i>"]
        SES["sessions<br/><i>end times, form token, notices</i>"]
        VAL["values<br/><i>settings of the service</i>"]
        SET["settings"]
    end
    VC["voice_client<br/><i>users, broker link</i>"]
    WB["web<br/><i>web server, login path</i>"]
    P["process"]

    BRW -->|requests under /admin| WB
    WB -->|request of the web server| CON
    P -->|makes, gives the restart| CON
    CON --> SES
    CON --> VAL
    CON -->|accounts, agents, status| VC
    SES -->|login| WB
    SES -->|user session| VC
    P -->|the configuration of each component| VAL
    P --> SET
```

| Component | Responsibility |
| --- | --- |
| `console` | The pages and the changes of the console (REQ-205, UI-05, section 6.1). Makes each page as complete HTML from templates. Checks each form. Writes the log line of each change. |
| `sessions` | The user sessions of the console, with CONSOLE_IDLE (30 min) and CONSOLE_SESSION_MAX (12 h). The token of the forms. The result of a change for the next page. |
| `values` | The settings of each component with their values, their defaults and their form fields, by component and section (REQ-065). Changes a value or sets it back to its default in a copy of the configuration of its component, and gives the copy back to the component: the component checks it and writes its own local file. Sets the log levels in the configuration of process. Refuses a setting that is read-only. |
| `settings` | The configuration of admin_console: the section `console`, in its default file and its local file `console.yaml` (section 8.4). |

- The browser gets all files from the process: the pages, one style sheet and the library htmx. htmx loads the parts of a page that need an agent, so that the page does not wait for them.
- The read-only settings are the sections `credentials`, `database`, `web`, `models` and `host_models` of each component, and each reference of a secret.
- The console never writes a file of a component itself.

### 5.6 web

```mermaid
flowchart TD
    CA["Reverse proxy"]
    P["process"]
    subgraph WB["web"]
        SRV["web server<br/><i>server: aiohttp</i>"]
        ADR["client address<br/><i>addresses</i>"]
        LGN["login path<br/><i>logins</i>"]
        LIM["login limit<br/><i>login_limit</i>"]
        WST["settings"]
    end
    VC["voice_client<br/><i>users</i>"]
    LB["livekit_bot"]
    AC["admin_console"]

    CA -->|HTTP requests| SRV
    P -->|configuration, start, stop| WST
    WST --> SRV
    WST --> LGN
    SRV --> ADR
    LB -->|route, login| SRV
    AC -->|routes, login| SRV
    LB -->|login of a user| LGN
    AC -->|login of an administrator| LGN
    LGN -->|address of the client| SRV
    LGN --> LIM
    LGN -->|password check, user session| VC
    VC -->|count of a wrong current password| LGN
```

| Component | Responsibility |
| --- | --- |
| web server (`server`) | The one web server of the process (section 6.1). livekit_bot and admin_console give it their routes. It limits the size and the time of a request. |
| client address (`addresses`) | The address of a client: the sender of the connection, or the client that a trusted proxy of WEB_TRUSTED_PROXIES (empty) names. |
| login path (`logins`) | The login with a password of the app and of the console (REQ-169, REQ-170). Refuses a blocked login, limits the logins that wait to LOGIN_QUEUE_MAX (50), runs one check at a time and asks voice_client to check the account and the password. Counts each wrong password. Counts a wrong current password at a change of the own password for voice_client. Limits the log lines of the refused logins. |
| login limit (`login_limit`) | The counts, the blocks and the limits of the failed logins, in memory (section 6.1). |
| `settings` | The configuration of web: the sections `web` and `login`, in its default file and its local file `web.yaml` (section 8.4). Makes the web server and the login path. A change of each key applies after a restart. |

## 6. Interfaces

### 6.1 Container interfaces

**Voice client: Agent Broker.** The voice client uses the client library of the Agent Broker (the broker API and the client library of gustav_agent_broker). HTTP to BROKER_URL (`http://gustav_agent_broker:38443`), with the login of the Agent Broker (section 8.5). The connection has no TLS: it stays in the Docker network `gustav` (section 9.2). It uses:

| Part | Use |
| --- | --- |
| Broker client | One for the process, made with BROKER_URL and CLIENT_ID (`voice_code`). Reads the broker stream. Lists the agents, and the models of an agent. Starts, stops and restarts an agent, and reads and sets its configuration (console). Lists the agent chats and the workspaces of a user. Deletes an agent chat of the user (command 6). Deletes a user at an agent; lists and drops the open deletions (console). Creates an agent session of the user of a conversation, with a new agent chat. Returns a session client for a stored agent session ID. Deletes an agent session of another user (REQ-142). |
| Session client | One for each conversation and its current agent. Sends the commands with the mode (`voice` or `text`). Sets the instructions. Selects a new agent chat (commands 3, 4 and 6) or an existing agent chat (command 5). Gives the events of the session stream. Closes after a change of agent. |

Use of the Agent Broker:

- One broker client with CLIENT_ID (`voice_code`). It reads the broker stream: the lifecycle and log events of the agents. A `lifecycle` notice of an agent goes to each conversation with that current agent. A `log` event goes to the log listeners. It names no agent session: it can come from the work of another user. Thus an ERROR line is a status only for the conversations of an administrator: each open one whose current agent is that agent (REQ-037, REQ-167). The conversation reads the account type of its user when the line comes. Then it tells its front end the new latest status.
- The agent of a new conversation is a user setting; its service default is AGENT (`claude`). A command of a conversation changes its current agent (REQ-141, UI-02). The database holds the current agent of each conversation.
- Each conversation names its own user at the Agent Broker by the user ID of the account. The Agent Broker and the agents never get a username.
- The database holds one agent session ID for each conversation and each agent that the conversation used.
- For the current agent, the conversation takes its stored agent session ID. Without it, or for a gone agent session, it creates an agent session of its user. The new agent session has a new agent chat. The conversation stores the new ID (REQ-142).
- The answer to the instructions of a stored agent session gives its user. A stored agent session of another user than the user of the conversation is treated as gone. No event and no command of a stored agent session goes through before its user is known: when the Agent Broker does not answer at the open, the voice client reads the user later, and at each connect of the session stream. The voice client sends `DELETE /agents/{agent}/sessions/{id}` and creates a new agent session. The agent chat of the deleted agent session stays at the agent (REQ-142). Two conversations never share an agent session.
- The agent session is gone when the Agent Broker answers `404` for the session stream or for a command. After a `404` for a command, the voice client drops that command and says so (REQ-142).
- Each agent session has one current agent chat. The agent chat holds the workspace, the model and the messages. The conversation keeps the current agent chat in memory. It reads the agent chat from these sources:
  - the answer to a new agent session, and the answer to a selected agent chat;
  - the answer to the instructions of a stored agent session; if the setting fails and the agent session is not gone, `GET /agents/{agent}/sessions/{id}`;
  - `GET /agents/{agent}/sessions/{id}` at each connect of the session stream: a connect gives no event `chat`;
    a newer agent chat from another source wins over this answer;
  - the event `chat`.
- The workspace of a new agent chat is the one that the command New chat in… gives, or the one of the current agent chat for the command New chat. Another new agent chat gets the workspace of the agent chat that the user changed last at this agent, else DEFAULT_WORKSPACE (`default`). Its folder is below the folder of the user ID at the agent. The voice client sends `force`: the agent makes a folder that does not exist.
- The command New chat in… reads `GET /agents/{agent}/workspaces` with the user ID.
- The model of a new agent chat is the one that the user selected for the agent, while `GET /agents/{agent}/models` has it. Else it is AGENT_MODEL (`default`), one value for each agent. With `default`, the voice client sends DEFAULT_MODEL of the agent.
- The voice client gives its instructions with a new agent session. It gives them as a setting of a stored agent session when it opens it (REQ-159). The agent applies a setting only when it differs. The instructions are SYSTEM_PROMPT. SYSTEM_PROMPT, AGENT_KITS and KIT_COMMAND apply after a restart.
- A new agent chat gets the kit command: one command with the mode `text`, the text KIT_COMMAND with the list of the kits of AGENT_KITS in place of `{kits}` (REQ-194). With an empty AGENT_KITS or an empty KIT_COMMAND, no agent chat gets a kit command. The agent treats a command as a request of the user. It does not treat the instructions in this way, and can refuse to clone a kit that only the instructions name.
  - The conversation sends the kit command to the agent chat of a new agent session and to the agent chat of the commands New chat and New chat in….
  - It sends it also after an event `chat` with an agent chat that it did not select, if `created_at` of that agent chat is later than `created_at` of the earlier current agent chat. This is an agent chat that the agent made, e.g. after `/clear`.
  - The conversation keeps the IDs of the agent chats that got the kit command in memory. An agent chat gets the kit command one time in a run of the process.
  - The kit command waits while the agent works. Each other command of the conversation waits until the kit command is sent, DELIVERY_TIMEOUT at most.
  - The reply to the kit command is an output of the kind `kit_reply` (section 6.2). It does not change the current language.
  - If the delivery of the kit command fails, or a notice `command_failed` or `command_dropped` names it, the voice client does not send the kit command again.
- The command New chat makes a new agent chat the current agent chat of the agent session of the conversation (REQ-160). The agent session, its ID and its session client stay. The earlier agent chat stays at the agent.
- New chat with no open agent session opens the stored agent session first. If it must create an agent session, the new agent session has a new agent chat already. Then it makes no second agent chat.
- While a command runs, the Agent Broker answers the new agent chat with `409` `busy`. The command output shows a line that tells it. Nothing changes. Another `409` gives the line "no new chat" with the error.
- The command Chats reads `GET /agents/{agent}/chats?user={user}` with the user of the conversation (REQ-188). It sorts the agent chats by `last_modified`, the newest first, and shows CHAT_LIST_MAX (20) of them.
- A selected agent chat goes to `POST /agents/{agent}/sessions/{id}/chat` with its ID (REQ-189, KF-11). The answer `Session` gives the new current agent chat. `409` `busy`, `409` `chat_in_use` and `404` `not_found` give a line and no change.
- The command Delete chat lists the agent chats as the command Chats does. A selected agent chat needs a confirmation. Then it goes to `DELETE /agents/{agent}/chats/{chat}` (REQ-196).
- For the current agent chat, the voice client first makes a new agent chat the current agent chat, as the command New chat does. Then it deletes the earlier agent chat. A failure of the new agent chat stops the command: the agent chat stays. A failure of the deletion after the new agent chat keeps the new agent chat: the line shows it.
- The Agent Broker deletes an agent chat that is not current also while a command runs. Thus the voice client refuses the deletion itself while the state of the agent session is `working`.
- `202` of the Agent Broker gives a line: the agent did not confirm the deletion yet, and the Agent Broker tries again.
- `409` `busy` and the state `working` give a line, and the confirmation can be sent again. Another error of the Agent Broker gives a line, and the confirmation can be sent again. `409` `chat_in_use` and `404` `not_found` give a line and end the command.
- A change of the current agent between the list and the confirmation ends the command with a line. Nothing is deleted.
- A `404` for the agent session gives a new agent session with a new agent chat. If the stream reader made a new agent session already, the conversation uses that agent session.
- The event `chat` of the session stream gives the new current agent chat, e.g. after `/clear` of the agent. The conversation keeps it. The event gives no output. livekit_bot sends the new state (REQ-176). The `lifecycle` notices stay outputs (section 8.2).
- The voice client sends no effort and no tool policy. The defaults of the agent apply.
- One session client is open for each conversation at a time. After a change of agent, the old session client stays until it expects no more events, at most OLD_SESSION_WAIT (600 s). Then it closes (KF-06).
- A change to another agent session of the same agent is out of scope.

- `503` `agent_unavailable` of the Agent Broker is the reason "unreachable" (REQ-027). The voice client waits and tries again.

- When the session stream breaks, or gives no data for HEARTBEAT_TIMEOUT (45 s) of gustav_agent_broker, the voice client speaks the message "unreachable" one time, if no command is in delivery (REQ-042).
- The session client of the client library connects the session stream again every RECONNECT_INTERVAL (5 s) of gustav_agent_broker, until the stream works. The key `server.reconnect_s` gives the value to the client library.
- After the connect, the Agent Broker gives the state of the agent session. It gives the last reply again, if the reply is not older than REPLY_REPLAY (600 s) of gustav_agent_broker and no stream got it.

- Configuration and control of an agent (KF-05): only the console uses them (REQ-153, REQ-066).
- Deletion of a user (KF-16): the voice client sends `DELETE /agents/{agent}/users/{user_id}` for each agent. `204` and `202` accept the deletion: the Agent Broker repeats it until the agent confirms it. Each other answer keeps the account locked, and the voice client tries again (REQ-204). `GET /deletions` and `DELETE /deletions/{deletion}` give the console the open deletions.

- The old session client waits at most OLD_SESSION_WAIT (600 s) for the reply of a running command. It gives no later event.
- When a conversation opens, it takes the agent session of its current agent with the steps of KF-06 (REQ-142).
- Change of agent (KF-06): the front end shows the list of the agents and sends the choice: the `menus` of discord_bot as text, the app with a touch (UI-02). An unknown name gives an error line and no change.
- The agent session is gone when the Agent Broker answers `404` for the session stream or for a command.
- After a change of agent, the other conversations keep their current agents and their agent sessions.

- After a switch of the agent chat (KF-11), the agent session and its ID stay. The next command of the conversation goes to the selected agent chat (REQ-189).

**Voice client: audio service.** HTTP, `POST /v1/audio/transcriptions` at AUDIO_SERVICE_URL (`http://gustav_audio_service:38445`) (the HTTP API of gustav_audio_service). Form fields:

| Field | Value |
| --- | --- |
| `file` | The utterance, WAV with 16 kHz mono PCM |
| `model` | TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) |
| `prompt` | VOCABULARY_PROMPT, then the context terms of the last reply (REQ-022); no field when both are empty |
| `priority` | `true`, always |
| `audio_preprocessing` | `true`, always |
| `speakers` | `identify` only when the owner check is on ("Owner check" below); no field when it is off |
| `response_format` | `verbose_json`, always |

Use of the audio service:

- The audio service does the speech to text (the HTTP API of gustav_audio_service). The voice client loads no speech recognition model.
- The transcriber sends `POST /v1/audio/transcriptions` to AUDIO_SERVICE_URL (`http://gustav_audio_service:38445`). Section 6.1 gives the fields.
- TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) is the ID of a configuration or an alias of the audio service. The voice client sends it for each clip. It does not select the model by the length of the clip (REQ-023).
- Each request is a priority request. With `audio_preprocessing`, the audio service transcribes only the speech parts of the clip.
- The voice client sends no language. The audio service detects the language of each clip (REQ-007).
- The voice client always asks for `verbose_json`. It uses the `text` of the result.
- The voice client reads the field `transcriptions` of the result: the text of each model. It applies the filters of REQ-161 to the text, the language and these texts. The speech time of AGREE_BELOW (1300 ms) and the speech probability of SHORT_SPEECH_MIN (0.78) come from its own segmenter. An audio service that gives no such field gives only the filters of the text and the language.
- The audio service is not reachable or answers with an error: the voice client speaks the message "error" and drops the utterance (REQ-020).
- The audio service answers `429`: the voice client tries again until DELIVERY_TIMEOUT (30 s) ends. It waits the time of the header `Retry-After` before each try.

Owner check:

- OWNER_IDENTITY (empty) is the speaker identity of the owner in the results of the audio service.
- The owner check is on only if OWNER_IDENTITY is set and OWNER_FILTER_ENABLED (false) is true.
- Off: the voice client sends no `speakers` field and accepts the command of each speaker.
- On: the voice client sends `speakers=identify`. It accepts the command only if the `identity` of the speaker in the result is OWNER_IDENTITY.
- On, and the identity is another identity: the voice client drops the command with no spoken message.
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

**web: web server.** HTTP/1.1 on each address of WEB_LISTEN (`0.0.0.0`), port WEB_PORT (38447). One web server for the process: the login endpoint of livekit_bot and the console of admin_console. The reverse proxy gives the public HTTPS with its certificate (section 9.5).

- The web server listens with no TLS. It tries an address that is not available again every WEB_LISTEN_RETRY (30 s); the process and discord_bot continue. Only when livekit_bot is the only front end and no address is available, the start fails.
- A request body has at most WEB_BODY_MAX (256 KiB) and must be complete in WEB_BODY_TIMEOUT (5 s). After a body that is refused, the web server closes the connection in WEB_LINGER (1 s).
- A connection that gives no complete request in WEB_IDLE_TIMEOUT (15 s) closes with no answer. This limits the time for the headers of a request. It closes also an idle connection of the proxy.
- A request that is no valid HTTP gets the answer of the HTTP server. The log gets only the class and the place of such an error, never a text of the request or a traceback. These lines count as refused logins.

**livekit_bot: login endpoint.** One operation of the web server, with JSON bodies. The schemas are in section 8.9.

| Operation | Description |
| --- | --- |
| `POST /v1/login` | Body `LoginRequest`. Checks the block of the address and the limit of the username (REQ-170, KF-12), then the username and the password (REQ-168, REQ-169). Joins the room of the user if livekit_bot is not in it (KF-07). Checks the public address of the LiveKit server (KF-17). Answer `200` `LoginResult`: the public address of the LiveKit server, the room, the identity, a token with TOKEN_TTL (60 s) and the session ID. |
| Errors | `LoginError` with `error` and `message`. `400` `bad_request`: no JSON, a missing field, a body over LOGIN_BODY_MAX (4 KiB), a body that is not complete in WEB_BODY_TIMEOUT (5 s), or a field with a wrong type; it counts no failed login. `401` `invalid_login`: an unknown username or a wrong password, one answer for both; it counts one failed login of the address and one of the username. `429` `blocked`: the address is blocked, or the username is limited and the address is no known address of it; the header `Retry-After` gives the seconds until the end. `503` `unavailable`: no connection to the LiveKit server, a failed join of the room, a restart of the LiveKit server (REQ-209), a database that does not answer, or LOGIN_QUEUE_MAX (50) logins that wait. |

The limit of the failed logins is in web. The login endpoint and the login of the console come through the login path of web. The limit applies to them and to the current password of a password change. voice_client checks the account and the password:

- An unknown username takes the same time as a wrong password.
- The logins with a password run one at a time. The logins and the changes of the accounts run one at a time.
- Only a wrong password counts as a failed login. A refusal for another reason, e.g. a login of the console without an administrator, counts nothing.
- The address of a login is the sender of the TCP connection. Only when the sender is in WEB_TRUSTED_PROXIES (empty), the header `X-Forwarded-For` counts: the address is the last one of the header that is not in WEB_TRUSTED_PROXIES. A proxy writes the address of its sender at the end of the header: a client cannot give that address. A sender that is not in WEB_TRUSTED_PROXIES and sends no such header is the client.
- An IPv4 address in the IPv6 form counts as the IPv4 address. The addresses of one IPv6 network with a prefix of 64 bits count as one address: one client has all the addresses of such a network.
- The address of the client is not known in two cases: a sender that is not in WEB_TRUSTED_PROXIES sends the header, or the header of a sender in WEB_TRUSTED_PROXIES is missing, holds a text that is no address, or holds only trusted proxies. Such a sender is a proxy, and all its clients would count as its one address: the failed logins of one client would block each client.
- For a login with no known address, the block and the count of an address do not apply. The limit of the username applies, and no address is a known address for it. The login makes no known address.
- Each such login gives a WARNING with the cause, the key `web.trusted_proxies` and the address of the sender. The sender is a proxy of the host, not a client. The line counts as a line of a refused login: it comes again as long as the cause stays, at most LOGIN_LOG_LINES (5) lines in LOGIN_LOG_INTERVAL (60 s).
- The cost: a program that reaches an address of WEB_LISTEN directly gets no block of its address when it sends the header. WEB_LISTEN is not reachable from the internet (section 9.5).
- A network with the prefix length 0 in WEB_TRUSTED_PROXIES stops the start: each sender would be a trusted proxy. At its start, the web server writes WEB_TRUSTED_PROXIES to the log at INFO.
- Block of an address: a failed login counts for its address in a sliding time of LOGIN_WINDOW (30 min). The failed login number LOGIN_ATTEMPTS_MAX (5) of an address starts a block of LOGIN_BLOCK (30 min). Each login from a blocked address gives `429`, for each username and each password.
- Limit of a username: a failed login counts also for its username, from all addresses, in the same sliding time. The failed login number LOGIN_USER_ATTEMPTS_MAX (20) of a username starts a limit of LOGIN_BLOCK (30 min). A login of a limited username gives `429`, but not from a known address of the username.
- A known address of a username is the address of a login of that username that succeeded. web keeps the last LOGIN_KNOWN_ADDRESSES_MAX (20) of each username.
- A login with `429` is not checked, counts nothing and does not extend a block or a limit. During a limit, a failed login from a known address counts only for the address.
- A login that succeeds changes no count. Thus a user cannot clear the count of an address for guesses of the password of another username.
- An unknown username gets the same counts, the same limit and the same answers as a username of an account. The table "The answer to a login in each state" shows each case.
- The counts and the blocks of the addresses hold at most LOGIN_TRACKED_MAX (100000) addresses. The counts and the limits of the usernames hold at most LOGIN_TRACKED_MAX (100000) usernames. An ended entry goes at the next login. When one of the two is full, its oldest count goes, then its oldest block or limit. The count and the limit of a username of an account always stay.
- The log is the audit record of the logins. It gets each login that succeeds at INFO with its username and its front end. It gets the start of a block at WARNING with the address, and the start of a limit at WARNING with the username. No other line holds the address of a client. It never gets a password or a token.
- A log line holds a username only when an account has it: a person can type a password into the field of the username. For each other username the line has the text `an unknown username`.
- The log gets at most LOGIN_LOG_LINES (5) lines of refused logins in LOGIN_LOG_INTERVAL (60 s). Then one WARNING gives the number of the others. While the flood goes on, the log gets only this number. The start of a block counts as such a line. The start of a limit of a user with an account always comes into the log.
- A body that is not readable, e.g. a client that ends in the body or a wrong content encoding, gives `400` `bad_request`.

The answer to a login in each state:

| State | Login | Answer |
| --- | --- | --- |
| No block and no limit | Each username from each address | The check of the password: `200` or `401` |
| The address A is blocked | Each username from A, also with the right password | `429` |
| The address A is blocked | Each username from another address | The check of the password |
| The username U is limited | U from an address that is no known address of U, also with the right password | `429` |
| The username U is limited | U from a known address of U | The check of the password; a failed login counts for the address |
| The username U is limited | Another username from each address | The check of the password |
| Each state | A login with no known address of the client (section 6.1) | No block of an address applies and no address is counted. `429` when its username is limited, else the check of the password |

What a person gets:

| Person | Result |
| --- | --- |
| A stranger guesses from one address, fast or one try each 15 s | The address is blocked after LOGIN_ATTEMPTS_MAX (5) failed logins. The user logs in from each other address. |
| A stranger and the user have the same address, e.g. one NAT | The block of the address refuses the user too, for LOGIN_BLOCK (30 min). |
| The user types a wrong password LOGIN_ATTEMPTS_MAX (5) times in LOGIN_WINDOW (30 min) | The address of the user is blocked. A login from another address works. |
| Strangers guess the password of one username from many addresses | The username is limited after LOGIN_USER_ATTEMPTS_MAX (20) failed logins. The user logs in only from a known address. |

- The counts, the blocks, the limits and the known addresses live in the memory of the process. A restart of the process clears them.
- A connection that exists continues during a block and during a limit.

**admin_console: console.** HTML pages under `/admin` of the web server (REQ-205, UI-05). Each change is a form. After a change, the browser goes back to the page, which shows the result.

| Path | Method | Use |
| --- | --- | --- |
| `/admin` | GET | Leads to Service config |
| `/admin/login` | GET, POST | The login. A login that fails gives the page with the reason: `401`, `429` with `Retry-After`, or `503` |
| `/admin/logout` | POST | Ends the user session of the console |
| `/admin/config` | GET | The settings of the service |
| `/admin/config/set`, `/admin/config/reset` | POST | Change a setting; set it back to its default (REQ-065) |
| `/admin/config/agents` | GET | The part with the settings of the agents |
| `/admin/config/agent` | POST | Change a setting of an agent (REQ-066) |
| `/admin/commands` | GET | The status and the log levels |
| `/admin/commands/agents` | GET | The part with the agents and their states |
| `/admin/commands/agent` | POST | Start, stop or restart an agent (REQ-153) |
| `/admin/commands/level` | POST | Set a log level (REQ-064) |
| `/admin/commands/restart` | POST | Restart the service (REQ-061) |
| `/admin/users` | GET | The accounts |
| `/admin/users/add`, `/admin/users/type`, `/admin/users/password`, `/admin/users/discord`, `/admin/users/end`, `/admin/users/delete` | POST | The changes of an account (REQ-168, REQ-201, REQ-203, REQ-204) |
| `/admin/users/deletions` | GET | The part with the open deletions of the Agent Broker |
| `/admin/users/drop` | POST | Drop an open deletion |
| `/admin/static/` | GET | The style sheet and the script |

- The session ID is in the cookie `__Host-voice_code_console` with `Secure`, `HttpOnly` and `SameSite=Strict`. It is no part of an address or of a page.
- Each request needs a valid user session of an administrator. Else the answer leads to the login. The account type is read at each request.
- Each form carries the token of its user session. A form without this token, or with an `Origin` of another host, gives `403` and changes nothing.
- Each answer forbids content of another host, scripts in the page, a frame of another page, and a copy in a cache.
- The page of a restart loads the login page after 30 s.

**livekit_bot: room protocol.** The app and livekit_bot are the participants of the room of a user. The messages and their schemas (section 8.9) do not depend on LiveKit. LiveKit carries them as text streams and RPC: both keep the order. livekit_bot sends no data packets: Android can deliver them out of order.

| Participant | Identity | Publishes |
| --- | --- | --- |
| The app | The user ID | The audio track `microphone`: Opus, with DTX and redundant audio (RED) as the SDK defaults. RPC calls to livekit_bot. Its participant attributes. |
| livekit_bot | LIVEKIT_IDENTITY (`voice_code.bot`) | The audio track `speech`. Text streams to the app. Answers to the RPC calls. |

- The room of a user is `voice_code.<user ID>`. A token of the app allows only its room, with its user ID as identity: join, publish from the source `microphone`, publish data, subscribe and update its own participant attributes.
- The token of livekit_bot allows the room that it joins: join, publish audio, publish data and subscribe. livekit_bot makes a new token for each join.
- A join with an identity that is already in the room ends the earlier participant. Thus a new connection of the user replaces the earlier one (REQ-172, KF-09).
- A `.` is not a character of a user ID. Thus no user ID is LIVEKIT_IDENTITY.

| Message | Direction | Carrier | Schema | Description |
| --- | --- | --- | --- | --- |
| Hello | app → livekit_bot | RPC `voice_code.hello` | `Hello` → `Welcome` | The first call after each join. Gives the protocol version and the session ID of the login (REQ-203). The answer gives the conversation. Then livekit_bot sends the start items (KF-07). Before Hello, livekit_bot sends no item and plays no audio. |
| Typed command | app → livekit_bot | RPC `voice_code.typed` | `TypedCommand` → `Accepted` | A typed command of the conversation (REQ-177). The answer comes at once. The content items `entry` and `delivery` follow. |
| Command run | app → livekit_bot | RPC `voice_code.run` | `CommandRun` → `Accepted` | Runs a command of the list of the conversation, with its choice and its value (REQ-178). The content item `command_output` gives the output. |
| Replay | app → livekit_bot | RPC `voice_code.replay` | `Replay` → `Accepted` | The start or the stop of the replay of a conversation entry (REQ-193, KF-14). |
| User settings | app → livekit_bot | RPC `voice_code.settings`, `voice_code.set_setting` | `SettingsRequest`, `SettingChange` → `Accepted` | Reads the user settings; changes one (REQ-207). The content item `settings` gives the result: all user settings, or the reason of a refused change. |
| Password change | app → livekit_bot | RPC `voice_code.change_password` | `PasswordChange` → `Accepted` | Changes the password of the user (REQ-201, REQ-207). The content item `password` gives the result. |
| Content item | livekit_bot → app | Text stream, topic `voice_code.content` | `ContentItem` | One item in each text stream: `state`, `entry`, `history_end`, `delivery`, `catalog`, `command_output`, `settings` or `password` (REQ-176, REQ-184). |
| App attributes | app → livekit_bot | Participant attributes of the app | `AppAttributes` | The state that the app owns: the hold of the speech (REQ-191, KF-13) and the guard on or off (REQ-195). |

- LiveKit keeps the order of the text streams of one sender, but an SDK can give two text streams, or two RPC calls, to its handlers at the same time. Thus no side depends on the arrival order of two streams or of two calls. The receiver puts the content items in the order of `seq`.
- `seq` is 1 for the first content item of each load and increases by 1 for each sent item, with no gap and no reuse. An item that is not sent takes no number.
- livekit_bot answers each RPC call from the state at the arrival of the call.
- Each Hello starts the connection again: the Welcome, then the start items with `seq` from 1. A second Hello on the same connection is allowed, e.g. after a reconnect of the SDK of the app, after the error `no_hello`, when the first item of a load did not come, or when livekit_bot joined the room again. A repeated Hello runs no command again and gives the start items of its own load only. The audio track `speech` stays.
- Each accepted Hello gets a load number: `load` of the Welcome. One counter of the process gives the numbers; a number is never used again in the life of the process. Each content item carries the `load` of the Hello that was the last one when the item was made. livekit_bot sends no item of an earlier load after a new Hello: a sender of an earlier load stops. The app drops an item whose `load` is not the `load` of its last Welcome.
- A new Hello ends the output that plays, as a replaced connection does (REQ-172): the output is not played again. Its reply is a history entry of the new load. The delivery result of a typed command of an earlier load is not sent; the command is a history entry of the new load.
- The LiveKit server tells livekit_bot the join of a participant some time after the join (about 3 s in the test with a real LiveKit server, with no STUN server). LiveKit sends a text stream only to a participant that the sender knows. Thus a Hello can come before the join event of its app. livekit_bot answers it at once and sends the start items when it knows the participant: at once for the first Hello after a join event in the last FRESH_PRESENCE (10 s); else after the next join event, at most JOIN_EVENT_WAIT (10 s) with no known participant and PRESENCE_GRACE (2 s) with an older one. A join event in JOIN_EVENT_WAIT (10 s) after a Hello is the participant of that Hello: it ends no connection. If the start items went before it, livekit_bot sends nothing again: the app can have no items, and a new Hello gives them. A second Hello with a known participant can come from an app that replaces it, and the events of the room can come after the Hello. Thus, when the known participant leaves in JOIN_EVENT_WAIT (10 s) after such a Hello, the connection stays and the start items wait for the join event. Without a join event in this time, the connection ends. A repeated Hello of the same app waits PRESENCE_GRACE (2 s) for its start items. A later join event is a new connection: it ends the earlier one and waits for its Hello (KF-09).
- The SDK can give a call to livekit_bot after the leave event of its app. livekit_bot then knows an app only from a call, and no leave event comes for it. Thus an app that is known only from a call must get its join event in JOIN_EVENT_WAIT (10 s); each Hello starts this time again. Without the join event, the connection ends, no start item is sent and ROOM_KEEP (60 s) starts.
- While livekit_bot is not in the room, e.g. it leaves a lost room, it refuses each call with `bad_request`: no item can follow a Welcome. The app sends Hello again.
- A new entry waits for its history write before livekit_bot selects its load. Thus an entry that comes with no connection, and whose write ends after the history read of the next Hello, goes out as a new entry of that Hello. An entry that the read holds is not sent again.
- An output that comes before the end of the first load waits for it: an entry waits for `history_end`, the speech waits for the track `speech`. When the step does not come in LOAD_WAIT (20 s), or the load ends, the output ends and is not sent. An entry stays in the history.
- The room must take an item in SEND_TIMEOUT (10 s), and an audio part in the length of the part and PLAY_MARGIN (10 s). The playback of an output must end in the length of its audio and PLAY_MARGIN (10 s). The room must take the track `speech` in PUBLISH_TIMEOUT (10 s). Else the connection is lost: livekit_bot leaves the room and joins again (KF-10). The item is not sent again; an entry stays in the history.
- Each text of a message of the app and of the Agent Broker that UTF-8 cannot hold, e.g. a half of a surrogate pair, gets the replacement character U+FFFD when it enters.
- An RPC call that livekit_bot refuses gives an RPC error with a code of section 8.9 and a short message. The app shows the message.
- livekit_bot answers each RPC call in RPC_ANSWER_MAX (1 s). Each long work goes on after the answer and gives content items.
- A text stream holds one item of at most 1 MiB. A larger item is not sent. An `entry` with a text over ENTRY_TEXT_MAX (256 KiB) is cut, with the mark `(cut)` at the end.
- The mute of the track `microphone` is a track event of LiveKit, not a message (REQ-175). The state item shows it.
- The participant attributes of the app are state, not messages. livekit_bot reads them at each join of the app and at each change. It applies them at each Hello and at each change after it. A change before the first Hello applies at the Hello. A new participant of the app starts with its own attributes. The end of the connection ends the hold and turns the guard off.
- A change of the hold gives a state item with the new `hold`. The value that the hold has changes nothing.
- The value of the guard applies from the next utterance. A missing attribute, an empty text, or a text that is not `true` or `false`, has no value: the guard keeps the last value of the connection. A connection starts with the guard off (REQ-195).
- At the start of a hold, livekit_bot clears the audio of the track `speech` that waits.
- During a hold, livekit_bot plays no audio: no output waits for the room. Thus PLAY_MARGIN (10 s) does not run. SEND_TIMEOUT (10 s) applies to the content items as before: a room that takes no item is a lost connection, also in a hold.
- The first outputs after a Hello wait for the first load. A hold that the app set before the Hello drops them.
- Sound 1 at the end of the first load comes only when the state is not Speaking.
- A replay needs a Hello before it. The ID is the `id` of a content item `entry`: the ID of the history store. livekit_bot reads the entry from the history store before it answers. A state item with the new `replay` follows. The value `null` tells that the replay ended or was stopped.
- The stop of a replay that does not play or wait changes nothing. At the stop of a replay that plays, livekit_bot clears the audio of the track `speech` that waits.
- A livekit_bot before the version 0.2.0 does not know `voice_code.replay`: it refuses the call with `bad_request`.
- Without a Hello after the join, livekit_bot sends nothing. The user session ends after SESSION_START_WAIT (60 s).
- Each Hello must give a valid session ID of the user of the room; else livekit_bot refuses it with `session_ended`. The app logs in again. The same session ID is valid for each Hello of a connection and for a rejoin.
- When the app leaves, when another connection replaces it, or when the room is lost, its user session stays for SESSION_START_WAIT (60 s). A Hello in this time keeps it. A Hello with the session ID of a newer login ends the earlier user session.
- When the user session ends while the app is in the room, livekit_bot leaves the room: the app sees it at once. Each call after the end gives `session_ended`.
- An answer or an item never holds a password. The result of a password change goes only to the connection that asked for it.

- The LiveKit server carries each message between the app and livekit_bot. The reverse proxy carries the login and the signalling of the app.
- The app sends Hello after each join, also after a rejoin. Each Hello sends the start items again. The app replaces its content with them (KF-09).
- The content items of one load have an increasing `seq`, from 1 after each Hello.
- A Hello can come before the join event of its app (section 6.1). Each output waits for the end of the first load, at most LOAD_WAIT (20 s).
- A login gives a new token. The SDK of the app resumes a short break with the same connection, without a login (a scenario of the QAS of the app).

- The status cues and the messages go the same way as the speech of the reply. They are no content entries. The latest status is a field of the state item.
- The history channel writes the input and the reply also when the connection ends before them (REQ-183).
- The end of the playback is an estimate of the SDK of livekit_bot (`wait_for_playout`).

- When a second device replaces a connection (KF-09), the conversation stays the same. Its agent session and its running command continue (REQ-172).
- The order of the Hello of device 2, the leave of device 1 and the join event of device 2 can differ: section 6.1 gives the behaviour.
- A join with an identity in the room ends the earlier participant: verified with LiveKit server 1.14.0 and two clients of the Python SDK (test with a real LiveKit server, 2026-12-15).

- The hold is the operation "Hold" of the conversation API (section 6.2.1). The channel `voice` of the conversation does the work (REQ-190).
- The content items of the entries go to the app during the hold, as in KF-08. Only the speech is dropped.
- Each Hello applies the hold attribute again. The end of the connection ends the hold. The app sets the attribute before its Hello. The speech waits for the first load (section 6.1): thus nothing is played before this hold.

- Replay (KF-14): an unknown ID gives the RPC error `unknown_entry`. A hold gives the RPC error `speech_off`.
- A reply that comes during the replay waits for its end. Its entry goes to the app at once.
- The replay makes the spoken text of the entry again with the speech filters of now (REQ-197). A content item `speech_timing` with the ID of the entry comes for each sentence before it plays (REQ-198).

**livekit_bot: LiveKit server.** livekit_bot is a participant of the LiveKit server through the LiveKit Python SDK. The deployment project of the target host holds the server (section 9.5).

| Use | Description |
| --- | --- |
| Signalling | WebSocket to LIVEKIT_URL (`ws://livekit:7880`), with a token of livekit_bot for each room. A join without an answer in JOIN_TIMEOUT (15 s) failed. |
| Media | UDP to the media port of the server. ICE over TCP is not used (DC-03). |
| Tokens | livekit_bot makes all tokens with the API key and the API secret of the server (section 8.5). It calls no server API. |
| Public address | LIVEKIT_PUBLIC_URL (empty) is the address of the signalling for the app, through the reverse proxy. The local file of livekit_bot on the host gives it. `LoginResult` gives it to the app. |

- The SDK gives the audio of the app with `AudioStream` at 16 kHz mono, in frames of 10 ms. Silence (DTX), mute and a broken path all give no frames. livekit_bot finds a mute and a loss from the events and the connection state, not from the frames.
- The SDK plays the audio of livekit_bot from `AudioSource`. The source takes only frames with the sample rate and the channels of its creation: SPEECH_RATE (48000 Hz), mono. The voices have other rates, and one output can have parts of different rates: livekit_bot converts each part. At the end of an output it also plays the rest of the resampler; a cut output leaves no rest. One producer task writes the frames. `clear_queue()` stops a playback at once. `wait_for_playout` is a local timer: the end of a playback is an estimate.
- The candidates of the connection of livekit_bot give the addresses that the server announces. Only the public IPv4 addresses count for REQ-209.
- A lone participant keeps a room open. livekit_bot leaves the room of a user ROOM_KEEP (60 s) after its last connection (REQ-171).
- livekit_bot does not use the reconnect of the SDK. When the SDK reports a broken connection, livekit_bot leaves the room and joins again every LIVEKIT_REJOIN (5 s) (KF-10).

- The list of the rooms holds each room with a connection or a login in the last ROOM_KEEP (60 s).
- The room link does not use the reconnect of the SDK for an outage. The SDK gives up after about 50 s. When the SDK reports a broken connection, livekit_bot leaves the room at once.
- After a restart of the process the list is empty: livekit_bot is in no room until a login. When the process ends cleanly (a restart from the console, SIGTERM), livekit_bot leaves each room first. The app sees that livekit_bot left and logs in again.
- ROOM_KEEP (60 s) can remove a room from the list during the outage. The next login joins it again.
- One join of a room runs at a time: two joins with one identity end each other. A login waits for an open join of its room.
- A login during the outage gives `503` `unavailable` (REQ-187).

**livekit_bot: hostops.** JSON-RPC 2.0 on the Unix socket HOSTOPS_SOCKET (`/run/maya/hostops.sock`), with the client library of maya_hostops.

| Operation | Description |
| --- | --- |
| `containers.control` | Restarts the container LIVEKIT_CONTAINER (`livekit`) (REQ-209). The grants of the deployment must allow it. |

- livekit_bot waits at most LIVEKIT_ADDRESS_WAIT (2 s) for each of the two addresses. After this time the address is not known.
- livekit_bot leaves each room before the restart: the server waits for its participants before it stops.
- During the restart, each login gives `503` `unavailable` with no join of a room.
- The name server can keep the old address of the host name for the lifetime of its record. In this time a login finds no difference.

**voice_client: PostgreSQL.** The PostgreSQL protocol to DATABASE_HOST (`postgres`), port DATABASE_PORT (5432), with the role DATABASE_ROLE (`gustav_voice_code`) and its password (section 8.5). The connection stays in the Docker network `gustav`. The database DATABASE_NAME (`gustav_voice_code`) belongs to the role. The deployment makes both before the first start.

- One connection serves the process. The transactions run one after the other.
- At the start, the voice client tries the database every DATABASE_RETRY_INTERVAL (2 s), with no limit. A try ends after DATABASE_CONNECT_TIMEOUT (5 s).
- While the process runs, a transaction on a broken connection first connects again one time. When the database does not answer, a login and a change of an account or of a user setting are refused. A history entry and a state of a conversation of this time are not stored (REQ-168).
- The voice client keeps the accounts and the user settings in memory: a conversation reads them without the database.

**Console: configuration.** The console changes the local file of each component of section 8.4 (REQ-065, REQ-101 to REQ-105). Each component gives the console its configuration with its check and its keys that apply at once. The console changes a copy and gives it back to the component. The component checks the copy and writes its own local file. The console never writes a file itself.

When a change applies:

- A change by hand applies after a restart of the container.
- A change from the console applies at once, except for the keys in the table below.
- The process keeps the start values of these keys until it restarts. The console shows when each change applies, and which changes wait for a restart.

| Container | Keys that apply only after a restart |
| --- | --- |
| gustav_voice_code | process: all keys, except `logging.levels.*`. voice_client: all keys, except `transcription.agree_below_ms`, `transcription.agree_min_ratio`, `transcription.short_speech_min`, `transcription.repeat_max`, `transcription.repeat_group_max`, `transcription.prompt_echo_terms`, `transcription.context_terms_max`, `transcription.context_score_min`, `feedback.narration_first_s`, `feedback.narration_interval_s`, `feedback.status_cooldown_s`, `speech.filters`, `outputs.*`, `debug.recording.*`, `history.retention_days`, `agents.chat_list_max`, `accounts.*`. discord_bot: all keys, except `discord.text_channel_id`, `discord.command_channel_id`, `discord.allowed_user_ids`, `discord.typed_mode`, `discord.guard_enabled`, `discord.watchdog.*`, `discord.outputs.*`. web, livekit_bot, admin_console: all keys |

- A component refuses a value that stops its next start, e.g. a model name that is not in `models` or `host_models`, a name in `speech.filters` that is no speech filter, or a front end that is on with a missing value of the host.

**gustav_voice_code: command line.**

| Operation | Description |
| --- | --- |
| `run.sh qas` | Host: the tests on the target machine in a container of the image of the deploy folder (QAS-001, QAS-002, QAS-014). The report goes to the state folder. Then the tests of voice_client and of discord_bot with the mark `voice`, each in a container of the image. |
| `run.sh download` | Host: only the model download (REQ-077), in a container of the image of the deploy folder. |
| `run.sh test` of a component | Installs the test dependencies in a venv, runs the tests of the component and measures their line coverage. The coverage report goes to `.local_assets/coverage/` of the component. CI uses it. |
| `run.sh test` of the project | Runs `run.sh test` of each component. It writes one coverage report with the union of all runs into `.local_assets/coverage/` of the project. |

**gustav_voice_code: release and deploy.** A tag `gustav_voice_code-vX.Y.Z` builds the image and the deploy bundle (section 9.4). `deploy.sh` of the folder of gustav_voice_code in the deployment project deploys a release.

- Only `deploy.sh` changes the code of the container. A restart of the container does not update the code.
- `deploy.sh` does these steps in this order (REQ-074, REQ-152):
  1. `deploy-release.sh` downloads the deploy bundle of IMAGE_VERSION and checks it with `SHA256SUMS`.
  2. `prepare.sh` of the bundle makes the host folders, the deploy folder, `.env` and the grants files.
  3. `sync-config.sh` copies the configuration files of the host.
  4. `docker compose up -d` starts the container.
- `docker compose up -d` pulls the image of the release from the registry.
- The Compose file defines the container gustav_voice_code (section 9.4). Each other project has its own Compose file.

#### Known limits

- web, login limit, limit of the memory: a flood of random usernames that fills LOGIN_TRACKED_MAX (100000) in one LOGIN_BLOCK (30 min) ends the limit of an unknown username early, but not the limit of a known one. The answers then show that a username exists. A flood from as many addresses ends the block of an address early; the limit of each username of an account still holds.
- web, login limit, limit of failed logins: the limit counts the failed logins by address and by username. It does not stop each guess of a password, and it can refuse a user. REQ-170 lists the remaining risk.
- LiveKit server, media: the app has a media path only on a network that passes UDP to the media port (DC-03, section 9.5). The design has no TCP path and no TURN path for the media.

### 6.2 Component interfaces

#### 6.2.1 API of voice_client

The API of voice_client is the only entry of a front end. It has no dependency on a front end. It has a shared part and a conversation part. No function exists for one front end only: a need of one front end is an option of a conversation. The implementation selects the names of the operations.

Shared part, one for the process:

| Function | Description |
| --- | --- |
| Start and stop | Loads the models one time. Waits for the database and reads the accounts. Opens the broker link and the broker stream. Starts the cleanup of the recordings and of the history. Stops them and each conversation. |
| Login | Logs in a user at a front end and gives the user session with its session ID (REQ-203). A login without a password works only for the front end ID `discord` and an account with the Discord flag. The console asks for an administrator. Gives a wrong password, another refusal, or a service that is not available. A login with a password comes through the login path of web, which applies the limit of the failed logins. |
| User sessions | Gives the user session of a session ID at its front end. Ends a user session, now or after a time. Tells the front end when a user session ends. |
| Own password | Changes the password of the user of a user session with the current password (REQ-201). A wrong current password counts in the limit of the failed logins of web. |
| Accounts | Lists, adds and deletes the accounts. Sets the account type, the password and the Discord flag. Ends the user sessions of a user. Only admin_console uses it. |
| User settings | Lists the user settings of a user and changes one (REQ-202). |
| Agents | Lists, starts, stops and restarts the agents. Reads and sets their configuration. Lists and drops the open deletions. Only admin_console uses it. |
| Open a conversation | Takes a valid session ID, the front end ID, the `FrontEnd` of the conversation, the history option and the option of the command Settings. Gives the conversation of the key `<front end ID>/<user ID>`: the open one, or a new one. A session ID that is not valid gives an error and no conversation. An open conversation keeps its `FrontEnd` and takes the user session. |
| Log lines of the agents | Gives each `log` event of the broker stream to the listeners, one time for the process. discord_bot listens for its log channel. |
| Conversations | Gives the open conversations and their state, e.g. for the health line. |
| Configuration | The configuration of voice_client: its keys and the values with which it runs (section 8.4). |
| Status | The status lines of the process. |
| Sounds | The PCM of sounds 1 and 2. |

Conversation part, one for each conversation:

| Function | Description |
| --- | --- |
| Segmenter | Makes a segmenter for a speaker of the conversation (section 5.1). The front end gives it 16 kHz mono PCM. |
| Utterance | Takes a finished utterance of a speaker as 16 kHz mono PCM. The conversation is in Transcribing while an utterance waits or is transcribed, and it records the speech after it. It takes a new utterance in Listening and in Transcribing. A dropped utterance (REQ-161) gives Listening again when no transcription is open, with no sound 1 and with the speech that was recorded after it. Then the conversation runs the owner check and the guard. An input that the guard drops, or with no command, is the same as a dropped utterance (REQ-021, REQ-025). An accepted utterance plays sound 2, sets Working and discards the speech and the utterances after it (REQ-014, REQ-030). The command does not wait for the end of sound 2. An utterance whose conversation is no longer in Listening or Transcribing, e.g. it speaks, or has no voice connection when its turn comes, or before it is accepted, is discarded with no sound (REQ-014). A failed transcription also sets Working and discards the speech after the utterance (REQ-020). Then the conversation sends the command with the mode `voice` (section 7.1). |
| Speech while working | Takes the audio of a speaker while the agent works. Speech gives the latest status at once (REQ-037). |
| Typed command | Takes a text and its mode. Sends it as a command (KF-02). Gives the delivery events of the command: waiting, accepted, failed with its reason. Gives an output `input` with the mode `text`. |
| Connection | Starts and ends a voice connection of the conversation. The start starts a recording (REQ-155). The end discards the utterances that wait. Without a connection, the channel `voice` delivers nothing. The front end calls it when it joins and leaves, e.g. the voice channel or the room. |
| Hold | Starts or ends a hold of the speech of the connection (REQ-190). Each front end can use it; livekit_bot uses it for the app (REQ-191), discord_bot does not use it. During a hold, the channel `voice` plays nothing and makes no speech: it drops each output. The start cancels the playback call of the output that plays, and drops the outputs that wait. The end speaks none of them. The other channels get each output at once. The sender of an output does not wait for the hold. The state is Listening or Working, never Speaking. The end of the connection ends the hold. A hold that starts in the state Speaking gives the next state at once: no sound 1 comes before it. The value that the hold has changes nothing. Without a connection, the call changes nothing. |
| Guard | Sets the guard on or off for the connection (REQ-195, REQ-208). A connection starts with the guard off. The value applies from the next utterance. The end of the connection turns the guard off. livekit_bot uses it for the app; discord_bot uses it with DISCORD_GUARD_ENABLED (false). The conversation reads no configuration for it. The guard phrase is the user setting (REQ-202). |
| Replay | Starts or stops the replay of a history entry, by its ID (REQ-192). Each front end with a history store can use it; discord_bot has no history store. The start reads the entry of this conversation from the history store, makes the spoken text of its text with the speech filters of now (REQ-197), and gives it as a `reply` to the channel `voice` only. The words of each sentence go to the front end with the ID of the entry (REQ-198); the history entry does not change. It is refused for an unknown ID, during a hold and without a connection. One replay exists at a time. The stop, a hold and the end of the connection cancel it, also while it waits for the history store or for its turn. Gives the ID of the entry that plays or waits. |
| Commands | Gives the list of the commands of the conversation (REQ-178, UI-02). Runs a command with a choice and a value. Gives the output: lines and the choices of the next step; the choice 0 is Back; no choices means that the command ended. A choice must be a choice of the last output of the same command. A check tells before the run if a run is refused: an unknown command, an unknown choice, or a user session that ended. discord_bot adds the line that tells what to send. |
| Agent and agent chat | Gives the current agent, its state and the current agent chat of the conversation. |
| History | Gives the last HISTORY_LOAD (50) entries of the history of the conversation, the oldest first (REQ-184). Empty without a history store. |
| Start | Reads the stored entry of the conversation, takes the agent session of the current agent and starts the pipeline. The front end calls it one time after the open. After an error, a second call starts again: livekit_bot starts the conversation again at the next Hello or typed command. A command that comes before the first start waits for it. When the start fails, each waiting command and each new one fails with the reason `unreachable`, until the next start. |
| Output callbacks | The `FrontEnd` of the conversation gets: the speech and the sounds to play, as one stream of mono PCM parts for each output; the times of the spoken words of each sentence of a reply, a notice or a replay, with the ID of its history entry, when the sentence is made and before it plays (REQ-198); each change of the state; each change of the agent, of its state, of the agent chat, of the latest status, of the hold or of the replay. A cancel of the playback call is the start of a hold or the stop of a replay: the front end stops the playback at once. The state is Speaking while the channel `voice` has a text that plays or waits: a reply, a notice, a message, a status cue or a replay. A sound is no speech. |
| Output channels | The front end gives its own output channels, e.g. the text channel. The voice client adds the channel `voice`, the channel `recording`, and the channel `history` when the history store is on (section 5.1). |

- The front end plays the audio of the output callbacks. It converts the audio to its own format.
- The API gives one output at a time, as a stream of parts. The front end plays the parts without pauses. When the next part is not there yet, it plays silence until the part comes. It reports the end of the playback when the stream ends and its last part was played.
- The conversation reads the account type of its user when an ERROR log line of its current agent comes (REQ-167). No front end gives it.

**Output channels.** An output is one item for the user. Its kind is `reply`, `notice`, `message` (a message of the voice client, section 8.3), `cue` (a status cue), `sound`, `input` (a command of the user as text) or `kit_reply` (the reply of the agent to the kit command, REQ-194). An `input` has the mode `voice` (spoken) or `text` (typed). A `reply` and a `notice` have the text of the agent and the spoken text of the speech filters (REQ-197). An output channel has an ID, a default gap, and the kinds that it accepts. The voice client gives each output of a conversation to each channel of that conversation that accepts it.

- Each channel delivers one output at a time, in the order of the outputs. An output takes its turn in each channel when it is sent, before the channel does its work for it, e.g. the speech. Thus an output whose speech is ready first does not go first. The channel makes the speech of the next output while the earlier one plays. The turn of an output ends also when the output fails, is dropped or is cancelled.
- The sender of an output can drop it while it waits: `send` takes a function `wanted`. Each channel asks it after the wait for its turn and after the gap. An output that is not wanted any more is not delivered and starts no gap. A delivery that started ends normally.
- `feedback` drops the status cues in this way (`drop_cues`) when the conversation gets a reply, or a notice that ends the work (`command_failed`, `command_dropped`, `lifecycle`). The cue can wait for its speech, for its channel or for the gap. `feedback` also forgets the latest status: no cue of the ended work follows. A cue that plays ends first (REQ-033).
- The channel `recording` has no gap: it can hold the line of a cue that the channel `voice` dropped.
- A channel starts an output no earlier than its gap after the end of its last output. The gap is the key `outputs.<ID>.gap_s` of voice_client (section 8.4), or the gap that the channel gives. The text channel of discord_bot gives OUTPUT_GAP (text) (0 s) of the configuration of discord_bot.
- The channel `voice` accepts each kind but `input` and `kit_reply`. It plays the speech and the sounds. It speaks the spoken text of a `reply` and of a `notice`, and the text of each other kind. Without a connection it makes no speech and delivers nothing. During a hold it delivers nothing (function "Hold"). A dropped output is a delivered output for the gap of the channel.
- The text channel of discord_bot (ID `text`) accepts only `reply`, `notice`, `kit_reply` and an `input` with the mode `voice`; it writes an `input` as a quote block.
- The content channel of livekit_bot (ID `content`) accepts `reply`, `notice` and `input`. It sends each one as a content item `entry` (REQ-176), with the spoken text of a `reply` and of a `notice`. It sends nothing without a connection. livekit_bot sends the words of each sentence that the output callbacks give as a content item `speech_timing`, in the order of the sentences (REQ-198).
- The channel `recording` accepts each kind with a text but `input`: the pipeline records each input itself, with its audio. It writes the spoken text of a `reply` and of a `notice` with the line of the output.
- The channel `history` accepts `reply`, `notice` and `input`. It writes each one as an entry of the history store (section 8.7), with the spoken text of a `reply` and of a `notice`. It gives the ID of the entry to the output. The content channel sends the ID with the entry.
- When a channel fails, the other channels continue.

#### 6.2.2 Internal interfaces

| Component | Interface | Used by |
| --- | --- | --- |
| `settings` | Load the configuration of voice_client; keys that apply at restart; check of the models; resolve a path | process `settings` |
| `config` | Configuration file: get, set, items, save; validators. The configuration of a component: its values, its check, a copy for a change and the take of a changed copy | the `settings` of each component, admin_console `values` |
| `credentials` | The secret references of voice_client; the one credential store of the process with its preload | process `start` |
| `logs` | Logger of a component; set and read levels; setup; handlers; the last lines that go out | all |
| `gitinfo` | Uptime, git commit, version, free memory | shared API |
| `segmenter` | Feed audio, check time; returns an utterance | front end, through the conversation API |
| `transcriber` | Utterance and prompt in; text and the detected language out; on request, the speaker identity | pipeline |
| owner check | Accept or reject a transcription result | pipeline |
| `engines` | Voices and voice activity detection; speech of a sentence with parts in other languages | `feedback`, `segmenter` |
| `multilingual` | Sentence and its language in; parts with their languages out | pipeline, `feedback` |
| `guard` | Apply the guard phrase to a text | pipeline |
| `feedback` | Say a text as a stream of parts or as a message key; a sound; status cues; the words of each sentence and of the whole speech | pipeline |
| speech filters | The spoken text of a text in a language, with the filters of a list of names; the check of the names | pipeline, `settings` |
| `timing` | Words of a text with their times; estimate; JSON form | `speech`, `engines`, `feedback`, `history`, `recording`, livekit_bot `messages` |
| `sounds` | PCM of sounds 1 and 2 | shared API, `feedback` |
| `resample` | Convert the parts of one output to one sample rate | `audio` of discord_bot, `livekit_sdk` |
| `recording` | Start and end a recording; record an input or an output; delete old recordings | pipeline, conversation API, shared API |
| `speech` | Interfaces of the voices and of the voice activity detection; parts of a sentence | shared API, `engines`, `segmenter` |
| `history` | Add an entry; set the spoken words of an entry; read the last entries of a conversation; delete old entries | channel `history`, pipeline, conversation API, shared API |
| `state` | Read and write the entry of one conversation | agent selection |
| `database` | Wait for the database; run a transaction; tell that the database does not answer | `users`, `state`, `history`, shared API |
| `users` | Login; user sessions; accounts and their changes; own password; values of the user settings | shared API, `user_settings`, front ends, admin_console, web `logins` |
| `user_settings` | List and change the user settings; the value that applies | pipeline, agent selection, `commands`, livekit_bot `connection` |
| web server (web `server`) | Take routes; read a request body; the address of a client; start and stop | livekit_bot `login`, admin_console `console`, process `start` |
| login path (web `logins`) | Log in a user with a password from the client of a request; count a wrong current password | livekit_bot `login`, admin_console `sessions`, `users` |
| `settings` of web | The configuration of web; make the web server and the login path | process |
| `plan` | Model names and files of each language | shared API, `downloader` |
| broker link | List the agents; control an agent; configuration of an agent; models of an agent; agent chats and workspaces of a user; delete an agent chat or a user; open deletions; create, open and delete an agent session; broker stream callback | agent selection, `user_settings`, shared API, admin_console |
| agent selection | Current agent and its change; agent session and current agent chat; new or selected agent chat; send a command; wait for a state; event callback | pipeline, `commands` |
| `commands` | The command list of a conversation; run a command | conversation API |
| `downloader` | Fetch the model files | process `start` |
| `capture` | Audio sink and audio source for Pycord | `bot` |
| `audio` | Downmix, resample, conversion for Discord | `capture`, `bot` |
| `menus` | Handle a text of the command channel | `bot` |
| `logchannel` | Log handler that sends batches to a channel | `bot` |
| `bot` | Run the bot | discord_bot `frontend` |
| front end start (each front end) | Configuration, secret references, checks, start and stop with the shared API | process `start` |
| `frontends` of process | The protocols of a front end start and of a running front end | process `start`, each front end |
| `login` | Handle `POST /v1/login` | web server |
| `tokens` | Make a token for a room, an identity and grants | `login`, `rooms` |
| `rooms` | Join and leave the room of a user; reconnect loop; the addresses that the server announces | `login`, `connection`, `server_restart`, livekit_bot `frontend` |
| `server_restart` | Check the public address of the LiveKit server for a login; restart the server | livekit_bot `frontend` |
| room server (`sdk`) | Join a room; the events of a room; send a text; play audio; leave | `rooms`, `connection` |
| `connection` | Start and end a connection of a user; replace an earlier connection; room events | `rooms`, room server |
| audio in | Attach to the audio track of the app; give frames to the segmenter | `connection` |
| audio out | Publish the track `speech`; play a stream of parts | `connection`, through the `FrontEnd` |
| content sender | Send a content item to the app | `connection`, channel `content` |
| history reader | Send the last entries at a connect | `connection` |
| requests | Handle the RPC methods of section 6.1 | room server |
| `install_pycord` | Install the pinned Pycord archive | image build |
| `console` of admin_console | Handle the paths under `/admin`; ask for a restart | web server, process `start` |
| `sessions` of admin_console | Log in and log out; find the user session of a request | `console` |
| `values` of admin_console | List and change the settings of each component through its configuration; set the log levels | `console` |

## 7. Key flows

### KF-01 — Spoken command

- **Story, requirements or operations:** S-01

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
    DB->>VC: utterance (16 kHz mono PCM)
    VC->>AS: POST /v1/audio/transcriptions (WAV, TRANSCRIPTION_MODEL, priority, audio_preprocessing, prompt)
    AS-->>VC: result (text, language, and speakers if the owner check is on)
    VC->>VC: filters of made-up texts (a dropped utterance ends here)
    VC->>VC: owner check and guard (a dropped input ends here)
    VC->>DB: sound 2
    DB->>D: sound 2
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode voice)
    AB-->>VC: 202 accepted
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

### KF-02 — Typed command

- **Story, requirements or operations:** REQ-045, REQ-027

```mermaid
sequenceDiagram
    actor U as Owner
    participant D as Discord
    participant DB as discord_bot
    participant VC as voice_client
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

### KF-05 — Configuration change of an agent

- **Story, requirements or operations:** S-04, REQ-066

```mermaid
sequenceDiagram
    actor U as Administrator
    participant AC as admin_console
    participant VC as voice_client
    participant AB as Agent Broker
    U->>AC: GET /admin/config
    AC-->>U: page with the settings of the service
    U->>AC: GET /admin/config/agents (part of the page)
    AC->>VC: configuration of each agent
    VC->>AB: GET /agents/{agent}/config
    AB-->>VC: ConfigValues
    VC-->>AC: values
    AC-->>U: part with the settings of the agents
    U->>AC: POST /admin/config/agent (agent, key, value, token of the form)
    AC->>AC: check the user session, the account type and the token
    AC->>VC: set the value
    VC->>AB: PUT /agents/{agent}/config/{key}
    AB-->>VC: ConfigSetResult
    VC-->>AC: result
    AC->>AC: log line with the administrator, the key and the agent
    AC-->>U: back to the page, which shows the result
```

### KF-06 — Change of agent

- **Story, requirements or operations:** REQ-141, REQ-142

```mermaid
sequenceDiagram
    participant FE as Front end
    participant VC as voice_client
    participant AB as Agent Broker
    Note over FE: the user sends: command 2 (Agent)
    FE->>VC: run the command Agent
    VC->>AB: GET /agents
    AB-->>VC: AgentList
    VC-->>FE: numbered agents
    Note over FE: the user sends: number and name of an agent
    FE->>VC: run the command Agent with the choice
    VC->>VC: make the new agent the current agent of the conversation, store it in the database
    VC->>VC: take the stored agent session ID of the conversation for the new agent
    opt a stored agent session ID
        VC->>AB: PUT /agents/{agent}/sessions/{id}/settings (instructions)
        AB-->>VC: Session with its user and its current chat
        opt the user of the agent session is not the user of the conversation
            VC->>AB: DELETE /agents/{agent}/sessions/{id}
            VC->>VC: the agent session is gone
        end
    end
    opt no stored agent session ID, or the agent session is gone
        VC->>AB: GET /agents/{agent}/models
        AB-->>VC: ModelList with DEFAULT_MODEL
        VC->>AB: GET /agents/{agent}/chats?user={user ID}
        AB-->>VC: ChatList, for the workspace that the user used last
        VC->>AB: POST /agents/{agent}/sessions (client CLIENT_ID, user of the conversation, new chat with the workspace and the model, force)
        AB-->>VC: 201 Session with its current chat
        VC->>VC: store the new agent session ID for the conversation and the agent
    end
    VC->>AB: new session client: GET /agents/{agent}/sessions/{id}/events
    AB-->>VC: state
    VC->>VC: the old session client stays until it expects no more events, then closes
```

### KF-07 — Connect of the app and first load

- **Story, requirements or operations:** S-03

Login and join:

```mermaid
sequenceDiagram
    actor U as App user
    participant APP as Android app
    participant CA as Reverse proxy
    participant LB as livekit_bot
    participant LK as LiveKit server
    participant VC as voice_client
    U->>APP: Connect
    APP->>CA: POST /v1/login (LoginRequest), HTTPS
    CA->>LB: POST /v1/login, HTTP
    LB->>VC: login with the username, the password and the address
    VC->>VC: check the block, the username and the password
    VC-->>LB: user session with its session ID
    opt livekit_bot is not in the room of the user
        LB->>LK: join the room of the user ID as LIVEKIT_IDENTITY
        LK-->>LB: joined
    end
    LB-->>CA: 200 LoginResult (public URL, room, identity, token, session ID)
    CA-->>APP: 200 LoginResult
    APP->>CA: join the room with the token, WSS
    CA->>LK: signalling, WebSocket
    APP->>LK: publish the track microphone, UDP
    LK-->>LB: join event of the app, track subscribed
```

First load:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
    APP->>LK: RPC voice_code.hello (protocol, session ID)
    LK->>LB: RPC voice_code.hello
    LB->>VC: open the conversation with the session ID (history store on), start it and its connection
    LB-->>LK: Welcome (load, conversation, username)
    LK-->>APP: Welcome
    opt the join event of the app did not come yet
        LB->>LB: wait at most JOIN_EVENT_WAIT, or PRESENCE_GRACE with an older participant
        LK-->>LB: join event of the app
    end
    LB->>LK: text streams with this load: catalog, then state
    LB->>VC: last HISTORY_LOAD entries
    VC-->>LB: entries, oldest first
    LB->>LK: one entry item for each entry, then history_end
    LB->>LK: publish the track speech
    LB->>LB: wait at most SUBSCRIBE_WAIT until the app has the track
    VC->>LB: sound 1, state Listening
    LB->>LK: sound 1 on the track speech, state
    LK->>APP: each text stream and the track speech, in their order
```

### KF-08 — Spoken command through the room

- **Story, requirements or operations:** REQ-173, REQ-174, REQ-176

From the utterance to the command:

```mermaid
sequenceDiagram
    actor U as App user
    participant APP as Android app
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
    participant AS as Audio service
    participant AB as Agent Broker
    U->>APP: speaks
    APP->>LK: audio of the track microphone, Opus over UDP
    LK->>LB: audio of the track microphone
    LB->>LB: AudioStream 16 kHz mono, segmenter of the user, end of the utterance
    LB->>VC: the utterance
    VC->>LB: state Transcribing
    LB->>LK: content item state
    LK->>APP: content item state
    VC->>AS: POST /v1/audio/transcriptions
    AS-->>VC: result
    VC->>VC: filters of made-up texts (a dropped utterance ends here: state Listening)
    VC->>VC: owner check and guard (a dropped input ends here: state Listening)
    VC->>LB: sound 2, state Working
    LB->>LK: sound 2 on the track speech, content item state
    LK->>APP: sound 2, content item state
    VC->>LB: output input (mode voice)
    LB->>LK: content item entry (spoken)
    LK->>APP: content item entry (spoken)
    VC->>AB: POST /agents/{agent}/sessions/{id}/commands (mode voice)
    AB-->>VC: 202 accepted
```

From the reply to the speech:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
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

### KF-09 — Connection replaced by a second device

- **Story, requirements or operations:** REQ-172

```mermaid
sequenceDiagram
    participant A1 as Android app
    participant A2 as Android app
    participant CA as Reverse proxy
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
    Note over A1: device 1
    Note over A2: device 2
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
    LB-->>LK: Welcome, then the start items of KF-07
    LK-->>A2: Welcome and the start items
    Note over VC,A2: the running command continues, its reply goes to device 2
```

### KF-10 — Reconnect of livekit_bot after a restart of the LiveKit server

- **Story, requirements or operations:** REQ-187

```mermaid
sequenceDiagram
    participant APP as Android app
    participant CA as Reverse proxy
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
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

### KF-11 — Switch of the agent chat

- **Story, requirements or operations:** REQ-189

```mermaid
sequenceDiagram
    participant FE as Front end
    participant VC as voice_client
    participant AB as Agent Broker
    Note over FE: the user sends: command 5 (Chats)
    FE->>VC: run the command Chats
    VC->>AB: GET /agents/{agent}/chats?user={user of the conversation}
    AB-->>VC: ChatList
    VC-->>FE: numbered agent chats, the last changed first, the current one marked
    Note over FE: the user sends: number of an agent chat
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

### KF-12 — Failed login and block

- **Story, requirements or operations:** REQ-170

The login of the console goes the same way, with admin_console in place of the login endpoint.

The block of an address:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant CA as Reverse proxy
    participant LB as login endpoint
    participant WB as web
    participant VC as voice_client
    APP->>CA: POST /v1/login (user, wrong password)
    CA->>LB: POST /v1/login, X-Forwarded-For with the address of the app
    LB->>WB: login (request, username, password)
    WB->>WB: the reverse proxy is a trusted proxy: the address is the last untrusted one of the header
    WB->>WB: the address is not blocked, the username is not limited
    WB->>VC: check the account and the password
    VC-->>WB: wrong password
    WB->>WB: count a failed login of the address and of the username
    WB-->>LB: refused
    LB-->>CA: 401 invalid_login
    CA-->>APP: 401 invalid_login
    Note over APP,WB: the failed login number LOGIN_ATTEMPTS_MAX of the address in LOGIN_WINDOW
    WB->>WB: block the address for LOGIN_BLOCK, WARNING in the log
    LB-->>CA: 401 invalid_login
    CA-->>APP: 401 invalid_login
    APP->>CA: POST /v1/login (each user, also the right password)
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB->>WB: login
    WB-->>LB: blocked
    LB-->>CA: 429 blocked, Retry-After
    CA-->>APP: 429 blocked, Retry-After
    Note over APP,WB: after LOGIN_BLOCK
    APP->>CA: POST /v1/login (user, right password)
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB->>WB: login
    WB->>VC: check the account and the password
    VC-->>WB: user session
    WB-->>LB: user session
    LB-->>CA: 200 LoginResult
    CA-->>APP: 200 LoginResult
```

The limit of a username, with failed logins from many addresses:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant CA as Reverse proxy
    participant LB as login endpoint
    participant WB as web
    participant VC as voice_client
    Note over APP,WB: the failed login number LOGIN_USER_ATTEMPTS_MAX of the username in LOGIN_WINDOW
    WB->>WB: limit the username for LOGIN_BLOCK, WARNING in the log
    APP->>CA: POST /v1/login (user, each password), from an address that is not known
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB->>WB: login
    WB-->>LB: blocked
    LB-->>CA: 429 blocked, Retry-After
    CA-->>APP: 429 blocked, Retry-After
    APP->>CA: POST /v1/login (user, right password), from a known address of the username
    CA->>LB: POST /v1/login, X-Forwarded-For
    LB->>WB: login
    WB->>VC: check the account and the password
    VC-->>WB: user session
    WB-->>LB: user session
    LB-->>CA: 200 LoginResult
    CA-->>APP: 200 LoginResult
```

### KF-13 — Hold of the speech during a phone call

- **Story, requirements or operations:** REQ-190, REQ-191

The start of the hold and an output during it:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
    participant AB as Agent Broker
    Note over APP,VC: a reply plays, the state is Speaking
    APP->>LK: participant attribute voice_code.hold true
    LK->>LB: attributes changed
    LB->>VC: hold of the conversation starts
    VC->>LB: cancel of the playback of the reply
    LB->>LK: clear the audio of the track speech
    VC->>VC: drop the reply, state Listening, no sound 1
    VC->>LB: state Listening, hold true
    LB->>LK: content item state
    LK->>APP: content item state
    AB-->>VC: SSE notice (background result)
    VC->>LB: output notice
    LB->>LK: content item entry (notice)
    LK->>APP: content item entry (notice)
    VC->>VC: drop the speech of the notice, no speech is made
```

The end of the hold:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
    APP->>LK: participant attribute voice_code.hold false
    LK->>LB: attributes changed
    LB->>VC: hold of the conversation ends
    VC->>LB: state Listening, hold false
    LB->>LK: content item state
    LK->>APP: content item state
```

### KF-14 — Replay of an entry

- **Story, requirements or operations:** REQ-192, REQ-193

While no other output plays:

```mermaid
sequenceDiagram
    participant APP as Android app
    participant LK as LiveKit server
    participant LB as livekit_bot
    participant VC as voice_client
    participant HS as history store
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

### KF-15 — Start of the process

- **Story, requirements or operations:** REQ-166, REQ-069, REQ-152, REQ-077, REQ-104

```mermaid
sequenceDiagram
    participant DK as Docker engine
    participant P as process
    participant VC as voice_client
    participant K as Credential daemon
    participant H as Hugging Face
    participant PG as PostgreSQL
    participant WB as web
    participant AC as admin_console
    participant DB as discord_bot
    participant LB as livekit_bot
    DK->>P: start the container: at boot, after a deploy, after an end of the process
    P->>P: load the configuration of each component, check it, set up the log file with the log levels
    P->>K: open the credential store, preload each secret of voice_client and of each front end that is on, Unix socket
    K-->>P: secrets
    P->>VC: fetch the models
    VC->>H: download each missing model file, HTTPS
    P->>VC: make the shared part
    P->>WB: make the web server and the login path
    P->>DB: make the front end, if discord_bot is on
    P->>LB: make the front end, if livekit_bot is on
    P->>VC: load the models one time, start
    loop until the database answers
        VC->>PG: connect
    end
    VC->>PG: apply the missing schema updates
    VC->>PG: read the accounts and the user settings
    opt no account admin, or the deployment gives another password
        VC->>PG: make the account admin, or store the hash of its new password
    end
    P->>AC: make the console
    P->>WB: start the web server
    P->>DB: run, if discord_bot is on
    P->>LB: run, if livekit_bot is on
    Note over P,LB: the front ends run until one of them ends, or until SIGTERM
    P->>DB: stop, if it still runs
    P->>LB: stop, if it still runs
    P->>WB: stop the web server
    P->>VC: close
    P-->>DK: exit code: 0 after SIGTERM, 3 after a restart from the console, 1 after an error
    DK->>P: start the container again, unless the owner stopped it
```

### KF-16 — Deletion of a user

- **Story, requirements or operations:** S-04, REQ-204

```mermaid
sequenceDiagram
    actor U as Administrator
    participant AC as admin_console
    participant VC as voice_client
    participant PG as PostgreSQL
    participant AB as Agent Broker
    U->>AC: POST /admin/users/delete (user, typed username)
    AC->>VC: delete the user
    VC->>PG: lock the account, delete the user settings, the history and the state of the conversations
    VC->>VC: end each user session of the user
    VC-->>AC: locked
    AC-->>U: back to the page, which shows the locked account
    loop at once, then every USER_DELETION_RETRY, also after a restart
        VC->>VC: close the conversations, delete the recordings of the user
        VC->>AB: DELETE /agents/{agent}/users/{user_id}, for each agent
        alt each agent accepted: 204 or 202
            AB-->>VC: accepted
            VC->>PG: delete the account
        else the Agent Broker is not reachable, or refuses
            AB--xVC: no answer, or an error
            VC->>VC: the account stays locked
        end
    end
```

### KF-17 — Restart of the LiveKit server after a change of its public address

- **Story, requirements or operations:** S-03, REQ-209

```mermaid
sequenceDiagram
    participant APP as Android app
    participant LB as livekit_bot
    participant LK as LiveKit server
    participant NS as Name server
    participant HO as hostops
    APP->>LB: POST /v1/login
    LB->>LK: join the room of the user
    LK-->>LB: joined, with the addresses that the server announces
    LB->>NS: address of the host name of LIVEKIT_PUBLIC_URL
    NS-->>LB: address
    alt the addresses differ, no other app is connected, LIVEKIT_RESTART_INTERVAL is over
        LB-->>APP: 503 unavailable
        LB->>LK: leave each room
        LB->>HO: containers.control (restart, LIVEKIT_CONTAINER)
        HO->>LK: restart the container
        LK->>LK: find the public address with STUN
        HO-->>LB: done
        APP->>LB: POST /v1/login, the next try of the app
        LB-->>APP: 200 LoginResult
    else no restart
        LB-->>APP: 200 LoginResult
    end
```

## 8. Data model

### 8.1 State of the voice client

Shared state of the process:

| Item | Where | Content |
| --- | --- | --- |
| Loaded models | memory | The Piper voices of VOICE_PAIRS, the word frequencies of each language, the Silero model |
| Log buffer | memory | Up to LOG_BUFFER_LINES (500) lines that wait for the log channel, and the counts of the dropped lines |
| Open conversations | memory | The conversation of each key |
| Accounts and user settings | database, copy in memory | Section 8.7 |
| User sessions | memory | The session ID, the user, the front end and the end time of each login (section 8.8) |
| Login counts, blocks and limits | memory | The times of the failed logins of each address and of each username in LOGIN_WINDOW (30 min), the end of each block and of each limit, for at most LOGIN_TRACKED_MAX (100000) addresses and as many usernames. The last LOGIN_KNOWN_ADDRESSES_MAX (20) known addresses of each username. A restart of the process clears them |
| Rooms | memory, livekit_bot | The rooms that livekit_bot must be in, with the time of the last connection |

State of each conversation:

| Item | Where | Content |
| --- | --- | --- |
| Key and user | memory | `<front end ID>/<user ID>` and the user ID |
| Options | memory | The history store on or off; the command Settings in the list or not |
| User session | memory | The user session of the last open |
| Hold | memory | The hold of the speech of the connection, on or off |
| Guard | memory | The value of the connection: on or off; off at the start of a connection |
| Replay | memory | The ID of the history entry that is replayed or waits for it, or none |
| Connection | memory | No connection, or a voice connection |
| Conversation state | memory | Listening, Transcribing, Working or Speaking |
| Current language | memory | The language of the last reply, at start the start language of the user |
| Latest status | memory | The last `status` event of the agent session |
| Current agent | database | The name of the current agent of the conversation |
| Agent session IDs | database | One agent session ID for each agent that the conversation used |
| Current agent chat | memory | The current agent chat of the agent session of the current agent: its ID, title, workspace and model |
| Session clients | memory | The session client of the current agent; for a short time after a change of agent, also the old one |
| Current recording | memory | The folder of the recording of the voice connection, or none |

The conversation works with the values in memory. A write to the database that fails gives a WARNING; the next write stores all values.

### 8.2 Message schemas

The Agent Broker owns the message schema: `messages.schema.json` (the message schemas of gustav_agent_broker). Voice Code keeps no copy. The client library of the Agent Broker reads the file from its installed package. A message that does not agree with its schema is an error.

Notice kinds of the session stream that the voice client handles:

| Kind | Meaning |
| --- | --- |
| `lifecycle` | The session started, was resumed, is new, stopped, crashed, or was interrupted. |
| `command_failed` | A command ended with an error result. `text` holds the error text of the agent. |
| `command_dropped` | The agent dropped the open command. |
| `background_result` | The result of a turn that the agent started itself while no command was open, e.g. after a background task. It has no `command_id`. |

Each notice has the `language` that the Agent Broker gives. A notice of the agent session of a conversation goes to each output channel of that conversation that accepts notices. A `lifecycle` notice of the broker stream goes to each conversation with that current agent.

The event `chat` of the session stream gives the new current agent chat of the agent session (section 6.1). It goes to no output channel. livekit_bot sends a new state item (REQ-176).

### 8.3 Language settings and spoken messages

The file `languages.yaml` of voice_client holds each setting that depends on a language (REQ-101, REQ-102): SUPPORTED_LANGUAGES, DEFAULT_LANGUAGE, IDENTIFIER_LANGUAGE, VOICES, VOICE_PAIRS and DEFAULT_VOICE_PAIR, FOREIGN_MARGIN, OWN_COMMON_MIN, VOCABULARY_PROMPT, HALLUCINATION_PHRASES, FILLER_WORDS, NUMBER_WORDS, the phrases of the speech filters and the spoken messages.

- The file is grouped by kind. Each kind has an entry for each language of SUPPORTED_LANGUAGES. The messages and the phrases are grouped by key, with the languages below each key. A new language needs an entry of each kind and its voices in `models` or `host_models` of the configuration (section 8.4).
- An optional file `languages.yaml` in the configuration folder of the host (section 8.6) changes single values. The voice client merges it over the default file: a mapping by key, each other value replaces the default.
- The voice client reads both files only at the start. A change applies after a restart. The console does not change them.
- `voice_pairs` has an entry for each language of the sentence: `default`, the name of DEFAULT_VOICE_PAIR, and `pairs`, the voice pairs by name. A voice pair has a `title` for a person, a `method` (MULTILINGUAL_METHOD) and `voices`: the voice of each language. The file of the host can add a voice pair.
- A user setting stores the name of a voice pair. A name that the file does not have any more gives the default (REQ-202).
- The start fails when a file is not valid YAML, when it has an unknown kind, when a value has a wrong form, when a language is two times in SUPPORTED_LANGUAGES, when a kind has no entry for a language, when a voice pair has no voice for a language or a voice that is not in VOICES, or when DEFAULT_VOICE_PAIR is no voice pair of its language. FOREIGN_MARGIN and OWN_COMMON_MIN are 0 or more.
- A message key that is not a message key, or a phrase key that is not a phrase key, is ignored. The voice client does not speak an empty text.

The voice client speaks a message of the table below in the current language of the conversation.
- A message for a language with no texts, e.g. the language of a reply, uses the current language of the conversation.

The default texts:

| Key | English | Polish |
| --- | --- | --- |
| `unreachable` | Server not reachable. | Serwer jest niedostępny. |
| `stopped` | The agent is stopped. | Agent jest zatrzymany. |
| `busy` | The agent is busy. | Agent jest zajęty. |
| `refused` | The server refused the command. | Serwer odrzucił polecenie. |
| `retrying` | Please wait, retrying. | Proszę czekać, ponawiam. |
| `delivery_failed` | Command delivery failed. | Nie udało się dostarczyć polecenia. |
| `session_gone` | The session was gone. Say the command again. | Sesji już nie było. Powtórz polecenie. |
| `empty_reply` | The agent gave no answer. | Agent nie dał odpowiedzi. |
| `error` | Error. | Błąd. |

The message for a command that the owner check rejects (REQ-143) has no key and no texts (DESIGN-OI-09).

The phrases of the speech filters (REQ-197), in the language of the reply; a language without phrases uses the current language of the conversation:

| Key | English | Polish |
| --- | --- | --- |
| `code_omitted` | code omitted | kod pominięty |

### 8.4 Configuration files

Each component has its own configuration: a committed default file and its own local file (REQ-101). Nothing is shared:

- The default values: `config/config.yaml` of each component, committed, in the image.
- The local values: the local file of the component in the configuration folder `${HOST_CONFIG_HOME}/gustav_voice_code/` of the process user, on the host (section 8.6). It holds only the keys of the component that differ from its defaults. The console changes it only through its component (REQ-103). The owner can edit it by hand.

| Component | Local file |
| --- | --- |
| process | `process.yaml` |
| voice_client | `voice_client.yaml` |
| web | `web.yaml` |
| admin_console | `console.yaml` |
| discord_bot | `discord.yaml` |
| livekit_bot | `livekit.yaml` |

Each component reads and writes only its own files. Its local values replace its defaults of the same keys. A local key that its default file does not have is not used: also a key of another component (REQ-105). After the setup of the logs, the start writes each such key to the log at WARNING, with the local file and the component. Each error about a value names the local file of its component. A relative path starts at the configuration folder. The files hold no secrets. The default files name no vault and no system of the vault. The local file of process names the vault; the local file of each component names the system of each of its secrets. The committed default files `config/config.yaml` of each component are the reference.

The process owns what the components share: the front ends that are on, the log levels and the credential store. A front end keeps in its own file each key that only it reads.

| Section | Component | Content |
| --- | --- | --- |
| `frontends` | process | DISCORD_ENABLED (true), LIVEKIT_ENABLED (false) |
| `logging` | process | The level of each component of the log lines: LOG_LEVEL (INFO). It selects the lines that go to the log channel. |
| `credentials` | process | VAULT (empty), CREDENTIALS_SOCKET (empty). The local file gives them. |
| `discord` | discord_bot | Guild ID; IDs of the voice, text, log and command channels; ALLOWED_USERS (empty), TYPED_MODE (`text`), DISCORD_USER (empty); the system and the environment variable of the Discord bot token; DISCORD_GUARD_ENABLED (false); `discord.watchdog`: HEARTBEAT (60 s), VOICE_REJOIN (10 s); `discord.outputs.text.gap_s`: OUTPUT_GAP (text) (0 s). The local file gives the IDs and DISCORD_USER. With discord_bot on, a missing one stops the start |
| `segmenter` | voice_client | VAD_THRESHOLD (0.3), SILENCE_TIMEOUT (1500 ms), POST_SPEECH_AUDIO (150 ms), MIN_UTTERANCE (250 ms), MAX_UTTERANCE (90000 ms). discord_bot reads SILENCE_TIMEOUT through the API for the end of the Discord frames. |
| `transcription` | voice_client | AUDIO_SERVICE_URL (`http://gustav_audio_service:38445`), TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`), AGREE_BELOW (1300 ms), AGREE_MIN_RATIO (0.5), SHORT_SPEECH_MIN (0.78), REPEAT_MAX (4), REPEAT_GROUP_MAX (4), PROMPT_ECHO_TERMS (3), CONTEXT_TERMS_MAX (10), CONTEXT_SCORE_MIN (1) |
| `vad` | voice_client | The Silero model |
| `feedback` | voice_client | SPEECH_THREADS (4), SPEECH_NOISE_W (0.333), NARRATION_FIRST (3 s), NARRATION_INTERVAL (15 s), STATUS_COOLDOWN (10 s) |
| `speech` | voice_client | SPEECH_FILTERS (`markdown`, `urls`, `paths`, `hashes`, `parentheses`, `symbols`): the speech filters of the spoken text, in order (REQ-197). A name that is no filter stops the start and is refused by the console. |
| `outputs` | voice_client | OUTPUT_GAP of each output channel of voice_client, by channel ID: `voice` (1 s). The channel of a front end has its gap in the file of the front end |
| `debug` | voice_client | Options for debugging: RECORDING_USERS (empty), RECORDING_RETENTION (30 days), RECORDING_STORAGE_MAX (500 MB) |
| `history` | voice_client | HISTORY_RETENTION (30 days) |
| `models` | voice_client | Each model: a Hugging Face repository with a fixed revision and an optional list of its files, or a list of file URLs with SHA-256 |
| `host_models` | voice_client | Empty by default. The models of the host, by name: each a list of files with an absolute `path` and an optional `sha256`, or a model as in `models`. A name of `models` is not permitted. The voice client copies the files into `models/` (section 8.6, REQ-077). The container needs a mount of their folder |
| `credentials` | voice_client | The system, the key and the environment variable of each secret of voice_client. The local file gives the systems. A front end keeps the references of its secrets in its own section. |
| `server` | voice_client | BROKER_URL (`http://gustav_agent_broker:38443`), the reconnect interval, CLIENT_ID (`voice_code`) |
| `agents` | voice_client | AGENT (`claude`), AGENT_MODEL (`default`), and a mapping of agent names to the model of an agent that differs; SYSTEM_PROMPT, AGENT_KITS and KIT_COMMAND; CHAT_LIST_MAX (20) |
| `livekit` | livekit_bot | LIVEKIT_URL (`ws://livekit:7880`), LIVEKIT_PUBLIC_URL (empty), TOKEN_TTL (60 s), ROOM_KEEP (60 s), LIVEKIT_REJOIN (5 s), LIVEKIT_RESTART (true), LIVEKIT_CONTAINER (`livekit`), HOSTOPS_SOCKET (`/run/maya/hostops.sock`), LIVEKIT_RESTART_INTERVAL (300 s); `livekit.history.load`: HISTORY_LOAD (50 entries); `livekit.api_key` and `livekit.api_secret`: the system, the key and the environment variable of the API key and of the API secret of the LiveKit server. With livekit_bot on, an empty LIVEKIT_PUBLIC_URL or one that is not a `wss://` address stops the start. |
| `database` | voice_client | DATABASE_HOST (`postgres`), DATABASE_PORT (5432), DATABASE_NAME (`gustav_voice_code`), DATABASE_ROLE (`gustav_voice_code`) |
| `web` | web | WEB_LISTEN (`0.0.0.0`), a list, WEB_PORT (38447), WEB_TRUSTED_PROXIES (empty), a list of addresses or networks. A value that is no address and no network stops the start |
| `login` | web | LOGIN_ATTEMPTS_MAX (5), LOGIN_USER_ATTEMPTS_MAX (20), LOGIN_BLOCK (30 min) |
| `accounts` | voice_client | The password policy: PASSWORD_MIN (12), PASSWORD_CHARACTER_TYPES (none), PASSWORD_REFUSE_USERNAME (true) |
| `console` | admin_console | CONSOLE_IDLE (30 min), CONSOLE_SESSION_MAX (12 h) |
| The implementation selects it | voice_client | SEGMENTER_PROVIDER (`silero`), OWNER_IDENTITY (empty), OWNER_FILTER_ENABLED (false) |

### 8.5 Secrets

The process gets its secrets from the credential store of maya-creds. Each process has one store and one preload. process owns them and gives the store and VAULT to each component:

- At the start, process makes the store with `CredentialStoreFactory.default` and CREDENTIALS_SOCKET.
- The preload reads each secret of `credentials.secrets` of voice_client one time, by VAULT, the system and the key. Each front end that is on adds its secrets: discord_bot the Discord bot token, livekit_bot the API key and the API secret of the LiveKit server.
- The store asks its sources in this order: the credential daemon at CREDENTIALS_SOCKET, the vault, the environment variable of the secret or the file of `<variable>_FILE`.
- A missing secret stops the start.
- The local file of the component must give the system of each of its secrets, also when the environment variable gives the value. An empty system, the committed default, stops the start.
- Later reads give the preloaded value. Each caller calls `get_secret` of the store with VAULT and the system and the key of a typed secret reference.

| Secret | Vault key | Environment variable | Used by |
| --- | --- | --- | --- |
| Discord bot token | `token` | `GUSTAV_VOICE_CODE_DISCORD_BOT_TOKEN` | discord_bot |
| Login of the Agent Broker | `username`, `password` | `GUSTAV_VOICE_CODE_BROKER_USERNAME`, `GUSTAV_VOICE_CODE_BROKER_PASSWORD` | voice_client |
| Password of DATABASE_ROLE | `password` | `GUSTAV_VOICE_CODE_DATABASE_PASSWORD` | `database` of voice_client |
| Password of the account `admin` | `password` | `GUSTAV_VOICE_CODE_ADMIN_PASSWORD` | `users` of voice_client |
| Hugging Face token | `token` | `GUSTAV_VOICE_CODE_HF_TOKEN` | `downloader` of voice_client |
| API key and API secret of the LiveKit server (`livekit.api_key`, `livekit.api_secret`) | `api_key`, `api_secret` | `GUSTAV_VOICE_CODE_LIVEKIT_API_KEY`, `GUSTAV_VOICE_CODE_LIVEKIT_API_SECRET` | `tokens` of livekit_bot |

- The vault holds only the secrets of gustav_voice_code. It shares no system with another service. The login of the Agent Broker is a copy of the login in the vault of the Agent Broker. The password of DATABASE_ROLE is a copy of the one with which the deployment makes the role. The API key and the API secret are a copy of the keys of the LiveKit server: the owner makes them one time and puts them into both places (section 9.5).
- The passwords of the users are no secret of the vault. The database holds only their hashes (section 8.8). The one exception is the password of `admin`: the vault gives it, and the voice client stores its hash.
- The project names no vault and no system. The local files of the host give them (section 8.4).
- `maya-creds-vaultkeeper-daemon-grants.override.yaml` of the deployment project grants the vault to the container.
- The container has no vault and no vault tool.
- No component writes the value of a secret or a password of a user into a log, a Discord channel, a room message or the repository (REQ-199).

### 8.6 Local files

The process keeps its files in the XDG folders of the process user, below the app folder `gustav_voice_code`. The files stay when the image or the container changes.

| File | Folder on the host | Content |
| --- | --- | --- |
| `process.yaml`, `voice_client.yaml`, `web.yaml`, `console.yaml`, `discord.yaml`, `livekit.yaml` | `${HOST_CONFIG_HOME}/gustav_voice_code/` | The local configuration values, one file for each component (section 8.4) |
| `gustav_voice_code.env` | `${HOST_CONFIG_HOME}/gustav_voice_code/` | Optional. The secrets that the credential daemon does not give (section 8.5) |
| `logs/` | `${HOST_STATE_HOME}/gustav_voice_code/` | Log files with all levels (LOG_FILE_SIZE (5 MB), LOG_FILE_COUNT (5 files)) |
| `languages.yaml` | `${HOST_CONFIG_HOME}/gustav_voice_code/` | Optional. Language settings that change the default values (section 8.3) |
| `recordings/` | `${HOST_STATE_HOME}/gustav_voice_code/` | The recordings, one folder for each user ID with one folder for each recording (section 5.1, REQ-155) |
| `sessions/` | `${HOST_STATE_HOME}/gustav_voice_code/` | The recordings of earlier versions. The cleanup deletes them by age (REQ-157) |
| `models/` | `${HOST_CACHE_HOME}/gustav_voice_code/` | The model files of the downloader, one folder for each model |

### 8.7 Database

One PostgreSQL database holds the data that grows: the accounts, the user settings, the state of the conversations and the history. Its backup is a task of the deployment.

```mermaid
erDiagram
    account ||--o| deployed_password : "admin only"
    account ||--o{ user_setting : has
    account ||--o{ conversation : has
    conversation ||--o{ agent_session : has
    account ||--o{ history_entry : has
    account {
        text user_id PK "32 random hexadecimal digits"
        text username UK "does not change"
        boolean administrator "the account type"
        text password_hash "section 8.8"
        boolean discord "the Discord flag"
        boolean deleting "locked, the deletion is open"
        timestamptz created_at
        timestamptz last_login "or null"
    }
    deployed_password {
        text username PK "admin"
        text password_hash "the password that the deployment gave last"
    }
    user_setting {
        text user_id PK
        text name PK "section 8.8"
        text value
    }
    conversation {
        text user_id PK
        text front_end PK "discord or livekit"
        text agent "the current agent, or null for the default"
    }
    agent_session {
        text user_id PK
        text front_end PK
        text agent PK
        text session_id "the agent session ID"
    }
    history_entry {
        bigint id PK "increasing, the order of the entries"
        text user_id FK
        text front_end "with user_id: the conversation"
        timestamptz time
        text kind "spoken, typed, reply or notice"
        text text "the text of the entry"
        text original "the transcription before the guard, the texts of the models, or null"
        text language "the language of the text, or null"
        text notice_kind "notice only: the notice kind of section 8.2"
        text agent "the current agent at the time of the entry"
        text agent_session "the agent session ID"
        text agent_chat "the agent chat ID, or null"
        text command_id "the command ID, or null"
        text spoken_text "reply and notice: the text after the speech filters, or null"
        text spoken_words "reply and notice: the spoken words with their times as JSON, or null"
    }
    schema_updates {
        integer number PK "the number of an applied schema update"
        timestamptz applied_at
    }
```

- The schema updates have increasing numbers. At the start, the voice client applies each missing one, in order, in a transaction. A database with a later schema update than the version knows stops the start.
- The deletion of an account deletes each row of the user in each table. The start of a deletion deletes them already, but not the account.
- `text` of a reply and of a notice is the text that the Agent Broker gave, not changed. This is the original text (REQ-183). `spoken_text` is the text of the speech filters (REQ-197); the entry gets it when it is written. `spoken_words` is a JSON list of `SpokenWord` (section 8.9): the entry gets it when its speech ends; a cut speech gives only the words that were made (REQ-198). An entry whose speech never ended, e.g. without a connection, has `null`. A stored list with a word without `text_start` or `text_end` reads as `null`.
- A read of the history gives the last HISTORY_LOAD (50) entries of one conversation, the oldest first.
- The cleanup deletes the entries with a `time` older than HISTORY_RETENTION (30 days).
- The history goes to no other system than the app of its user.

### 8.8 Accounts and user sessions

Passwords (REQ-201):

- A hash is a text `scrypt$<N>$<r>$<p>$<salt>$<hash>`, with N 32768, r 8 and p 3, and a random salt for each password. The parameters are in the text: a later version can use other ones for a new password.
- A password has at most PASSWORD_LENGTH_MAX (256) characters. The password policy applies only when a password is set. The password of the deployment does not need to agree with it.
- At each start, the voice client compares the password of the deployment with `deployed_password`. Only a different one is set for `admin`. Thus a later password of `admin` stays after a restart.
- A comparison takes constant time. At most 2 hashes are made at the same time.

User sessions (REQ-203):

- A session ID has 32 random bytes. It is valid only at the front end of its login: `discord`, `livekit` or `console`. The user sessions are only in memory.
- A session ID never goes into a log.
- The end of a user session does not end a command that runs, and its conversation and its history stay.

Names of the user settings (REQ-202):

| Name | Values | Service default |
| --- | --- | --- |
| `voice_pair.<language>` | The names of the voice pairs of the language | DEFAULT_VOICE_PAIR |
| `start_language` | SUPPORTED_LANGUAGES | DEFAULT_LANGUAGE (`en`) |
| `guard_phrase` | A regular expression of 1 to USER_SETTING_TEXT_MAX (500) characters | GUARD_PHRASE |
| `agent` | The agents of the Agent Broker | AGENT (`claude`) |
| `model.<agent>` | The models of the agent | AGENT_MODEL (`default`) |

- The list waits at most AGENT_LIST_WAIT (5 s) for the agents and for the models of each agent.
- A stored value that is not permitted any more stays in the database. It applies again when it is permitted again.

### 8.9 Room messages

The schemas of the login endpoint and of the room protocol (section 6.1). Each message is a JSON object, UTF-8. A field with `?` can be missing or `null`. A message with an unknown field is valid: the receiver ignores the field. A message with a missing required field or a wrong type is refused.

**Login endpoint:**

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `LoginRequest` | `username` | string | The username |
| | `password` | string | The password |
| `LoginResult` | `url` | string | LIVEKIT_PUBLIC_URL (empty): the address of the signalling for the app |
| | `room` | string | The room of the user: `voice_code.<user ID>` |
| | `identity` | string | The user ID |
| | `token` | string | The token of the app (section 6.1) |
| | `session` | string | The session ID of the user session, for Hello (REQ-203) |
| | `expires_in_s` | integer | TOKEN_TTL (60 s): the time in which a join is possible |
| `LoginError` | `error` | string | `bad_request`, `invalid_login`, `blocked` or `unavailable` |
| | `message` | string | A short text for the user |
| | `retry_after_s` | integer? | `blocked` only: the seconds until the end of the block |

**Calls of the app (RPC payloads and answers):**

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `Hello` | `protocol` | integer | The version of the room protocol: `1` |
| | `session` | string | The session ID of the login |
| | `app_version` | string? | The version of the app, for the log |
| `Welcome` | `protocol` | integer | `1` |
| | `load` | integer | The load number of this Hello (section 6.1) |
| | `conversation` | string | The key of the conversation, `livekit/<user ID>` |
| | `username` | string | The username |
| `TypedCommand` | `request` | string | An ID that the app makes, 1 to 64 characters |
| | `text` | string | The text of the command |
| `CommandRun` | `request` | string | An ID that the app makes, 1 to 64 characters |
| | `command` | string | The ID of a command of the catalog |
| | `choice` | integer? | The number of a choice of the last output of this command |
| | `value` | string? | The value of the choice, e.g. the name of a new workspace |
| `Replay` | `entry` | integer | The `id` of a content item `entry`, at least 1 |
| | `active` | boolean | `true` starts the replay, `false` stops it |
| `SettingsRequest` | `request` | string | An ID that the app makes, 1 to 64 characters |
| `SettingChange` | `request` | string | As above |
| | `name` | string | The name of the user setting (section 8.8) |
| | `value` | string? | The new value; `null`: back to the service default |
| `PasswordChange` | `request` | string | As above |
| | `current` | string | The current password |
| | `new` | string | The new password |
| `Accepted` | `request` | string? | The ID of the call; `null` for a replay |

**Participant attributes of the app** (`AppAttributes`). Each value is a text:

| Attribute | Value | Content |
| --- | --- | --- |
| `voice_code.hold` | `true` or `false` | `true`: a hold of the speech (REQ-191). Another value or no value: no hold |
| `voice_code.guard_enabled` | `true` or `false` | The guard on or off for this connection (REQ-195). Another value or no value: the guard keeps the last value of the connection |

RPC errors of livekit_bot:

| Code | Name | Meaning |
| --- | --- | --- |
| 2001 | `bad_request` | The payload does not agree with its schema, the caller is not the user of the room, or livekit_bot is not in the room |
| 2002 | `no_hello` | A call other than Hello before Hello, e.g. a typed command |
| 2003 | `unsupported_protocol` | The protocol version of Hello is not `1` |
| 2005 | `unknown_command` | The command ID or the choice is not in the catalog of the conversation |
| 2006 | `unknown_entry` | The history of the conversation has no text with the ID of the replay |
| 2007 | `speech_off` | A replay during a hold |
| 2008 | `session_ended` | The session ID is not valid, or the user session ended. The app logs in again |

**Content items** (topic `voice_code.content`). Each item has the fields of the envelope and the fields of its type:

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| Envelope | `type` | string | The type of the item |
| | `load` | integer | The load number of the Hello of the item (section 6.1) |
| | `seq` | integer | 1 for the first item of a load, then +1 for each item, with no gap: the receiver puts the items in this order |
| | `time` | string | UTC, ISO 8601 with milliseconds: the time of the event |
| `state` | `state` | string | `Listening`, `Transcribing`, `Working` or `Speaking` |
| | `muted` | boolean | The track `microphone` of the app is muted |
| | `hold` | boolean | A hold of the speech is active (REQ-191) |
| | `replay` | integer? | The ID of the entry whose replay plays or waits; `null` without a replay (REQ-193) |
| | `agent` | string | The current agent of the conversation |
| | `agent_state` | string? | `idle`, `working` or `stopped`; `null` without a connection to the agent |
| | `chat` | `AgentChat`? | The current agent chat |
| | `status` | string? | The text of the latest status while the agent works. For an administrator, it can be an ERROR log line of the current agent (REQ-167) |
| | `status_language` | string? | The language of `status` |
| `entry` | `id` | integer? | The ID of the history entry; `null` when the store failed |
| | `kind` | string | `spoken`, `typed`, `reply` or `notice` |
| | `text` | string | The text |
| | `original` | string? | As the column `original` of section 8.7 |
| | `language` | string? | The language of the text |
| | `notice_kind` | string? | `notice` only: the notice kind of section 8.2 |
| | `agent` | string | The current agent at the time of the entry |
| | `history` | boolean | `true` for an entry of the history at the connect |
| | `spoken_text` | string? | `reply` and `notice`: the text that the speech filters made for the speech (REQ-197); cut as `text` |
| | `spoken_words` | list of `SpokenWord`? | `reply` and `notice` of the history at the connect: the words that were spoken, with their times (REQ-198); `null` for a new entry and for an entry whose speech did not end |
| `speech_timing` | `entry` | integer | The `id` of the entry whose speech is made; also for a replay |
| | `words` | list of `SpokenWord` | The words of one sentence, in order, before the sentence plays (REQ-198) |
| `history_end` | `count` | integer | The number of history entries that the app got before this item |
| `delivery` | `request` | string | The `request` of the `TypedCommand` |
| | `result` | string | `waiting`, `accepted` or `failed` |
| | `reason` | string? | `waiting`: `busy`. `failed`: `unreachable`, `busy`, `stopped`, `refused` or `session_gone` (REQ-027) |
| `catalog` | `commands` | list of `Command` | The commands of the conversation, in the order of UI-02 |
| `command_output` | `request` | string | The `request` of the `CommandRun` |
| | `command` | string | The ID of the command |
| | `lines` | list of string | The output lines, as in the command channel without the list of the commands |
| | `choices` | list of `Choice` | The choices of the next step; empty at the end of the command |
| `settings` | `request` | string | The `request` of the `SettingsRequest` or of the `SettingChange` |
| | `error` | string? | The reason of a refused change; else `null` |
| | `settings` | list of `UserSetting`? | All user settings, also after a change; `null` when they are not available |
| `password` | `request` | string | The `request` of the `PasswordChange` |
| | `error` | string? | The reason of a refused change; `null`: the password is changed |

| Schema | Field | Type | Content |
| --- | --- | --- | --- |
| `AgentChat` | `id` | string | The agent chat ID |
| | `title` | string? | The title that the agent gave |
| | `workspace` | string | The workspace of the agent chat |
| `Command` | `id` | string | `status`, `agent`, `new_chat`, `new_chat_in`, `chats`, `delete_chat`, or `settings` (not in the app) |
| | `number` | integer | The number of UI-02 |
| | `title` | string | The name of UI-02, e.g. `New chat` |
| `UserSetting` | `name` | string | The name (section 8.8) |
| | `title` | string | The name for a person |
| | `kind` | string | `choice`: only a permitted value; `text`: a free text |
| | `value` | string | The value that applies |
| | `default` | string | The service default |
| | `is_default` | boolean | The user has no own value |
| | `values` | list of `PermittedValue` | The permitted values of a `choice`; empty when they are not available |
| `PermittedValue` | `value` | string | The value |
| | `title` | string | The value for a person |
| `SpokenWord` | `start` | integer | The position of the first character of the word in `spoken_text`, without the punctuation at the start of the word |
| | `end` | integer | The position after the last character of the word in `spoken_text`, without the punctuation at the end of the word |
| | `text_start` | integer | The position of the first character of the place of the word in the `text` of the entry: the text that the Agent Broker gave. A word of a replacement has the whole replaced text, e.g. a code block, a path or a URL (REQ-197). The positions count Unicode code points, as `start` and `end` |
| | `text_end` | integer | The position after the last character of the place of the word in the `text` of the entry |
| | `start_ms` | integer | The start of the word, in milliseconds from the start of the speech of the entry |
| | `end_ms` | integer | The end of the word, in milliseconds from the start of the speech of the entry |
| `Choice` | `number` | integer | The number of the choice; `0` is Back |
| | `label` | string | The text of the choice, e.g. the name of an agent |
| | `current` | string? | The current value, e.g. of a user setting |
| | `note` | string? | A short note about the choice: `default` or `current` |
| | `input` | string | `none`: the choice alone runs the step; `text`: the step needs a `value` |

## 9. Deployment

- The deployment follows the rule docker-deployment of the workspace. The service name is `gustav_voice_code`.
- The deployment project of the host keeps the host files: the local file of each component (section 8.4), an optional `languages.yaml`, `compose.override.yaml`, the grants override and `deploy.sh`. It records the changes to the OS of the target machine.
- On each host, `process.yaml` gives `credentials.vault` and `credentials.socket`, and with livekit_bot on, `frontends.livekit`. `voice_client.yaml` gives the system of each secret of voice_client (section 8.5). With discord_bot on, `discord.yaml` gives `discord.user` (DISCORD_USER), the Discord IDs and the system of the bot token. With livekit_bot on, `livekit.yaml` gives `livekit.public_url` (LIVEKIT_PUBLIC_URL) and the systems of its secrets. `web.yaml` gives `web.trusted_proxies` (WEB_TRUSTED_PROXIES): the reverse proxy (section 9.5).
- The deployment makes the database DATABASE_NAME and the role DATABASE_ROLE before the first start.
- After the first start, the administrator logs in at the console as `admin` and adds the accounts. The account DISCORD_USER needs the Discord flag.
- In the Discord Developer Portal, turn on the Message Content intent of the bot.
- The bot needs these permissions in the Discord server: View Channels, Send Messages, Add Reactions, Read Message History, Connect and Speak. If the channels are private, give the bot access to them.
- At the first start, the voice client downloads its models into the cache folder: the Piper voices and the Silero model. It copies the models of `host_models` into the same folder.
- A restart from the console ends the process with the exit code 3, with both front ends. Docker starts it again.

Commands on the host, in the container of the deploy folder (`components/process/run.sh`):

| Command | Use |
| --- | --- |
| `run.sh qas` | The tests on the target machine (QAS-001, QAS-002, QAS-014), the client flow tests and the bot flow tests |
| `run.sh download` | Only the model download |

### 9.1 Target machine

```mermaid
flowchart TD
    subgraph N["Target host — Ubuntu Server 26.04 LTS"]
        DP["deploy.sh<br/><i>deployment project, run by the owner</i>"]
        subgraph CL["deploy bundle of a release"]
            UP["prepare.sh, compose.yaml"]
        end
        subgraph DK["Docker network gustav, restart policy unless-stopped"]
            VC["gustav_voice_code container"]
            AB["Agent Broker container<br/><i>other project</i>"]
            AS["Audio service container<br/><i>other project</i>"]
            LK["LiveKit server container<br/><i>deployment project</i>"]
            PG[("PostgreSQL container<br/><i>other project</i>")]
        end
        subgraph BR["Docker network edge, also with gustav_voice_code and the LiveKit server"]
            CA["Reverse proxy container<br/><i>deployment project</i>"]
        end
        K["Credential daemon<br/><i>host daemon of maya-creds</i>"]
        HO["hostops<br/><i>host daemon of maya_hostops</i>"]
        DP -->|deploy-release.sh, sync-config.sh, up| UP
        UP -->|deploy folder, image from the registry| VC
        VC -->|HTTP| AB
        VC -->|HTTP| AS
        VC -->|PostgreSQL protocol| PG
        VC -->|secrets, Unix socket| K
        VC -->|restart of the LiveKit server, Unix socket| HO
        HO -->|restarts the container| LK
        VC <-->|signalling and UDP media in the network gustav| LK
        CA -->|login and console, HTTP to WEB_PORT| VC
        CA -->|signalling, WebSocket| LK
    end
    R["Router<br/><i>forwards TCP 443 and UDP media</i>"]
    R --> CA
    R --> LK
```

| Item | Value |
| --- | --- |
| CPU | Intel Core Ultra 5 225H, 14 cores (4 P, 8 E, 2 LP E), AVX2, AVX-VNNI |
| GPU | Intel Arc 130T (integrated, 7 Xe cores). It uses the main memory: no own memory. |
| NPU | Intel AI Boost (NPU 3720). |
| Memory | 32 GB (30 GB usable) |
| OS | Ubuntu Server 26.04.1 LTS, kernel 7.0 |
| Host software | Docker Engine with Compose, the vaultkeeper daemon of maya-creds, hostops of maya_hostops. The NAS of the machine is not part of the system. |

### 9.2 Processes and network

- `compose.yaml` of gustav_voice_code defines the container `gustav_voice_code` with the restart policy `unless-stopped`. Docker starts it again after an end and at boot, unless the owner stopped it. The compose file has `image:` and no `build:`. It holds no value of a host.
- The image holds the code. A restart of the container does not update the code.
- The container is in the Docker networks `gustav` and `edge`. `gustav` is the network of the gustav services. `edge` is the network of the reverse proxy. The container publishes no port. It has no GPU device and no CPU limit.
- `compose.yaml` declares the network `edge` as an external network: the host makes it before the start of the container. Without this network, Docker Compose does not start the container.
- The voice client connects to the Agent Broker at BROKER_URL (`http://gustav_agent_broker:38443`), with no TLS. It connects to the audio service at AUDIO_SERVICE_URL (`http://gustav_audio_service:38445`). The names are the container names in the network `gustav`.
- The container runs as the service user `gustav`: `SERVICE_USER` of `config/service.env` in the folder of gustav_voice_code in the deployment project. Without it, the container runs as the user of `prepare.sh`. The process never runs as root.
- The container has a read-only rootfs and `no-new-privileges`. The credential daemon refuses a caller without them. HOME is the `tmpfs` `/home/gustav_voice_code` of the process user. `/tmp` is a `tmpfs` of the process user too.
- Connections to public services (Discord, Hugging Face) use the certificate check of the OS through `truststore`.
- The web server listens on WEB_PORT (38447) on each address of WEB_LISTEN (`0.0.0.0`): each address of the container. The reverse proxy of the host reaches it through the Docker network `edge`. The reverse proxy is the trusted proxy of the web server: the local file gives WEB_TRUSTED_PROXIES (section 9.5).
- The voice client connects to PostgreSQL at DATABASE_HOST (`postgres`) in the network `gustav`.
- livekit_bot connects to the LiveKit server at LIVEKIT_URL (`ws://livekit:7880`) and to its UDP media port.

| Mount (host → container) | Access |
| --- | --- |
| `${HOST_CONFIG_HOME}/gustav_voice_code/` → `/home/gustav_voice_code/.config/gustav_voice_code/` | Read-write: each component writes its own local file at a change of the console |
| `${HOST_STATE_HOME}/gustav_voice_code/` → `/home/gustav_voice_code/.local/state/gustav_voice_code/` | Read-write |
| `${HOST_CACHE_HOME}/gustav_voice_code/` → `/home/gustav_voice_code/.cache/gustav_voice_code/` | Read-write |
| `/run/maya` → `/run/maya` | Read-only. `compose.override.yaml` of the host adds it. |

The host folders are the XDG folders of the process user. The secrets that the credential daemon does not give come from `gustav_voice_code.env` of the configuration folder (`env_file`, optional, mode 640).

### 9.3 Dependencies

| Dependency | Container | Use |
| --- | --- | --- |
| `py-cord` (archive of pull request 3159) | Voice client | Discord and DAVE voice receive. Needs `davey`, `PyNaCl` and `libopus0`. `install_pycord.py` installs it. |
| `davey` | Voice client | DAVE encryption |
| `piper-tts` (with `onnxruntime` and `onnx`) | Voice client | Speech; `onnx` gives the voices the time of each sound (REQ-198) |
| `wordfreq` | Voice client | Word frequencies of each language: the parts in another language (REQ-154) |
| `onnxruntime` | Voice client | Silero VAD |
| `soxr`, `numpy` | Voice client | Resampling |
| `gustav-agent-broker-client` | Voice client | Broker client and session client, and the message schema as package data. A release wheel, pinned by URL. It needs an Agent Broker of version 0.2.0 or later. |
| `maya-creds` | Voice client | The credential store. A release wheel, pinned by URL. |
| Credential daemon (maya-creds) | Voice client | Secrets, through CREDENTIALS_SOCKET. The daemon must have the socket protocol of maya-creds 0.0.6. |
| `maya-hostops-client` 0.0.3 | livekit_bot | The client library of hostops. A release wheel, pinned by URL. |
| hostops (maya_hostops) | livekit_bot | The restart of the LiveKit server (REQ-209), through HOSTOPS_SOCKET |
| `aiohttp` | Voice client, web | HTTP client and server, SSE; the web server |
| `livekit` 1.3.0 | livekit_bot | The LiveKit Python SDK: rooms, audio tracks, text streams, RPC. The wheel does not depend on the Python version. `requirements-sdk.txt` of livekit_bot: only the image installs it |
| `livekit-api` 2.0.1 | livekit_bot | Tokens of the LiveKit server. It needs no server: `requirements.txt` of livekit_bot and of process |
| `psycopg` with its binary package | Voice client | The database |
| PostgreSQL server | Deployment | The database server |
| `Jinja2` | admin_console | The templates of the pages |
| htmx | admin_console | Loads the parts of a page. One script file in the repository, with its license |
| `ruamel.yaml` | Voice client | Configuration |
| `jsonschema` | Voice client | Check of the messages |
| `truststore` | Voice client | Certificate check of the OS |
| `pytest` | Voice client | Tests |
| `pixeltable-pgserver` | Tests | A PostgreSQL server as a Python package, for the tests of the database |
| Ubuntu packages | Voice client | `python3`, `python3-venv`, `ca-certificates`, `git`, `libopus0`. No Intel GPU runtime. |
| Docker Engine, Compose | Host | Container |

- The archive of Pycord has no git data, and its package list does not include three voice packages. `install_pycord.py` gives the version and adds the packages.
- Each component has `requirements.txt` with the server layer and `requirements-dev.txt` for the tests. `requirements-audio.txt` of voice_client and discord_bot holds Discord, the resampler and the model libraries; `requirements-sdk.txt` of livekit_bot holds the LiveKit SDK and the resampler. The test requirements of livekit_bot hold the resampler too. `requirements-audio.txt` of process names them all for the image. The test path installs only `requirements.txt` and `requirements-dev.txt`.

### 9.4 Images

- A tag `gustav_voice_code-vX.Y.Z` starts the release workflow. The tests of all components run first. The tag version must equal the version of `components/process/pyproject.toml`.
- The workflow builds the image `ghcr.io/npstash/gustav_voice_code:X.Y.Z` from the files of the tag and pushes it also as `latest`. The package is public.
- The release has the deploy bundle `gustav_voice_code-deploy-X.Y.Z.tar.gz`, `image-signature.json` and `SHA256SUMS`. The bundle has `compose.yaml` with the image of the version, `prepare.sh`, the grants file of the project and `image-signature.json`. The grants file of the project names only the repository that signs the image. The workflow signs the image with a GitHub artifact attestation: `image-signature.json` of the release and of the bundle. The daemons of a host accept the container only with it.
- The build context is the repository. The image holds no secret, no vault and no file of another repository. The other projects come as release wheels, pinned by URL.
- The code is in `/opt/gustav_voice_code` of the image.
- The `Dockerfile` names the base image `ubuntu:26.04` by its tag and its digest in `BASE_IMAGE`. Each build uses the image of this digest. The owner changes the digest by hand (REQ-076). Each build upgrades the apt packages from the live Ubuntu archive. Python 3.14 of Ubuntu; a venv with the pinned requirements.
- `prepare.sh` makes the host folders and the deploy folder `${HOME}/containers/gustav_voice_code/` with `compose.yaml` and `.env`. It copies the grants files and `image-signature.json` into the deploy folder.

### 9.5 LiveKit server and public path

The LiveKit server is an external image. The deployment project of the target host holds all its files and the configuration of the reverse proxy. This section gives what livekit_bot, the console and the app need.

| Need | Value |
| --- | --- |
| Signalling for livekit_bot | Port 7880/tcp of the container `livekit` in the network `gustav`: LIVEKIT_URL (`ws://livekit:7880`) |
| Signalling for the app | Port 7880/tcp of the container `livekit`, and a host name of the reverse proxy with a WebSocket proxy to it. LIVEKIT_PUBLIC_URL gives it as a `wss://` address |
| Login for the app, and the console | A second host name of the reverse proxy with a proxy to WEB_PORT (38447) |
| Media | Port 7882/udp of the LiveKit server on each interface. The router forwards it. The TCP media port 7881 and the TURN ports are not published |
| Public address | The LiveKit server finds it through public STUN at its start. A change of the address of the home line needs a restart of its container: livekit_bot does it at the next login (REQ-209). The host name of LIVEKIT_PUBLIC_URL must give the address of the home line, with no CDN proxy |
| Restart of the server | A grant of hostops for `gustav_voice_code`: `containers.control` of the container `livekit` |
| API key and API secret | The LiveKit server reads them from a secrets file in its configuration folder. voice code reads its copy from its vault (section 8.5) |

- The reverse proxy reaches WEB_PORT and the signalling port through the Docker network `edge`. The containers `gustav_voice_code` and `livekit` are in it. No port of the host is published for them.
- The web server sees the address of the container of the reverse proxy in the network `edge` as the sender of each request. WEB_TRUSTED_PROXIES of the host holds the subnet of the network `edge`. It is not the one address of the container: Docker can give the container another address of the subnet at a restart.
- A CDN proxy can be in front of the reverse proxy for the host name of the login. Then WEB_TRUSTED_PROXIES also holds the address ranges of that CDN proxy, and the reverse proxy keeps `X-Forwarded-For` only from these ranges. From each other sender, the reverse proxy replaces the header with the address of the sender.
- The configuration of the host gives the subnet two times, with the same value: to the network `edge`, and to the voice client in WEB_TRUSTED_PROXIES. Docker does not select it: else it can give the network another subnet when it makes the network again. The configuration of the reverse proxy and WEB_TRUSTED_PROXIES give the same address ranges of the CDN proxy.
- A check after a deploy: the INFO line of the start of the web server names the trusted proxies, and a login gives no WARNING `the address of a login is not known`. This WARNING names the address of the sender: its network is missing in WEB_TRUSTED_PROXIES.
- Each container of the network `edge`, and each process of the host that sends from an address of the subnet, can give an address in the header (REQ-170, "Remaining risk").
- The host names and the subnet are host values. Only the deployment project holds them.

#### Known limits

- The check after a deploy does not show the address that a login counts (section 6.1 gives the log lines). The block of an address needs the address of the client in `X-Forwarded-For` from each proxy.

## 10. Open issues

- **DESIGN-OI-02** — [#62](https://github.com/npstash/gustav_voice_code/issues/62): the health line (REQ-093) has no design for these parts: the line of the voice client when discord_bot is off, the line of livekit_bot, and the configuration key of HEARTBEAT (60 s) for both.
- **DESIGN-OI-06** — Nothing separates the users at the agents. The Agent Broker trusts its clients for the user, and the users of one agent share its container ([gustav_agent_broker#16](https://github.com/npstash/gustav_agent_broker/issues/16)).
- **DESIGN-OI-09** — [#16](https://github.com/npstash/gustav_voice_code/issues/16): the key and the texts of the message for a command that the owner check rejects (REQ-143) have no design.

## 11. Default values

This document uses also the values of [SRS.md](SRS.md#default-values) and of [QAS.md](QAS.md#default-values). HEARTBEAT_TIMEOUT, RECONNECT_INTERVAL and REPLY_REPLAY are values of gustav_agent_broker.

| Name | Default | Unit | Configuration key | Meaning |
| --- | --- | --- | --- | --- |
| BROKER_URL | `http://gustav_agent_broker:38443` | — | client `server.url` | Address of the Agent Broker |
| CREDENTIALS_SOCKET | empty | — | process `credentials.socket` | The socket of the credential daemon, e.g. `/run/maya/maya-creds-vaultkeeper-daemon.sock`. Empty: no credential daemon |
| VAD_FRAME | 32 | ms | — | Frame length of Silero VAD at 16 kHz (512 samples) |
| VAD_THRESHOLD | 0.3 | — | client `segmenter.vad_threshold` | Minimum speech probability of a speech frame: 0.1 to 0.9 |
| SPLIT_PAD | 40 | ms | — | Silence kept at each end of a part of the method `split` |
| SPEECH_FILTERS | `markdown`, `urls`, `paths`, `hashes`, `parentheses`, `symbols` | — | client `speech.filters` | The speech filters of the spoken text of a reply or a notice, in order; the defaults of [SRS.md](SRS.md#default-values) |
| SPEECH_THREADS | 4 | threads | client `feedback.speech_threads` | Threads of onnxruntime for each Piper voice; applies after a restart |
| SPEECH_NOISE_W | 0.333 | — | client `feedback.speech_noise_w` | Random change of the length of each sound of each Piper voice: 0 to 1; 0: none. Applies after a restart |
| LIVEKIT_URL | `ws://livekit:7880` | — | livekit_bot `livekit.url` | Address of the signalling of the LiveKit server for livekit_bot |
| LIVEKIT_PUBLIC_URL | empty | — | livekit_bot `livekit.public_url` | Address of the signalling of the LiveKit server for the app, through the reverse proxy. The local file of livekit_bot on the host gives it |
| LIVEKIT_CONTAINER | `livekit` | — | livekit_bot `livekit.container` | Name of the container of the LiveKit server |
| HOSTOPS_SOCKET | `/run/maya/hostops.sock` | — | livekit_bot `livekit.hostops` | The socket of hostops |
| LIVEKIT_ADDRESS_WAIT | 2 | s | — | Longest wait for the address that the LiveKit server announces, and for the address of its host name |
| LIVEKIT_IDENTITY | `voice_code.bot` | — | — | Identity of livekit_bot in each room |
| WEB_PORT | 38447 | — | web `web.port` | Port of the web server |
| WEB_BODY_MAX | 256 | KiB | — | Maximum size of the body of a request |
| WEB_BODY_TIMEOUT | 5 | s | — | Maximum time to get the body of a request |
| WEB_LINGER | 1 | s | — | Time until the connection of a body that is refused closes |
| WEB_IDLE_TIMEOUT | 15 | s | — | Time after which a connection with no complete request closes |
| WEB_LISTEN_RETRY | 30 | s | — | Interval of the tries to open an address of WEB_LISTEN that is not available |
| DATABASE_HOST | `postgres` | — | client `database.host` | Host of the PostgreSQL server |
| DATABASE_PORT | 5432 | — | client `database.port` | Port of the PostgreSQL server |
| DATABASE_NAME | `gustav_voice_code` | — | client `database.name` | Name of the database |
| DATABASE_ROLE | `gustav_voice_code` | — | client `database.role` | Role of the voice client |
| DATABASE_CONNECT_TIMEOUT | 5 | s | — | Maximum time of a try to connect |
| DATABASE_RETRY_INTERVAL | 2 | s | — | Wait between two tries at the start |
| PASSWORD_LENGTH_MAX | 256 | characters | — | Maximum length of a password |
| USER_SETTING_TEXT_MAX | 500 | characters | — | Maximum length of a user setting with a free text |
| AGENT_LIST_WAIT | 5 | s | — | Maximum wait for the agents and the models in the list of the user settings |
| RESTART_WAIT | 1 | s | — | Time from the answer of the console to the stop of the front ends |
| LOGIN_QUEUE_MAX | 50 | logins | — | Maximum logins that wait for the check of their password |
| LOGIN_BODY_MAX | 4 | KiB | — | Maximum size of the body of a login |
| LOGIN_TRACKED_MAX | 100000 | entries | — | Maximum addresses with a count of failed logins or a block; the same maximum of usernames with a count or a limit |
| LOGIN_LOG_LINES | 5 | lines | — | Log lines of refused logins in LOGIN_LOG_INTERVAL |
| LOGIN_LOG_INTERVAL | 60 | s | — | Time after which one log line gives the number of the other refused logins |
| SEND_TIMEOUT | 10 | s | — | Maximum time to send one item into the room |
| PLAY_MARGIN | 10 | s | — | Time that the playback of an audio can take more than its length |
| LOAD_WAIT | 20 | s | — | Maximum wait of an output for the end of the first load |
| RPC_ANSWER_MAX | 1 | s | — | Maximum time of livekit_bot to answer an RPC call |
| FRESH_PRESENCE | 10 | s | — | Time after a join event in which a Hello comes from that participant |
| JOIN_EVENT_WAIT | 10 | s | — | Maximum time from a Hello to the join event of its participant |
| PRESENCE_GRACE | 2 | s | — | Wait of a Hello for a join event when livekit_bot knows only an older participant |
| SPEECH_RATE | 48000 | Hz | — | Sample rate of the track `speech`, mono |
| SUBSCRIBE_WAIT | 5 | s | — | Maximum wait for the app to get the track `speech` before the first audio |
| PUBLISH_TIMEOUT | 10 | s | — | Maximum time of the room to take the track `speech` |
| JOIN_TIMEOUT | 15 | s | — | Maximum wait of livekit_bot for the answer of the LiveKit server to a join |
| ENTRY_TEXT_MAX | 256 | KiB | — | Maximum text of a content item `entry`; a longer text is cut |
