# Software Requirements Specification (SRS) — Voice Code

The required behaviour of Voice Code. The container is the **voice client** (the Discord bot). See [DESIGN.md](DESIGN.md), section 4. The agents are behind the Agent Broker. Their own designs give their behaviour. The voice client uses the agents through the Agent Broker and the speech to text of the audio service ([DESIGN.md](DESIGN.md), section 3). The current agent is the agent that the voice client uses (REQ-140).

**Requirement format:** Structured

Values are uppercase names. Their defaults are in [Default values](#default-values), in [DESIGN.md](DESIGN.md#12-default-values), or in the document that the table names.

---

## 1. Audio

### 1.1 Languages

#### REQ-001 — Supported languages

- **Basic Flow:** The system shall support the languages in SUPPORTED_LANGUAGES (`en`, `pl`).

#### REQ-005 — Change of language

- **Basic Flow:** The voice client shall not detect or change the language of a command. The agent changes the language of its replies. Example: the language is English, and the user asks in English for Polish replies. The next reply is in Polish.

#### REQ-006 — Models in memory

- **Trigger:** The voice client starts.
- **Basic Flow:** The voice client shall load all its models before it joins the voice channel: each voice that a sentence language uses (REQ-154), the word frequencies of each language (REQ-154) and the voice activity detection model. It shall keep them in memory and never load a model on demand.

#### REQ-007 — Language of speech

- **Basic Flow:** The voice client shall send no language with a transcription request. The audio service detects the language of each utterance. The voice client shall not use the language of the replies for the transcription.

#### REQ-010 — Language at start

- **Trigger:** The voice client starts.
- **Basic Flow:** The voice client shall set the current language to DEFAULT_LANGUAGE (`en`).

### 1.2 Audio input

#### REQ-011 — Join the voice channel

- **Trigger:** An allowed user enters the voice channel.
- **Basic Flow:** The voice client shall join the voice channel.

#### REQ-012 — Leave the voice channel

- **Trigger:** No user is in the voice channel.
- **Basic Flow:** The voice client shall leave the voice channel. Other bots do not count as users.

#### REQ-013 — Allowed users

- **Basic Flow:** The voice client shall accept speech and commands only from the users in ALLOWED_USERS (the owner). The value `*` allows all users.

#### REQ-014 — Recording state

- **Basic Flow:** The voice client shall record speech only in the Listening state. It shall not record speech while the agent works on a command. The session recording (REQ-155) keeps only this speech.

#### REQ-015 — Utterances

- **Basic Flow:**
  1. The voice client shall keep PRE_SPEECH_AUDIO (300 ms) of audio before the first speech of an utterance.
  2. The voice client shall end the utterance at the first of these events: no speech for SILENCE_TIMEOUT (2000 ms), or a length of MAX_UTTERANCE (90000 ms). Time without audio packets counts as time without speech. The MAX_UTTERANCE (90000 ms) time starts at the first speech after a pause.
  3. The voice client shall cut the audio of the utterance POST_SPEECH_AUDIO (150 ms) after the last speech.
  4. The voice client shall start the next utterance with a new time.
- **Alternative Flow:**
  - The utterance has less than MIN_UTTERANCE (250 ms) of speech → the voice client discards it. Non-speech at the end does not count.
  - The guard discards an input → the voice client starts the next utterance with a new time.

#### REQ-016 — Speech in noise

- **Basic Flow:** The voice client shall find speech with a voice activity detector that ignores steady noise, for example the noise in a moving car. Noise without speech shall not start an utterance and shall not keep an utterance open.

#### REQ-020 — Transcription by the audio service

- **Basic Flow:** The voice client shall get the text of each utterance from the audio service at AUDIO_SERVICE_URL (`http://127.0.0.1:38445`), on the local machine. It shall send the utterance as WAV, 16 kHz mono, with the model TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`). It shall load no speech recognition model.
- **Alternative Flow:** The audio service answers `429` → the voice client tries again until DELIVERY_TIMEOUT (30 s) ends. It waits the time of the header `Retry-After` before each try.
- **Exception Flow:** The audio service is not reachable or answers with an error → the voice client speaks the message "error", drops the utterance and logs an ERROR.

#### REQ-022 — Vocabulary

- **Basic Flow:** The voice client shall give VOCABULARY_PROMPT to the audio service as the prompt of each utterance, so that it writes development terms and product names correctly.

#### REQ-023 — Model of an utterance

- **Basic Flow:** The voice client shall send each utterance with the model TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`), as a priority request, with the audio preprocessing of the audio service. It shall not select the model by the length of the utterance.

#### REQ-161 — Short utterance with different texts

- **Pre-condition:** The audio service gives the text of each model of TRANSCRIPTION_MODEL.
- **Trigger:** An utterance has less than AGREE_BELOW (1000 ms) of speech.
- **Basic Flow:** The voice client shall send the command to the agent only if each model gives the same words. Letter case and punctuation do not count.
- **Exception Flow:** The models give different words → the voice client sends nothing to the agent and speaks the message "too short" (DESIGN, section 8.3).
- The audio service gives the text of only one model → the voice client sends the command.

#### REQ-143 — Owner check

- **Pre-condition:** OWNER_IDENTITY (empty) is set and OWNER_FILTER_ENABLED (false) is true.
- **Trigger:** The voice client sends an utterance to the audio service.
- **Basic Flow:**
  1. The voice client shall ask the audio service to identify the speaker (`speakers=identify`). It shall accept the command only if the identity of the speaker in the result is OWNER_IDENTITY (empty).
  2. The voice client shall do the owner check before the guard (REQ-021). It shall not apply the guard to a command that the owner check drops or rejects.
- **Alternative Flow:** OWNER_IDENTITY (empty) is empty, or OWNER_FILTER_ENABLED (false) is false → the voice client does no owner check. It sends no `speakers` field and accepts the command of each speaker.
- **Exception Flow:**
  - The identity is another identity → the voice client drops the command with no spoken message and logs it at INFO.
  - The result says that the identification is not possible, or the identity is missing → the voice client rejects the command and says so.

#### REQ-145 — Segmenter provider

- **Basic Flow:** The voice client shall find the utterances with the segmenter that SEGMENTER_PROVIDER (`silero`) selects.

#### REQ-021 — Guard phrase

- **Pre-condition:** GUARD_ENABLED (false) is true.
- **Trigger:** A transcription is complete, and the owner check accepts it or is off (REQ-143).
- **Basic Flow:** The voice client shall remove GUARD_PHRASE (`do it`) from the end of the transcription before it sends the command. Case, spaces and punctuation at the end do not count.
- **Exception Flow:** The transcription does not end with GUARD_PHRASE (`do it`) → the voice client discards the input, speaks the message "incomplete" and listens again.

#### REQ-025 — Send a spoken command

- **Trigger:** The processing of an utterance ends.
- **Basic Flow:** The voice client shall send the command text to the session of the current agent (REQ-142) with the mode `voice`.
- **Exception Flow:** The text is empty after processing → the voice client speaks the message "no command" and listens again.

#### REQ-027 — Command delivery

- **Basic Flow:** The voice client shall send a command only when the session of the current agent reports the state `idle` or `stopped`. In `stopped`, the Agent Broker tries the session again with the command. It shall try again until the current agent accepts the command, for a maximum of DELIVERY_TIMEOUT (30 s). A retry sends the same command with the same ID. The reason of a wait is "unreachable", "busy" or "stopped", from the last state that the voice client knows.
- **Alternative Flow:**
  - The command waits for DELIVERY_NOTICE_INTERVAL (5 s) → the voice client speaks the reason and "please wait, retrying". It does this again after each DELIVERY_NOTICE_INTERVAL (5 s).
  - The Agent Broker answers `503` `agent_unavailable` → the reason is "unreachable". The voice client waits and tries again.
  - The Agent Broker answers `404` → the session is gone (REQ-142).
- **Exception Flow:**
  - DELIVERY_TIMEOUT (30 s) ends → the voice client speaks the reason and "command delivery failed".
  - The Agent Broker refuses the command with another error than busy, `503` `agent_unavailable` or `404` → the voice client speaks "refused" and "command delivery failed" at once.

### 1.3 Audio output

#### REQ-029 — Sound at the start of listening

- **Trigger:** The voice client starts to listen.
- **Basic Flow:** The voice client shall play sound 1. It shall start to capture an utterance only after the end of sound 1.

#### REQ-030 — Sound at the end of an utterance

- **Trigger:** The voice client ends an utterance and starts to process it.
- **Basic Flow:** The voice client shall play sound 2.

#### REQ-031 — Sound for an accepted command

- **Trigger:** The current agent accepts a spoken command.
- **Basic Flow:** The voice client shall play sound 3.

#### REQ-032 — Different sounds

- **Basic Flow:** The voice client shall make sounds 1, 2 and 3 different from each other.

#### REQ-033 — Speak replies and notices

- **Trigger:** A reply or a notice comes. A notice can be a background result: the result of work that the agent did after the end of a command, e.g. a background task.
- **Basic Flow:** The voice client shall speak the full reply or notice in the language that the Agent Broker gives. It shall not shorten a reply. This applies also to commands from other clients. The language of a reply or a background result becomes the current language.
- **Alternative Flow:**
  - A status cue plays when a reply comes → the voice client speaks the reply after the cue ends.
  - Another spoken output ended a short time before → the voice client starts the next spoken output no earlier than OUTPUT_GAP (1 s) after the end of the earlier one. This applies to each spoken output: replies, notices, messages, status cues and sounds.
  - The voice client is not in the voice channel → the voice client speaks nothing and keeps no replies or notices for later.

#### REQ-034 — Speech of a long text

- **Basic Flow:** The voice client shall make the speech of a text part by part, in order. A part is a sentence, or a part of a sentence in another language with the method `split` (REQ-154).
  1. The voice client shall start to speak when the complete parts give at least PREBUFFER (1000 ms) of speech, or when all parts are made. It shall not start with a part that is not complete.
  2. It shall make the next parts while it speaks.
  3. It shall speak the parts of one text as one stream, without pauses between them.
- **Alternative Flow:** The next part is not ready at the end of the part before → the stream continues with silence until the part is ready.

#### REQ-154 — Parts in another language

- **Basic Flow:** The voice client shall find the words of a spoken sentence that are in another language of SUPPORTED_LANGUAGES (`en`, `pl`). It shall speak them with the MULTILINGUAL_METHOD of the language of the sentence:
  - `split`: each part with the voice of its language.
  - `phonemes`: the voice of the language of the sentence, each part with the pronunciation rules of its language.
  - `none`: the voice of the language of the sentence, with its own pronunciation rules.
- The configuration gives a list of voices for each language (VOICES). Each sentence language has its own voice for each language (SENTENCE_VOICES). The voice of its own language speaks each sentence of that language, also a sentence with no part in another language. With `phonemes`, the voice of another language gives only its pronunciation rules.
- Each voice of SENTENCE_VOICES shall be in VOICES of its language. The voice client shall download each voice of VOICES and load only the voices of SENTENCE_VOICES.
- The language of the sentence is the language of the output (REQ-033, REQ-037, REQ-044). This applies to each spoken output: replies, notices, status cues and messages.
- A change of MULTILINGUAL_METHOD applies at once.

#### REQ-037 — Status cues

- **Pre-condition:** The agent works.
- **Basic Flow:** The voice client shall speak the latest status NARRATION_FIRST (3 s) after the agent starts to work, and then NARRATION_INTERVAL (15 s) after each status cue, in the language that the Agent Broker gives for it. If no status exists after NARRATION_FIRST (3 s), it shall speak the first status when it comes. It shall not speak older statuses. Each status cue starts the NARRATION_INTERVAL (15 s) again. A log event of level ERROR from the current agent is a status for the cues. The voice client shall never speak log events of other levels.
- **Alternative Flow:** The user speaks → the voice client speaks the latest status at once, without sound 1, a maximum of one time in STATUS_COOLDOWN (10 s).

#### REQ-042 — Failure messages

- **Basic Flow:** The voice client shall tell the user about each failure with a spoken message.
- **Exception Flow:**
  - The Agent Broker or the session stream becomes not reachable → the voice client speaks the message "unreachable" one time. If a command is in delivery at that time, the voice client does not speak this message: the notices of REQ-027 give the reason.
  - The agent gives an empty reply → the voice client speaks "empty reply".

#### REQ-044 — Language of the messages

- **Basic Flow:** The voice client shall speak its own messages in the current language. The texts are in [DESIGN.md](DESIGN.md), section 8.3.

## 2. Text interaction

### 2.1 Typed commands

#### REQ-045 — Typed command

- **Trigger:** An allowed user writes a message in the text channel.
- **Basic Flow:**
  1. The voice client shall send the message to the session of the current agent as a command, with the mode TYPED_MODE (`text`). Audio processing does not apply. A change of TYPED_MODE (`text`) applies to the next command.
  2. When the current agent accepts the command, the voice client shall add the reaction 👍 to the message.
- **Alternative Flow:** The session is busy → the voice client adds the reaction ⏳ and keeps the command in a queue. It sends the command when the session is no longer busy, then removes ⏳. The wait in the queue has no time limit and no spoken notices. Queued commands go out in the order that they came.
- **Exception Flow:** Another reason stops the delivery → the voice client removes ⏳ and delivers as REQ-027 says, with a new DELIVERY_TIMEOUT (30 s). The delivery fails → the voice client adds no reaction.

#### REQ-050 — Reply and notice as text

- **Trigger:** A reply or a notice of the current session comes.
- **Basic Flow:** The voice client shall write the reply or the notice into the text channel, also when it is not in the voice channel.
- **Alternative Flow:** The text is longer than DISCORD_MESSAGE_MAX (2000 characters) → the voice client writes it in more than one message.

#### REQ-052 — Spoken commands, replies and notices in the text channel

- **Basic Flow:** The voice client shall write only spoken commands, replies and notices into the text channel. It shall not write its own messages, status cues or sounds there.
- The voice client shall write each spoken command as text before it sends it to the agent, in a form that differs from a reply. It shall also write a spoken command that it does not send because the models give different texts (REQ-161), with the mark "(not sent)" and the text of each model. It shall write no line for an utterance that the segmenter drops.

#### REQ-053 — Always on

- **Basic Flow:** The voice client shall always accept typed commands, in each state of the voice client.

#### REQ-139 — Text chat of the voice channel

- **Basic Flow:** The voice client shall not read and not write the text chat of the voice channel.

### 2.2 Command channel

#### REQ-054 — Users of the command channel

- **Basic Flow:** The voice client shall accept commands in the command channel only from the users in ALLOWED_USERS (the owner).

#### REQ-055 — Output of the command channel

- **Basic Flow:** The voice client shall end each output in the command channel with the numbered list of the available commands. It shall not show a status at the top of an output. The Status command gives the status.

#### REQ-057 — Status

- **Trigger:** The user selects Status.
- **Basic Flow:** The voice client shall show the status of the voice client and of the current agent. The agent part shows the name of the current agent, the container state, the agent state, the version, the session ID and the session state. See UI-02.

#### REQ-061 — Restart bot

- **Trigger:** The user selects Restart bot.
- **Basic Flow:** The voice client shall send its answer, then end with RESTART_EXIT_CODE (3).

#### REQ-153 — Control of the current agent

- **Trigger:** The user selects Start agent, Stop agent or Restart agent.
- **Basic Flow:** The voice client shall start, stop or restart the container of the current agent through the Agent Broker. It shall send the answer of the Agent Broker.

#### REQ-063 — The bot always runs

- **Basic Flow:** The voice client shall run while an agent is stopped or not reachable.

#### REQ-064 — Log levels

- **Trigger:** The user sends a component number and a level in the log level menu.
- **Basic Flow:** The voice client shall apply the level at once and save it in its configuration.
- **Alternative Flow:** The user sets the level of all components of the current agent → the voice client sets the level of each component of the agent through the configuration API of the Agent Broker.

#### REQ-065 — Edit the configuration

- **Trigger:** The user sends a parameter number and a value in the configuration menu.
- **Basic Flow:** The voice client shall check the type of the value and save it in its configuration file. The change applies at once, or after Restart bot, as [DESIGN.md](DESIGN.md), section 8.4 says. The menu shows for each entry when a change applies.
- **Exception Flow:** The voice client cannot start with the value, for example a model name that is not in `models` → the voice client refuses the value and keeps the old value.

#### REQ-066 — Server configuration

- **Trigger:** The user sends a parameter number and a value in the server configuration menu.
- **Basic Flow:** The voice client shall send the value to the current agent through the Agent Broker. It shall not write the configuration file of the agent.

#### REQ-068 — Remote control

- **Basic Flow:** The system shall accept remote control only through the command channel and the API of the Agent Broker.

## 3. Lifecycle

#### REQ-069 — Start at boot

- **Trigger:** The machine starts.
- **Basic Flow:** The system shall start the voice client, also when no user logs in. The restart policy `unless-stopped` of Docker Compose starts it, unless the owner stopped it.

#### REQ-152 — Restart after an end

- **Trigger:** The process of a container ends.
- **Basic Flow:** The system shall start the container again with the same image, through the restart policy `unless-stopped` of Docker Compose.

#### REQ-074 — Manual update

- **Basic Flow:** The system shall apply new code only when the owner runs `deploy.sh` of the deployment project of the host. `deploy.sh` downloads the deploy bundle of the release, runs its `prepare.sh`, and then runs `docker compose up -d` with the image of the release. A restart of the container does not update the code. A push to the branch does not restart the container.
- **Alternative Flow:** A configuration file or a secret changes → the change applies at the next start of the container.

#### REQ-076 — Dependency versions

- **Basic Flow:** The system shall not change a dependency version automatically. The owner changes a pin by hand.

## 4. Administration and maintenance

### 4.1 Model downloader

#### REQ-077 — Model files

- **Trigger:** The voice client starts.
- **Basic Flow:**
  1. The voice client shall check each model file that its configuration uses. A model is a Hugging Face repository at a fixed revision (all its files, or the files that the configuration names), or a list of file URLs.
  2. The voice client shall download each missing or incomplete file to the file `[name].download`, and log the progress.
  3. The voice client shall rename the file to `[name]` when it is complete, and write the marker `[name].done` with the size of the file.
- **Alternative Flow:** The file has the size that the server gives, and the correct SHA-256 when the repository or the configuration gives one → the voice client does not download it again.
- **Exception Flow:**
  - A download stops → the voice client continues the partial file and tries a maximum of DOWNLOAD_ATTEMPTS (3) times.
  - The server cannot give the size of a file → the voice client uses the local file only if its marker has the size of the file, and the SHA-256 is correct when the configuration gives one. Otherwise the voice client does not start.

### 4.2 Logs

#### REQ-082 — Log line

- **Basic Flow:** The system shall write each log line with the time, the level, the component and the message.

#### REQ-083 — Level of each component

- **Basic Flow:** The system shall have one log level for each component. The default is LOG_LEVEL (INFO). The system shall write all lines, at all levels, to the log file. The level of a component selects only the lines that go out of the container.

#### REQ-084 — Content of INFO

- **Basic Flow:** The system shall log at INFO the results that the user sees and the lifecycle changes: commands, replies, notices, status texts, starts, stops, connections, joins and leaves.

#### REQ-085 — Content of DEBUG

- **Basic Flow:** The system shall log at DEBUG the frequent lines that only show activity: utterances, discarded noise, transcriptions, guard discards, spoken messages, status cues, present model files, health lines.

#### REQ-086 — Unexpected error

- **Trigger:** An unexpected error occurs.
- **Basic Flow:** The container shall write the error with its traceback to its log file before it stops.

#### REQ-087 — Voice client log

- **Basic Flow:** The voice client shall write all its lines to its log file, and the lines at or above the level of each component to the log channel. It shall group the lines into messages of up to DISCORD_MESSAGE_MAX (2000 characters) and send a maximum of one message in LOG_SEND_INTERVAL (2 s). The lines wait until they go out, also before the Discord connection. At start, the voice client shall write its version: the commit ID, the commit date and the commit subject, with a maximum of COMMIT_SUBJECT_MAX (80 characters).
- **Alternative Flow:**
  - A line is similar to a line that waits → the voice client does not keep the new line. The waiting line shows the number of similar lines and the time of the last one. Similar lines have the same level and component, and the same text when the numbers are ignored.
  - A log event of an agent comes from the broker stream → the voice client writes it only into the log channel. The levels of the voice client do not filter these lines. The component of these lines is the name of the agent.
- **Exception Flow:** More than LOG_BUFFER_LINES (500) lines wait → the voice client drops the oldest line of the lowest level. The next message starts with a summary: the number of dropped lines for each component and level.

#### REQ-092 — Log file size

- **Basic Flow:** The system shall start a new log file at LOG_FILE_SIZE (5 MB) and keep LOG_FILE_COUNT (5 files) old files.

#### REQ-093 — Health line

- **Basic Flow:** The system shall write a health line at DEBUG every HEARTBEAT (60 s). The voice client line shows the voice connection, the connection to the Agent Broker, the state and the free memory.

### 4.3 Command-line mode

#### REQ-095 — Command-line mode

- **Basic Flow:** The voice client shall have a command-line mode that loads no Discord library, no audio library and no model. In this mode, it shall give no maintenance channels, no configuration changes and no log output.

#### REQ-096 — Commands from standard input

- **Pre-condition:** The voice client is in the command-line mode.
- **Basic Flow:**
  1. The voice client shall read one command from each line of standard input and send it with the mode `text`.
  2. The voice client shall print each event of the session stream as the event type and its JSON body.
  3. The voice client shall wait for the end of the command before it sends the next command.

#### REQ-100 — Live Agent Broker

- **Pre-condition:** The voice client is in the command-line mode.
- **Basic Flow:** The voice client shall connect to a live Agent Broker with its own configuration and credentials. It shall use the certificate of the Agent Broker. It shall select the agent and the session as REQ-140 and REQ-142 say.

### 4.4 Configuration

#### REQ-101 — Default and local values

- **Basic Flow:** The system shall have two configuration files: the default values, which come with the code, and the local values of the machine. A local value replaces the default value of the same key. The owner can edit the local file by hand.

#### REQ-102 — Read at start

- **Basic Flow:** The voice client shall read its configuration files only at start. A change of a file by hand applies after a restart.

#### REQ-103 — Changes go to the local file

- **Trigger:** A menu changes a value.
- **Basic Flow:** The system shall write the value only into the local file and keep the comments of that file.

#### REQ-105 — Local values after an update

- **Trigger:** A container starts with new code.
- **Basic Flow:** The system shall keep the local values. A key that is new in the default values gets its default value.
- **Exception Flow:** A local value has a key that the default values do not have → the system logs a WARNING and does not use the value.

#### REQ-104 — Secrets

- **Basic Flow:** The system shall keep no secrets in the configuration files. The local file of the host gives the vault and the system of each secret. The system shall read each secret one time at the start, from the credential store of maya-auth: the credential daemon of the host, the vault, or the environment variable of the secret.
- **Exception Flow:** A secret is missing → the start fails, and the log tells which secret.

### 4.5 Session recording

#### REQ-155 — Record each voice session

- **Pre-condition:** SESSION_RECORDING (true).
- **Trigger:** The voice client joins the voice channel. The session ends when it leaves the voice channel.
- **Basic Flow:** The voice client shall record the session for debugging:
  1. The audio of each utterance that the segmenter gives (REQ-015), and of each utterance that it drops as noise because it has less speech than MIN_UTTERANCE.
  2. A transcript line for each input and each output: spoken and typed commands, inputs that the guard discards, short utterances for which the models give different texts (REQ-161), utterances that the segmenter drops as noise, replies, notices, status cues and messages. The spoken outputs are kept as text, with their language.

#### REQ-156 — Recording on and off

- **Basic Flow:** The voice client shall record nothing when SESSION_RECORDING is false. A change of SESSION_RECORDING applies at once.

#### REQ-157 — Storage of the recordings

- **Trigger:** The voice client starts, and then each SESSION_CLEANUP_INTERVAL (24 h).
- **Basic Flow:** The voice client shall delete the recorded sessions that are older than SESSION_RETENTION (30 days). Then it shall delete the oldest sessions while all sessions together are larger than SESSION_STORAGE_MAX (500 MB). It shall never delete the current session.

#### REQ-158 — Access to the recordings

- **Basic Flow:** The voice client shall keep the recordings on the target host, readable only by the process user. It shall send them to no other system.

## 5. AI agent

### 5.4 Slash commands

#### REQ-138 — Slash commands are typed

- **Basic Flow:** The voice client shall not interpret the text of a command and shall register no Discord commands. Slash commands are typed only.

### 5.5 Agent selection

#### REQ-140 — Default agent

- **Trigger:** The voice client starts.
- **Basic Flow:** The voice client shall use the current agent from its state folder. Without a stored agent, it shall use AGENT (`claude`).

#### REQ-141 — Change of agent

- **Trigger:** The user selects the Agent command in the command channel (UI-02).
- **Basic Flow:**
  1. The voice client shall list the agents of the Agent Broker.
  2. The user sends `[number] [name]`. The voice client shall make the named agent the current agent and store it in its state folder.
  3. The voice client shall take the session of the new agent (REQ-142).
  4. The voice client shall keep the session client of the old agent until it expects no more events. Then it shall close it.
- **Exception Flow:** The name is not the name of an agent → the voice client shows an error line and does not change the current agent.

#### REQ-142 — Session of the current agent

- **Trigger:** The voice client starts, or the current agent changes.
- **Basic Flow:** The voice client shall use the session ID that its state folder holds for the current agent. It shall send all commands to this session. It shall keep one session ID for each agent. A session has one current chat. A change to another session of the same agent is out of scope. A change to an earlier chat of the same agent is out of scope.
- **Alternative Flow:**
  - The state folder holds no session ID for the agent, or the session is gone → the voice client creates a session. The session gets a new chat. The session is gone when the Agent Broker answers `404` for the session stream or for a command. The session gets the client ID CLIENT_ID (`voice_code`) and the user DISCORD_USER (empty). The new chat gets the workspace WORKSPACE (`voice_code_workspace`) and the model AGENT_MODEL (`default`). With `default`, the voice client sends the default model of the agent. The voice client stores the new session ID for the agent. After a `404` for a command, the voice client drops that command and says so. It does not send the command to the new session.
  - The new chat uses the default value of WORKSPACE (`voice_code_workspace`) → the voice client sends `force`. For another value, it does not send `force`.
  - The session stream gives a new current chat, e.g. after `/clear` of the agent → the voice client uses the new chat. It writes the ID and the workspace of the chat to the log at INFO. It gives no output.
- **Exception Flow:** DISCORD_USER is empty, or it is not a user ID of the Agent Broker → the start fails. The log tells the reason.

#### REQ-159 — Instructions of a session

- **Trigger:** The voice client creates a session, or opens a stored session.
- **Basic Flow:** The voice client shall give the agent its instructions for the session: the text SYSTEM_PROMPT, then the steps for each agent kit of AGENT_KITS. An agent kit is a git repository with an `AGENTS.md`. The steps tell the agent to use a copy of the kit that the workspace holds, else to clone the kit into `.agent_kits/<name>` of the workspace, and then to read its `AGENTS.md` and to apply its rules.
- **Alternative Flow:** The session is a stored session → the voice client sends the instructions as a setting of the session. The agent applies them only when they differ from the instructions of the session.
- **Exception Flow:** The agent or the Agent Broker refuses the setting → the voice client writes a WARNING and uses the session.

#### REQ-160 — New chat

- **Trigger:** The owner sends the command "New chat" in the command channel (UI-02).
- **Basic Flow:** The voice client shall make a new chat the current chat of the current session. The current session is the session of the current agent. The new chat gets the workspace and the model as in REQ-142. The voice client shall keep the session, its ID and its session stream. It shall send all later commands to this session. It shall not delete the earlier chat at the agent.
- **Alternative Flow:**
  - The session is gone → the voice client creates a session with a new chat as in REQ-142.
  - The voice client has no open session and no stored session ID → it creates a session as in REQ-142. The session has a new chat. The voice client makes no second chat.
- **Exception Flow:** A command of the session runs. The Agent Broker answers `409` `busy` → the voice client shows a line that tells it. It changes nothing.

---

## User interface

The same views apply to the Discord realization and to a future app on a desktop or a phone.

Principles:

- Each view has one purpose.
- Each action gets feedback: a sound, a reaction, a spoken message or a text.
- A spoken or a typed answer is enough for each action. Do not depend on a screen while the user drives.
- A menu gives numbered actions. A touch, a key or a typed number selects an action. In a submenu, Back (`0`) is the first entry.
- An error tells the reason in one short sentence.

### UI-01 — Conversation

- **Purpose:** Give commands to the agent and get the replies, by voice or by text.
- **Shows:** The replies as text (REQ-050).
- **Actions:**
  - Speak a command → sounds 2 and 3, status cues, spoken reply (REQ-025 to REQ-037).
  - Type a command → reaction, spoken and written reply (REQ-045).
  - Speak while the agent works → the latest status (REQ-037).
- **Feedback:** Sounds 1 to 3 (REQ-029 to REQ-031), the reactions 👍 and ⏳ (REQ-045), spoken messages (REQ-027, REQ-042 to REQ-044).
- **Realization:** The Discord voice channel for speech, and a Discord text channel for typed commands and replies. The text chat of the voice channel is not used (REQ-139). In an app: a conversation screen with a microphone button and a reply list.

### UI-02 — Commands

- **Purpose:** Control and maintain the system.
- **Shows:** The output of the last command, then the numbered list of commands (REQ-055). No status header (REQ-055).
- **Actions:**

  | No. | Command | Requirements |
  | --- | --- | --- |
  | 1 | Status: voice client (uptime, commit, voice connection, state, free memory, model files, log levels) and the current agent (name, container state, agent state, version, session ID, session state) | REQ-057 |
  | 2 | Start agent: starts the current agent through the Agent Broker | REQ-153 |
  | 3 | Stop agent: stops the current agent through the Agent Broker | REQ-153 |
  | 4 | Restart agent: restarts the current agent through the Agent Broker | REQ-153 |
  | 5 | Restart bot | REQ-061 |
  | 6 | Agent: lists the agents; send `[number] [name]` to select one; an unknown name gives an error line | REQ-141 |
  | 7 | Log levels: send `[number] [level]`; one entry for all voice client components, one for all server components of the current agent | REQ-064 |
  | 8 | Edit configuration: send `[number] [value]`; a list is comma-separated; `0` goes back; each entry shows `(now)` or `(restart)` | REQ-065 |
  | 9 | Server configuration of the current agent: send `[number] [value]` | REQ-066 |
  | 10 | New chat: makes a new chat the current chat of the session of the current agent; the earlier chat stays at the agent | REQ-160 |

- **Feedback:** The answer of the command in text. For a changed value: "applies now", or "applies after Restart bot" or "applies at restart" for a value that needs a restart.
- **Realization:** The Discord command channel. In an app: a maintenance screen with a list of actions and a form for each value.

### UI-03 — Log

- **Purpose:** Follow what the system does, for troubleshooting.
- **Shows:** The log lines of the voice client and of the agents, at the levels of their components (REQ-087).
- **Actions:** None. The levels change in UI-02.
- **Feedback:** —
- **Realization:** The Discord log channel. In an app: a log screen with a level filter.

### UI-04 — Command line

- **Purpose:** Test the connection to an agent through the Agent Broker, without Discord and without audio.
- **Shows:** Each event of the session stream as its type and JSON body (REQ-096).
- **Actions:** Type one command on each line (REQ-096).
- **Feedback:** The events of the session stream.
- **Realization:** `run.sh cli` of the voice client. It runs the command-line mode in the container of the voice client.

---

## Default values

| Name | Default | Unit | Configuration key | Meaning |
| --- | --- | --- | --- | --- |
| SUPPORTED_LANGUAGES | `en`, `pl` | — | client `language.supported` | Languages of the system |
| DEFAULT_LANGUAGE | `en` | — | client `language.default` | Language at start |
| ALLOWED_USERS | the owner | Discord user IDs | client `discord.allowed_user_ids` | Users that the voice client accepts; `*` for all |
| SILENCE_TIMEOUT | 2000 | ms | client `segmenter.silence_timeout_ms` | Time without speech, or without audio packets, that ends an utterance |
| MAX_UTTERANCE | 90000 | ms | client `segmenter.max_utterance_ms` | Maximum length of an utterance; a safety limit |
| MIN_UTTERANCE | 250 | ms | client `segmenter.min_utterance_ms` | Minimum speech in an utterance |
| PRE_SPEECH_AUDIO | 300 | ms | — | Audio kept before the first speech |
| POST_SPEECH_AUDIO | 150 | ms | client `segmenter.post_speech_ms` | Audio kept after the last speech |
| TRANSCRIPTION_MODEL | `whisper-turbo-parakeet-combo` | — | client `transcription.model` | Configuration ID or alias of the audio service for each utterance |
| AGREE_BELOW | 1000 | ms | client `transcription.agree_below_ms` | An utterance with less speech goes to the agent only if each model of the audio service gives the same words |
| VOCABULARY_PROMPT | `Claude, Claude Code, Cloud, Cowork, GitHub, GitHub Actions, issue, README, commit, push, force push, pull request, branch, main, merge, rebase, pytest, traceback, fixture, Docker, Python, YAML, JSON, API, SDK.` | — | client `transcription.vocabulary_prompt` | Words that the audio service gets as the prompt of each utterance |
| GUARD_ENABLED | false | — | client `guard.enabled` | Guard on or off |
| GUARD_PHRASE | `do it` | — | client `guard.phrase` | The phrase that must end a spoken command |
| DELIVERY_TIMEOUT | 30 | s | — | Maximum time to deliver a command to the current agent |
| DELIVERY_NOTICE_INTERVAL | 5 | s | — | Interval of the spoken notices while a command waits |
| NARRATION_FIRST | 3 | s | client `feedback.narration_first_s` | Time from the start of the work of the agent to the first automatic status cue |
| NARRATION_INTERVAL | 15 | s | client `feedback.narration_interval_s` | Time from each status cue to the next automatic status cue |
| OUTPUT_GAP (voice) | 1 | s | client `outputs.voice.gap_s` | Shortest pause from the end of a spoken output to the start of the next |
| OUTPUT_GAP (text) | 0 | s | client `outputs.text.gap_s` | Shortest pause from the end of a text in the text channel to the start of the next |
| STATUS_COOLDOWN | 10 | s | client `feedback.status_cooldown_s` | Minimum time between two status cues on demand |
| PREBUFFER | 1000 | ms | — | Speech that is made before the voice client starts to speak a text |
| MULTILINGUAL_METHOD (en) | `split` | — | client `feedback.multilingual.en.method` | Speech of the parts in another language in an English sentence: `split`, `phonemes` or `none` |
| MULTILINGUAL_METHOD (pl) | `phonemes` | — | client `feedback.multilingual.pl.method` | Speech of the parts in another language in a Polish sentence: `split`, `phonemes` or `none` |
| VOICES (en) | `piper_en_us_hfc_male_medium`, `piper_en_us_amy_medium` | — | client `feedback.voices.en` | English voices that exist: names of models |
| VOICES (pl) | `piper_pl_gosia_medium`, `piper_pl_mc_speech_medium` | — | client `feedback.voices.pl` | Polish voices that exist: names of models |
| SENTENCE_VOICES (en) | en `piper_en_us_hfc_male_medium`, pl `piper_pl_mc_speech_medium` | — | client `feedback.multilingual.en.voices` | Voice of each language in an English sentence |
| SENTENCE_VOICES (pl) | pl `piper_pl_gosia_medium`, en `piper_en_us_hfc_male_medium` | — | client `feedback.multilingual.pl.voices` | Voice of each language in a Polish sentence |
| TYPED_MODE | `text` | — | client `discord.typed_mode` | Mode of a typed command |
| DISCORD_MESSAGE_MAX | 2000 | characters | — | Maximum length of one Discord message |
| RESTART_EXIT_CODE | 3 | — | — | Exit code that requests a restart |
| DOWNLOAD_ATTEMPTS | 3 | — | — | Tries of each model file |
| LOG_LEVEL | INFO | — | client `logging.levels.[component]` | Default log level of each voice client component |
| LOG_SEND_INTERVAL | 2 | s | — | Minimum time between two messages in the log channel |
| LOG_BUFFER_LINES | 500 | lines | — | Maximum lines that wait for the log channel |
| COMMIT_SUBJECT_MAX | 80 | characters | — | Maximum length of the commit subject in the start line |
| LOG_FILE_SIZE | 5 | MB | — | Size of a log file before a new file starts |
| LOG_FILE_COUNT | 5 | files | — | Old log files kept |
| HEARTBEAT | 60 | s | client `watchdog.heartbeat_s` | Interval of the health line |
| SESSION_RECORDING | true | — | client `debug.recording.enabled` | Recording of each voice session on or off |
| SESSION_RETENTION | 30 | days | client `debug.recording.retention_days` | Age of a recorded session before it is deleted |
| SESSION_STORAGE_MAX | 500 | MB | client `debug.recording.storage_max_mb` | Maximum size of all recorded sessions |
| VAULT | empty | — | client `credentials.vault` | The name of the vault of voice_code. The local configuration of the host gives it. Empty: the secrets come from the environment |
