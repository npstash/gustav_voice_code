# Software Requirements Specification (SRS) — Voice Code

**SDD template version:** 2

**Requirement format:** Structured

## Terms

- **Administrator:** a user with the administrator flag in the user store.
- **Agent:** a coding agent that the Agent Broker gives by its name.
- **Agent Broker:** the external system that gives the agents by their names, with their sessions, chats, commands and events.
- **Agent chat:** a chat of an agent at the Agent Broker, with its messages, model, effort and workspace.
- **Agent kit:** a git repository with an `AGENTS.md`.
- **Agent session:** a session of an agent at the Agent Broker. It has a stable ID, a client, a user and one current agent chat.
- **App:** the Android app of the project gustav_voice_code_android.
- **Audio service:** the external system that changes the audio of an utterance to text.
- **Broker stream:** the stream of the lifecycle events and the log events of the agents, from the Agent Broker.
- **Command channel:** the Discord text channel for the commands that control and maintain the system.
- **Connection:** only the network link: the app in its LiveKit room, or the bot in the Discord voice channel.
- **Conversation:** the unit that a front end opens in the voice client, for one front end and one user.
- **Conversation entry:** a spoken command, a typed command, a reply or a notice of a conversation. A history entry is a conversation entry in the history store.
- **Current agent:** the agent that a conversation uses.
- **Front end:** a part of the system that connects one type of client to the voice client: discord_bot for Discord, livekit_bot for the app.
- **Guard:** the check that accepts a spoken command only if its text has a match of the guard phrase.
- **Health line:** a log line that shows the state of the connections and of the conversations.
- **History store:** the store of the conversation entries of the conversations.
- **Hold:** a time in which the voice client plays nothing in a conversation, e.g. the time of a phone call.
- **Kit command:** the command that the voice client sends to a new agent chat. It tells the agent to get and to apply the agent kits.
- **Log channel:** the Discord text channel that shows the log.
- **Notice:** a message of the Agent Broker about an agent session that is not a reply to a command, e.g. a failed command or the result of a background task.
- **Owner:** the developer who uses the coding agents and maintains the system.
- **Owner check:** the check that accepts a spoken command only from the speaker identity of the owner.
- **Part:** a piece of the speech of a text that the voice client makes as one unit: a sentence, or a piece of a sentence in another language.
- **Recording:** the stored audio and transcript of one period with a voice connection of a conversation.
- **Room:** the LiveKit room of one user. The app and livekit_bot are its participants.
- **Segmenter:** the helper that finds the start and the end of each utterance in the audio of one speaker.
- **Session stream:** the stream of the events of one agent session, from the Agent Broker.
- **Sound 1:** the sound that the voice client plays when it starts to listen.
- **Sound 2:** the sound that the voice client plays when it accepts an utterance.
- **Speech filter:** a step that changes the text of a reply or a notice for the speech, e.g. it removes the Markdown markup.
- **Spoken text:** the text that the speech filters make from the text of a reply or a notice. The voice client speaks it.
- **Status cue:** the latest status of the work of the agent, spoken while the agent works.
- **Target machine:** the machine that runs the system: one Ubuntu Server machine with Docker. The target host is the same machine.
- **Text channel:** the Discord text channel for the typed commands, the replies and the notices of the conversation.
- **User:** a person or a client program that voice code knows by a user ID.
- **User store:** the store of the users, with the user ID, the password and the administrator flag of each user.
- **Utterance:** the audio of one spoken input of a user, from its first speech to the silence that ends it.
- **Voice client:** the part of the system that does the voice work for each conversation: the component voice_client.

---

## 1. Audio

### 1.1 Languages

#### REQ-001 — Supported languages

- **Basic Flow:** The system shall support the languages in SUPPORTED_LANGUAGES (`en`, `pl`).

#### REQ-005 — Change of language

- **Basic Flow:** The voice client shall not detect or change the language of a command. The agent changes the language of its replies. Example: the language is English, and the user asks in English for Polish replies. The next reply is in Polish.

#### REQ-006 — Models in memory

- **Trigger:** The voice client starts.
- **Basic Flow:** The voice client shall load all its models one time, before a front end opens a conversation: each voice that a sentence language uses (REQ-154), the word frequencies of each language (REQ-154) and the voice activity detection model. It shall keep them in memory and never load a model on demand.

#### REQ-007 — Language of speech

- **Basic Flow:** The voice client shall send no language with a transcription request. The audio service detects the language of each utterance. The voice client shall not use the language of the replies for the transcription.

#### REQ-010 — Language at start

- **Trigger:** A conversation opens.
- **Basic Flow:** The voice client shall set the current language of the conversation to DEFAULT_LANGUAGE (`en`).

### 1.2 Audio input

#### REQ-011 — Join the voice channel

- **Trigger:** An allowed user enters the Discord voice channel.
- **Basic Flow:** discord_bot shall join the voice channel.

#### REQ-012 — Leave the voice channel

- **Trigger:** No user is in the Discord voice channel.
- **Basic Flow:** discord_bot shall leave the voice channel. Other bots do not count as users.

#### REQ-200 — Voice rejoin

- **Pre-condition:** An allowed user is in the Discord voice channel.
- **Trigger:** The voice connection of the bot ends.
- **Basic Flow:** discord_bot shall try to join the voice channel again every VOICE_REJOIN (10 s).

#### REQ-013 — Allowed users

- **Basic Flow:** discord_bot shall accept speech and commands only from the Discord users in ALLOWED_USERS (the owner). The value `*` allows all Discord users. livekit_bot accepts only users that log in (REQ-169).

#### REQ-014 — Recording state

- **Basic Flow:** The voice client shall record speech only in the states Listening and Transcribing of the conversation. At the end of an utterance (REQ-015), the state shall change to Transcribing. The state stays Transcribing while a transcription of an utterance is open. The voice client shall record the speech after the utterance during this time. When it accepts an utterance, it shall discard that speech and stop the recording. The state changes to Working. A dropped utterance (REQ-161) and an input that the guard drops (REQ-021, REQ-025) shall not stop the recording. When no transcription is open after them, the state changes back to Listening, with no sound 1 (REQ-029). It shall not record speech while the agent works on a command. The recording (REQ-155) keeps only this speech.
- **Alternative Flow:** The voice client speaks during Transcribing → the state is Speaking, and the voice client records no speech. A result that comes during the speech is discarded. After the speech, the state is Transcribing while a transcription is open. Else it is Listening.

#### REQ-015 — Utterances

- **Basic Flow:**
  1. The voice client shall keep PRE_SPEECH_AUDIO (300 ms) of audio before the first speech of an utterance.
  2. The voice client shall end the utterance at the first of these events: no speech for SILENCE_TIMEOUT (1500 ms), or a length of MAX_UTTERANCE (90000 ms). Time without audio packets counts as time without speech. The MAX_UTTERANCE (90000 ms) time starts at the first speech after a pause.
  3. The voice client shall cut the audio of the utterance POST_SPEECH_AUDIO (150 ms) after the last speech.
  4. The voice client shall start the next utterance with a new time.
- **Alternative Flow:**
  - The utterance has less than MIN_UTTERANCE (250 ms) of speech → the voice client discards it. Non-speech at the end does not count.
  - The guard discards an input → the voice client starts the next utterance with a new time.

#### REQ-016 — Speech in noise

- **Basic Flow:** The voice client shall find speech with a voice activity detector that ignores steady noise, for example the noise in a moving car. Noise without speech shall not start an utterance and shall not keep an utterance open.

#### REQ-020 — Transcription by the audio service

- **Basic Flow:** The voice client shall get the text of each utterance from the audio service at AUDIO_SERVICE_URL (`http://gustav_audio_service:38445`), on the same machine. It shall send the utterance as WAV, 16 kHz mono, with the model TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`). It shall load no speech recognition model.
- **Alternative Flow:** The audio service answers `429` → the voice client tries again until DELIVERY_TIMEOUT (30 s) ends. It waits the time of the header `Retry-After` before each try.
- **Exception Flow:** The audio service is not reachable or answers with an error → the voice client speaks the message "error" and drops the utterance. The listening ends as for an accepted utterance: the conversation is in Working, and the speech after the utterance is discarded. The voice client plays no sound 2.

#### REQ-022 — Vocabulary

- **Basic Flow:** The voice client shall give the VOCABULARY_PROMPT of all languages together to the audio service as the prompt of each utterance, so that it writes development terms and product names correctly.

#### REQ-023 — Model of an utterance

- **Basic Flow:** The voice client shall send each utterance with the model TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`), as a priority request, with the audio preprocessing of the audio service. It shall not select the model by the length of the utterance.

#### REQ-161 — Made-up text

- **Trigger:** The audio service gives the text of an utterance.
- **Basic Flow:** The voice client shall drop the utterance in each of these cases. Letter case and punctuation do not count.
  1. The text has no words.
  2. One model of TRANSCRIPTION_MODEL gives no words.
  3. The detected language is not in SUPPORTED_LANGUAGES.
  4. A group of up to REPEAT_GROUP_MAX (4) words comes REPEAT_MAX (4) times in a row.
  5. The text holds PROMPT_ECHO_TERMS (3) terms of VOCABULARY_PROMPT in a row, in the order of the prompt, and the models give different words.
  6. The utterance has less than AGREE_BELOW (1300 ms) of speech, and the models give different words.
  7. The utterance has less than AGREE_BELOW (1300 ms) of speech, and the mean speech probability of its speech frames is less than SHORT_SPEECH_MIN (0.78).
  8. The text of a model is a phrase of HALLUCINATION_PHRASES, and the models give different words.
  9. The texts of the models have less than AGREE_MIN_RATIO (0.5) of their words in common. Digits, FILLER_WORDS and NUMBER_WORDS do not count.
- The lists of the cases 8 and 9 are the lists of the language that the audio service detects. They apply to the text of each model. Without a detected language, the lists of the current language of the conversation apply.
- The voice client shall send nothing to the agent for a dropped utterance. It shall speak no message and make no conversation entry. The recording keeps the utterance (REQ-155).
- **Alternative Flow:** The audio service gives the text of only one model → only the cases 1, 3, 4 and 7 apply.

#### REQ-143 — Owner check

- **Pre-condition:** OWNER_IDENTITY (empty) is set and OWNER_FILTER_ENABLED (false) is true.
- **Trigger:** The voice client sends an utterance to the audio service.
- **Basic Flow:**
  1. The voice client shall ask the audio service to identify the speaker (`speakers=identify`). It shall accept the command only if the identity of the speaker in the result is OWNER_IDENTITY (empty).
  2. The voice client shall do the owner check before the guard (REQ-021). It shall not apply the guard to a command that the owner check drops or rejects.
- **Alternative Flow:** OWNER_IDENTITY (empty) is empty, or OWNER_FILTER_ENABLED (false) is false → the voice client does no owner check. It sends no `speakers` field and accepts the command of each speaker.
- **Exception Flow:**
  - The identity is another identity → the voice client drops the command with no spoken message.
  - The result says that the identification is not possible, or the identity is missing → the voice client rejects the command and says so.

#### REQ-145 — Segmenter provider

- **Basic Flow:** The voice client shall find the utterances with the segmenter that SEGMENTER_PROVIDER (`silero`) selects.

#### REQ-021 — Guard phrase

- **Pre-condition:** GUARD_ENABLED (false) is true.
- **Trigger:** A transcription is complete, and the owner check accepts it or is off (REQ-143).
- **Basic Flow:** The voice client shall find a match of the regular expression GUARD_PHRASE (`^gusta(v|w)(?P<command>.*)`) in the transcription. Case, spaces, punctuation and FILLER_WORDS of all languages do not count. If GUARD_PHRASE has the group `command`, the words of this group are the command. Else the voice client shall remove the matched words and send the other words as the command. The default needs "Gustav" or "Gustaw" at the start; the words after it are the command.
- **Exception Flow:** GUARD_PHRASE (`^gusta(v|w)(?P<command>.*)`) has no match in the transcription → the voice client drops the input. It gives no sound, no message and no conversation entry, and listens again. The recording keeps the input (REQ-155).

#### REQ-025 — Send a spoken command

- **Trigger:** The processing of an utterance ends.
- **Basic Flow:** The voice client shall send the command text with the mode `voice`. It goes to the agent session of the current agent of the conversation (REQ-142).
- **Exception Flow:** The text is empty after the guard → the voice client drops the input as REQ-021 says for an input with no match.

#### REQ-027 — Command delivery

- **Basic Flow:** The voice client shall send a command only in the states `idle` and `stopped` of the agent session. In `stopped`, the Agent Broker tries the session again with the command. It shall try again until the current agent accepts the command, for a maximum of DELIVERY_TIMEOUT (30 s). A retry sends the same command with the same ID. The reason of a wait is "unreachable", "busy" or "stopped", from the last state that the voice client knows.
- **Alternative Flow:**
  - The command waits for DELIVERY_NOTICE_INTERVAL (5 s) → the voice client speaks the reason and "please wait, retrying". It does this again after each DELIVERY_NOTICE_INTERVAL (5 s).
  - The Agent Broker answers `503` `agent_unavailable` → the reason is "unreachable". The voice client waits and tries again.
  - The Agent Broker answers `404` → the agent session is gone (REQ-142).
- **Exception Flow:**
  - DELIVERY_TIMEOUT (30 s) ends → the voice client speaks the reason and "command delivery failed".
  - The Agent Broker refuses the command with another error than busy, `503` `agent_unavailable` or `404` → the voice client speaks "refused" and "command delivery failed" at once.

### 1.3 Audio output

#### REQ-029 — Sound at the start of listening

- **Trigger:** The voice client starts to listen.
- **Basic Flow:** The voice client shall play sound 1. It shall start to capture an utterance only after the end of sound 1.

#### REQ-030 — Sound at the end of an utterance

- **Trigger:** The voice client accepts an utterance: the filters of REQ-161 do not drop it.
- **Basic Flow:** The voice client shall play sound 2.
- **Alternative Flow:** The filters drop the utterance → the voice client plays no sound.

#### REQ-032 — Different sounds

- **Basic Flow:** The voice client shall make sounds 1 and 2 different from each other.

#### REQ-033 — Speak replies and notices

- **Trigger:** A reply or a notice comes. A notice can be a background result: the result of work that the agent did after the end of a command, e.g. a background task.
- **Basic Flow:** The voice client shall speak the full reply or notice in the language that the Agent Broker gives. It shall not shorten a reply. This applies also to commands from other clients in the same agent session. The language of a reply or a background result becomes the current language of the conversation.
- **Alternative Flow:**
  - A status cue plays when a reply comes → the voice client speaks the reply after the cue ends.
  - A status cue did not start to play when a reply comes, or a notice that ends the work → the voice client drops the cue. It speaks no status of the ended work any more. An agent can give the first words of its reply as a status: the user must not hear them two times.
  - Another spoken output ended a short time before → the voice client starts the next spoken output no earlier than OUTPUT_GAP (1 s) after the end of the earlier one. This applies to each spoken output: replies, notices, messages, status cues and sounds.
  - The conversation has no voice connection → the voice client speaks nothing and keeps no speech for later. The history keeps the text (REQ-183).
  - A hold of the speech is active → the voice client does not speak the reply or the notice, also not after the hold (REQ-190). The user can replay a history entry (REQ-192).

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
- The language settings give a list of voices for each language (VOICES). Each sentence language has its own voice for each language (SENTENCE_VOICES). The voice of its own language speaks each sentence of that language, also a sentence with no part in another language. With `phonemes`, the voice of another language gives only its pronunciation rules.
- Each voice of SENTENCE_VOICES shall be in VOICES of its language. The voice client shall download or copy each voice of VOICES (REQ-077) and load only the voices of SENTENCE_VOICES.
- The language of the sentence is the language of the output (REQ-033, REQ-037, REQ-044). This applies to each spoken output: replies, notices, status cues and messages.
- A word is in another language only when it is FOREIGN_MARGIN (1.0) more frequent there, and less frequent than OWN_COMMON_MIN (4.5) in the language of the sentence. A code identifier has IDENTIFIER_LANGUAGE (`en`).
- A change of the language settings applies after a restart.

#### REQ-197 — Spoken text of a reply

- **Trigger:** A reply or a notice of an agent comes (REQ-033), or a replay of an entry starts (REQ-192).
- **Basic Flow:** The voice client shall make the spoken text of the reply or the notice with the speech filters of SPEECH_FILTERS (`markdown`, `urls`, `paths`, `hashes`, `parentheses`, `symbols`), in the order of the list, with the language of the reply. It shall speak the spoken text (REQ-033). The text of the entry stays the text that the agent gave: the text channel (REQ-050), the history (REQ-183) and the content items of the app (REQ-176) keep it. The filters:
  - `markdown`: removes the Markdown markup: heading marks, emphasis, list bullets, block quotes, horizontal rules and the marks of a table; a link keeps its text; inline code keeps its content; a fenced code block becomes the phrase CODE_OMITTED (en `code omitted`, pl `kod pominięty`) of the language.
  - `urls`: a URL becomes its host name without `www.`, e.g. `https://github.com/npstash/x` becomes `github.com`.
  - `paths`: a path becomes the name of its file without the extension, or the name of its last folder when it has no file, e.g. `src/app/main.py` becomes `main` and `/etc/nginx/` becomes `nginx`. A word is a path when it starts with `/`, `~/`, `./` or `../`, when it has two or more `/`, or when it has one `/` and ends with a file extension or with that `/`, e.g. `tests/` becomes `tests`. A Windows path with `\` counts in the same way. `and/or` and `read/write` stay. The filter removes a line number and a column number after a path, e.g. `main.py:105`.
  - `hashes`: removes each hash and fingerprint: a run of 7 to 40 hexadecimal characters with at least one digit and one letter, `SHA256:…`, `MD5:…`, and hexadecimal pairs with colons between them. A number and a word like `decade` stay.
  - `parentheses`: removes the text inside `( )` and the brackets.
  - `symbols`: removes the characters that the speech engine reads aloud, e.g. `` ` ~ | < > { } [ ] # * _ \ ^ ``, and cleans the white space and the dangling punctuation that the filters left.
- **Alternative Flow:**
  - SPEECH_FILTERS changes → the change applies to the next reply, with no restart.
  - A filter would leave no text → the voice client applies no more filters and speaks the text before that filter.
  - A replay starts (REQ-192) → the voice client makes the spoken text again from the text of the entry, with the filters of that time.
- **Exception Flow:** SPEECH_FILTERS has a name that is no filter → the configuration is refused (REQ-104).

#### REQ-198 — Times of the spoken words

- **Trigger:** The voice client makes the speech of a reply or a notice (REQ-034), also for a replay (REQ-192).
- **Basic Flow:** The voice client shall give the time of each spoken word: the positions of its first and its last character in the spoken text (REQ-197), without the punctuation at the start and at the end of the word, and its start and its end in milliseconds from the start of the speech of the entry, with the pauses between the sentences. It shall give the words of each sentence to the front end when the sentence is made, before the sentence plays, with the ID of the entry. When the speech ends, it shall store the words of the entry in the history (REQ-183). The times agree with the audio that plays.
- **Alternative Flow:**
  - The voice gives the time of each sound of the speech → the times of the words are measured from them.
  - The voice gives no time → the voice client estimates the times: it splits the length of the speech of the sentence over its words by their character counts.
  - A hold or a stop cuts the speech → the history gets only the words whose speech was made.
  - The conversation has no voice connection, or a hold is active → no speech is made and no words come.

#### REQ-037 — Status cues

- **Pre-condition:** The agent works.
- **Basic Flow:** The voice client shall speak the latest status NARRATION_FIRST (3 s) after the agent starts to work, and then NARRATION_INTERVAL (15 s) after each status cue, in the language that the Agent Broker gives for it. If no status exists after NARRATION_FIRST (3 s), it shall speak the first status when it comes. It shall not speak older statuses. Each status cue starts the NARRATION_INTERVAL (15 s) again. A log event of level ERROR from an agent is a status for the cues of each open conversation of an administrator whose current agent is that agent (REQ-167). The voice client shall read the administrator flag when the event comes. The conversation of discord_bot is a conversation of an administrator. The voice client shall never speak log events of other levels.
- **Alternative Flow:** The user speaks → the voice client speaks the latest status at once, without sound 1, a maximum of one time in STATUS_COOLDOWN (10 s).

#### REQ-042 — Failure messages

- **Basic Flow:** The voice client shall tell the user about each failure with a spoken message.
- **Exception Flow:**
  - The Agent Broker or the session stream of the conversation becomes not reachable → the voice client speaks the message "unreachable" one time in the conversation. If a command is in delivery at that time, the voice client does not speak this message: the notices of REQ-027 give the reason.
  - The agent gives an empty reply → the voice client speaks "empty reply".

#### REQ-044 — Language of the messages

- **Basic Flow:** The voice client shall speak its own messages in the current language of the conversation.

## 2. Text interaction

### 2.1 Typed commands

#### REQ-045 — Typed command

- **Trigger:** An allowed user writes a message in the text channel.
- **Basic Flow:**
  1. The voice client shall send the message as a command to the agent session of the Discord conversation, with the mode TYPED_MODE (`text`). Audio processing does not apply. A change of TYPED_MODE (`text`) applies to the next command.
  2. When the current agent accepts the command, the voice client shall add the reaction 👍 to the message.
- **Alternative Flow:** The agent session is busy → the voice client adds the reaction ⏳ and keeps the command in a queue. It sends the command when the agent session is no longer busy, then removes ⏳. The wait in the queue has no time limit and no spoken notices. Queued commands go out in the order that they came.
- **Exception Flow:** Another reason stops the delivery → the voice client removes ⏳ and delivers as REQ-027 says, with a new DELIVERY_TIMEOUT (30 s). The delivery fails → the voice client adds no reaction.

#### REQ-050 — Reply and notice as text

- **Trigger:** A reply or a notice of the agent session of the Discord conversation comes.
- **Basic Flow:** The voice client shall write the reply or the notice into the text channel. This applies also without discord_bot in the voice channel.
- **Alternative Flow:** The text is longer than DISCORD_MESSAGE_MAX (2000 characters) → the voice client writes it in more than one message.

#### REQ-052 — Spoken commands, replies and notices in the text channel

- **Basic Flow:** The voice client shall write only spoken commands, replies, notices and the reply to the kit command (REQ-194) into the text channel. It shall not write its own messages, status cues or sounds there.
- The voice client shall write each spoken command as text before it sends it to the agent, in a form that differs from a reply. It shall write no line for an utterance that the segmenter drops or that REQ-161 drops.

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
- **Basic Flow:** The voice client shall show the status of the voice client and of the current agent. The agent part shows the current agent of the conversation: its name, container state, agent state and version. It shows also the agent session ID, its state and the current agent chat. See UI-02.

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
- **Basic Flow:** The voice client shall check the type of the value and save it in its configuration file. The change applies at once, or after Restart bot. The menu shows for each entry when a change applies.
- **Exception Flow:** The voice client cannot start with the value, for example a model name that is not in `models` → the voice client refuses the value and keeps the old value.

#### REQ-066 — Server configuration

- **Trigger:** The user sends a parameter number and a value in the server configuration menu.
- **Basic Flow:** The voice client shall send the value to the current agent through the Agent Broker. It shall not write the configuration file of the agent.

#### REQ-068 — Remote control

- **Basic Flow:** The system shall accept remote control only through the command channel, the commands of the app (REQ-167, REQ-178) and the API of the Agent Broker.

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
  1. The voice client shall check each model file that its configuration uses. A model is a Hugging Face repository at a fixed revision (all its files, or the files that the configuration names), or a list of file URLs. A model of the host is a list of file paths on the host.
  2. The voice client shall download each missing or incomplete file to the file `[name].download`.
  3. The voice client shall rename the file to `[name]` when it is complete, and write the marker `[name].done` with the size of the file.
  4. The voice client shall copy each file of a model of the host from its path when the copy is missing or has a different content.
- **Alternative Flow:** The file has the size that the server gives, and the correct SHA-256 when the repository or the configuration gives one → the voice client does not download it again.
- **Exception Flow:**
  - A download stops → the voice client continues the partial file and tries a maximum of DOWNLOAD_ATTEMPTS (3) times.
  - Hugging Face cannot give the file list of a model → the voice client uses the file list that it saved at the last successful listing of the same repository and revision. A file with the size of that list, and with its SHA-256 when the list gives one, is used also without a marker.
  - The server cannot give the size of a file → the voice client uses the local file only if its marker has the size of the file, and the SHA-256 is correct when the configuration gives one. Otherwise the voice client does not start.
  - The voice client cannot read the path of a model file of the host → the voice client uses its completed copy. Without a completed copy, the voice client does not start.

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

- **Basic Flow:** The system shall write a health line at DEBUG every HEARTBEAT (60 s). The voice client line shows the connection to the Agent Broker and the free memory. It shows the voice connection and the state of each conversation. The livekit_bot line shows the connection to the LiveKit server and the number of connections.

### 4.3 Command-line mode

#### REQ-095 — Command-line mode

- **Basic Flow:** The voice client shall have a command-line mode. It loads no Discord library, no LiveKit library, no audio library and no model. It opens its own conversation for DISCORD_USER. In this mode, it shall give no maintenance channels, no configuration changes and no log output.

#### REQ-096 — Commands from standard input

- **Pre-condition:** The voice client is in the command-line mode.
- **Basic Flow:**
  1. The voice client shall read one command from each line of standard input and send it with the mode `text`.
  2. The voice client shall print each event of the session stream as the event type and its JSON body.
  3. The voice client shall wait for the end of the command before it sends the next command.

#### REQ-100 — Live Agent Broker

- **Pre-condition:** The voice client is in the command-line mode.
- **Basic Flow:** The voice client shall connect to a live Agent Broker with its own configuration and credentials. It shall select the agent and the agent session as REQ-140 and REQ-142 say.

### 4.4 Configuration

#### REQ-101 — Default and local values

- **Basic Flow:** The system shall have default values, which come with the code in one file for each component, and one file with the local values of the machine. A local value replaces the default value of the same key. The owner can edit the local file by hand.

#### REQ-102 — Read at start

- **Basic Flow:** The voice client shall read its configuration files only at start. A change of a file by hand applies after a restart.

#### REQ-103 — Changes go to the local file

- **Trigger:** A menu changes a value.
- **Basic Flow:** The system shall write the value only into the local file and keep the comments of that file.

#### REQ-105 — Local values after an update

- **Trigger:** A container starts with new code.
- **Basic Flow:** The system shall keep the local values. A key that is new in the default values gets its default value.
- **Exception Flow:** A local value has a key that the default values do not have → the system does not use the value.

#### REQ-104 — Secrets

- **Basic Flow:** The system shall keep no secrets in the configuration files. The local file of the host gives the vault and the system of each secret. Exception: the file of the user store holds the passwords of the users (REQ-168). The system shall read each secret one time at the start, from the credential store of maya-creds: the credential daemon of the host, the vault, or the environment variable of the secret.
- **Exception Flow:** A secret is missing → the start fails.

#### REQ-199 — No secret in an output

- **Basic Flow:** The system shall not write a secret value into a log, a Discord channel, a room message or the repository. A secret is a token or a password.

### 4.5 Recording

#### REQ-155 — Record each voice connection

- **Pre-condition:** RECORDING_ENABLED (true).
- **Trigger:** A conversation gets a voice connection: discord_bot joins the voice channel, or the app joins its room. The recording ends when the voice connection ends.
- **Basic Flow:** The voice client shall make a recording of the conversation for debugging:
  1. The audio of each utterance that the segmenter gives (REQ-015), and of each utterance that it drops as noise because it has less speech than MIN_UTTERANCE.
  2. A transcript line for each input and each output: spoken and typed commands, inputs that the guard discards, utterances that REQ-161 drops, with the text of each model, utterances that the segmenter drops as noise, replies, notices, status cues and messages. The spoken outputs are kept as text, with their language. A reply and a notice have their spoken text (REQ-197).
  3. A transcript line for the end of the speech of each reply and each notice, with the spoken words and their times (REQ-198).

#### REQ-156 — Recording on and off

- **Basic Flow:** The voice client shall record nothing when RECORDING_ENABLED is false. A change of RECORDING_ENABLED applies at once.

#### REQ-157 — Storage of the recordings

- **Trigger:** The voice client starts, and then each RECORDING_CLEANUP_INTERVAL (24 h).
- **Basic Flow:** The voice client shall delete the recordings that are older than RECORDING_RETENTION (30 days). Then it shall delete the oldest recordings while all recordings together are larger than RECORDING_STORAGE_MAX (500 MB). It shall never delete a current recording of a conversation.
- **Alternative Flow:** A folder of an earlier version is in `sessions/` of the state folder → the voice client deletes it when it is older than RECORDING_RETENTION (30 days). It does not count it for RECORDING_STORAGE_MAX.

#### REQ-158 — Access to the recordings

- **Basic Flow:** The voice client shall keep the recordings on the target host, readable only by the process user. It shall send them to no other system.

## 5. AI agent

### 5.4 Slash commands

#### REQ-138 — Slash commands are typed

- **Basic Flow:** The voice client shall not interpret the text of a command and shall register no Discord commands. Slash commands are typed only.

### 5.5 Agent selection

#### REQ-140 — Default agent

- **Trigger:** A conversation opens.
- **Basic Flow:** The voice client shall use the current agent that the state file holds for the conversation. Without a stored agent, it shall use AGENT (`claude`). AGENT is one default for all conversations.

#### REQ-141 — Change of agent

- **Trigger:** The user selects the command Agent in a conversation (UI-02, REQ-178).
- **Basic Flow:**
  1. The voice client shall list the agents of the Agent Broker.
  2. The user selects an agent by its number and its name. The voice client shall make it the current agent of the conversation. It shall store it in the state file.
  3. The voice client shall take the agent session of the new agent for the conversation (REQ-142).
  4. The voice client shall keep the session client of the old agent until it expects no more events, for a maximum of OLD_SESSION_WAIT (600 s). Then it shall close it.
  5. The current agent of each other conversation shall not change.
- **Exception Flow:** The name is not the name of an agent → the voice client shows an error line and does not change the current agent.

#### REQ-142 — Agent session of the current agent

- **Trigger:** A conversation opens, or its current agent changes.
- **Basic Flow:** The voice client shall use the stored agent session ID of the conversation and its current agent. It shall send all commands of the conversation to this agent session. It shall keep one agent session ID for each agent that the conversation used. Two conversations shall never share an agent session. An agent session has one current agent chat. A change to another agent session of the same agent is out of scope.
- **Alternative Flow:**
  - The conversation has no stored agent session ID for the agent, or the agent session is gone → the voice client creates an agent session. The agent session gets a new agent chat. The agent session is gone when the Agent Broker answers `404` for the session stream or for a command. The agent session gets the client ID CLIENT_ID (`voice_code`) and the user of the conversation. The new agent chat gets the workspace WORKSPACE (`voice_code_workspace`) and the model AGENT_MODEL (`default`). With `default`, the voice client sends the default model of the agent. The voice client stores the new agent session ID for the conversation and the agent. After a `404` for a command, the voice client drops that command and says so. It does not send the command to the new agent session.
  - The new agent chat uses the default value of WORKSPACE (`voice_code_workspace`) → the voice client sends `force`. For another value, it does not send `force`.
  - The session stream gives a new current agent chat, e.g. after `/clear` of the agent → the voice client uses the new agent chat. It gives no output.
  - The stored agent session belongs to another user than the user of the conversation → the voice client treats it as gone. It deletes that agent session at the agent; its agent chat stays there. It creates a new agent session for the user of the conversation, as above.
- **Exception Flow:**
  - The user of the conversation is not a user ID of the Agent Broker → the conversation does not open.
  - DISCORD_USER is empty, or it is not a user ID of the Agent Broker → the start of discord_bot fails.

#### REQ-159 — Instructions of an agent session

- **Trigger:** The voice client creates an agent session, or opens a stored agent session.
- **Basic Flow:** The voice client shall give the agent its instructions for the agent session: the text SYSTEM_PROMPT.
- **Alternative Flow:** The agent session is a stored agent session → the voice client sends the instructions as a setting of the agent session. The agent applies them only when they differ from the instructions of the agent session.
- **Exception Flow:** The agent or the Agent Broker refuses the setting → the voice client uses the agent session.

#### REQ-194 — Kit command of a new agent chat

- **Trigger:** The agent session of a conversation gets a new agent chat: the voice client creates the agent session, the user selects the command New chat (REQ-160), or the agent makes a new agent chat, e.g. after `/clear`.
- **Pre-condition:** AGENT_KITS and KIT_COMMAND are not empty.
- **Basic Flow:**
  1. The voice client shall send the kit command to the agent as a command of the new agent chat, with the mode `text`. It shall send it before each later command of the conversation.
  2. The kit command shall be the text KIT_COMMAND. The voice client shall put the list of the agent kits of AGENT_KITS in place of `{kits}`: one line `- <name>: <URL>` for each kit. An agent kit is a git repository with an `AGENTS.md`. The default text holds the steps for each agent kit. The steps tell the agent to use a copy of the kit that the workspace holds, else to clone the kit into `.agent_kits/<name>` of the workspace, and then to read its `AGENTS.md` and to apply its rules. If the kit has a `setup.sh`, the steps tell the agent to run it with `skills --workspace` and the workspace folder, so that the skills of the kit are in the workspace at the next session.
  3. The voice client shall write the reply to the kit command to the text channel. It shall not speak it.
  4. The voice client shall send the kit command to each agent chat one time.
- **Alternative Flow:** The agent works on a command → the kit command waits until the agent is idle.
- **Exception Flow:** The kit command does not go to the agent, or the agent reports a failure of the command → the voice client uses the agent chat. It does not send the kit command again.

#### REQ-160 — New chat

- **Trigger:** The user selects the command New chat in a conversation (UI-02, REQ-178).
- **Basic Flow:** The voice client shall make a new agent chat the current agent chat. This changes the agent session of the current agent of the conversation. The new agent chat gets the workspace and the model as in REQ-142. The voice client shall keep the agent session, its ID and its session stream. It shall send all later commands of the conversation to this agent session. It shall not delete the earlier agent chat at the agent.
- **Alternative Flow:**
  - The agent session is gone → the voice client creates an agent session with a new agent chat as in REQ-142.
  - The conversation has no open agent session and no stored agent session ID → the voice client creates an agent session as in REQ-142. The agent session has a new agent chat. The voice client makes no second agent chat.
- **Exception Flow:** A command of the agent session runs. The Agent Broker answers `409` `busy` → the voice client shows a line that tells it. It changes nothing.

#### REQ-188 — List of the agent chats

- **Trigger:** The user selects the command Chats in a conversation (UI-02, REQ-178).
- **Basic Flow:** The voice client shall list the agent chats of the user at the current agent of the conversation. The last changed comes first. It shall show at most CHAT_LIST_MAX (20) agent chats. Each line shows a number, the title, the workspace and the time of the last change. A mark shows the current agent chat of the conversation.
- **Exception Flow:** The Agent Broker answers with an error → the voice client shows a line with the error.

#### REQ-189 — Switch of the agent chat

- **Trigger:** The user selects an agent chat of the list (REQ-188).
- **Basic Flow:** The voice client shall make the selected agent chat the current agent chat of the conversation. It shall keep the agent session, its ID and its session stream. The next command of the conversation goes to the selected agent chat.
- **Alternative Flow:** The selected agent chat is the current agent chat → the voice client changes nothing and shows a line that tells it.
- **Exception Flow:**
  - A command of the agent session runs. The Agent Broker answers `409` `busy` → the voice client shows a line that tells it. It changes nothing.
  - The selected agent chat is the current agent chat of another agent session (`409` `chat_in_use`) → the voice client shows a line. The line tells that another conversation or client uses it. It changes nothing.
  - The selected agent chat is gone (`404`) → the voice client shows a line that tells it. It changes nothing.

#### REQ-196 — Deletion of an agent chat

- **Trigger:** The user selects the command Delete chat in a conversation (UI-02, REQ-178).
- **Basic Flow:**
  1. The voice client shall list the agent chats as in REQ-188.
  2. The user selects an agent chat. The voice client shall ask for a confirmation.
  3. The user confirms. The voice client shall delete the agent chat at the agent.
- **Alternative Flow:**
  - The selected agent chat is the current agent chat → before the deletion, the voice client shall make a new agent chat the current agent chat as in REQ-160. It shall show the new agent chat.
  - The user goes back → the voice client changes nothing.
- **Exception Flow:**
  - A command of the agent session runs. The Agent Broker answers `409` `busy` → the voice client shows a line that tells it. The agent chat stays. The user can confirm again.
  - Another agent session has the agent chat (`409` `chat_in_use`) → the voice client shows a line. The line tells that another conversation or client uses it. The agent chat stays.
  - The agent chat is gone (`404`) → the voice client shows a line that tells it.

## 6. Conversations and front ends

### 6.1 Conversations

#### REQ-162 — Several conversations

- **Basic Flow:** The voice client shall serve several conversations at the same time. Each conversation shall have its own state (Listening, Transcribing, Working or Speaking), command queue, outputs, current language, current agent, agent sessions, history and recordings. The voice client shall give a command and its outputs only to the conversation that received the command. It shall mirror nothing between conversations.

#### REQ-163 — Open a conversation

- **Trigger:** A front end opens a conversation for itself and a user.
- **Basic Flow:** The voice client shall give the conversation of this front end and this user. The same front end and the same user shall always get the same conversation. The conversation shall stay when its connection ends. The voice client shall keep the current agent and the agent session IDs of the conversation in the state file.
- **Alternative Flow:** Two front ends open a conversation for the same user → the voice client gives two conversations. Both run at the same time.

#### REQ-164 — Options of a conversation

- **Basic Flow:** The voice client shall give each front end the same operations. A front end shall give the options of a conversation: the history store on or off (REQ-183), and for each connection a hold of the speech (REQ-190). A front end can replay an entry of the history store (REQ-192).

#### REQ-165 — The Discord conversation

- **Basic Flow:** discord_bot shall open one conversation for DISCORD_USER at its start. It shall give this conversation the speech and the commands of each user in ALLOWED_USERS (the owner). The conversation has no history store.

#### REQ-166 — Front ends of the process

- **Trigger:** The process starts.
- **Basic Flow:** The process shall load the models one time (REQ-006). It shall start each front end that the configuration turns on: discord_bot with DISCORD_ENABLED (true), livekit_bot with LIVEKIT_ENABLED (false). Both front ends shall run at the same time.
- **Exception Flow:** No front end is on → the start fails.

#### REQ-167 — Global commands

- **Basic Flow:** The voice client shall apply these commands to the process or to an agent, for all conversations: Restart bot, Start agent, Stop agent, Restart agent, Log levels, Edit configuration and Server configuration. The process has one log for all conversations.
- **Alternative Flow:** The user of a conversation of livekit_bot is not an administrator → the command list has no global command.
- livekit_bot sends no log line as a log line to the app, also not to an administrator: the app has no log view.
- One log line can go to the app as a status: an ERROR log line of the current agent is a status of the conversation of an administrator (REQ-037). Thus the latest status in the state of such a conversation (REQ-176) can be the text of that line. No other log line of an agent and no log line of the voice client goes to the app.
- A conversation of a user that is not an administrator never gets a log line, also not as a status: the line names no agent session and can hold data of another user.

#### REQ-190 — Hold of the speech

- **Trigger:** A front end starts a hold of the speech of a connection, e.g. for the time of a phone call.
- **Basic Flow:** While the hold is active, the voice client shall play nothing in this conversation. It shall stop the spoken output that plays at the start of the hold. It shall drop each output that waits for the speech or comes during the hold. It shall not speak a dropped output after the hold. It shall give each output to the other output channels at once: the text of an entry does not wait for the hold. The state of the conversation shall be Listening or Working, never Speaking.
- **Alternative Flow:**
  - A replay plays or waits (REQ-192) → the start of the hold ends it.
  - The connection ends during the hold → the hold ends.
  - The front end gives the value that the hold has → nothing changes.
- A hold changes nothing in another conversation. The voice client gives no part of a dropped output to the speech worker. The worker can finish the part that it makes when the hold starts. The conversation takes spoken and typed commands during a hold.

#### REQ-192 — Replay of a history entry

- **Pre-condition:** The history store of the conversation is on (REQ-183).
- **Trigger:** A front end starts the replay of a history entry with the ID of the entry.
- **Basic Flow:** The voice client shall speak the text of the entry again, in the language of the entry. It shall make the speech again from the history store. The replay takes its turn after the outputs before it, with OUTPUT_GAP (1 s), as each spoken output does. An output that comes later waits for the replay. The replay shall make no new conversation entry and shall not change the current language. While the replay plays or waits, the state of the conversation shall be Speaking.
- **Alternative Flow:**
  - The front end stops the replay → the speech stops at once. A replay that waits does not start.
  - The front end starts the replay of another entry → the earlier replay ends.
  - The front end starts the same replay again while it plays or waits → nothing changes.
  - The connection ends → the replay ends.
- **Exception Flow:**
  - The history of the conversation has no text with this ID → the voice client refuses the replay.
  - A hold is active (REQ-190), or the conversation has no voice connection → the voice client refuses the replay.

### 6.2 Users and login

#### REQ-168 — Users

- **Basic Flow:** The voice client shall know its users from a user store. USER_STORE_PROVIDER (`file`) selects the provider of the user store. A user has a user ID, a password and an administrator flag. A user ID has 1 to 32 characters of `a-z`, `0-9`, `_` and `-`. The provider `file` reads the file USERS_FILE (`users.yaml`) of the configuration folder. The passwords are plain text in this file.
- **Alternative Flow:**
  - The file changed since the last read → the next login reads the new content.
  - The administrator flag of a connected user changed → the change applies to the next command of the user.
  - A connected user is not in the file any more → livekit_bot ends its connection.
- **Exception Flow:** The file is missing or not valid → livekit_bot refuses each login. discord_bot does not use the user store.

#### REQ-169 — Login

- **Trigger:** The app sends a login with a user ID and a password to the login endpoint of livekit_bot.
- **Basic Flow:**
  1. livekit_bot shall check the user ID and the password with the user store.
  2. livekit_bot shall join the room of the user (REQ-171), if it is not in the room.
  3. livekit_bot shall answer with the address of the LiveKit server, the name of the room and a token.
- The token allows only the room of the user, with the user ID as identity: publish audio, publish data, subscribe and set its own participant attributes. A join with it is possible during TOKEN_TTL (60 s).
- **Exception Flow:**
  - The user ID is not known, or the password is wrong → livekit_bot gives one answer for both: the login failed.
  - The limit of failed logins refuses the login (REQ-170) → the answer tells the block and the time until its end.
  - livekit_bot has no connection to the LiveKit server, or it cannot join the room → the answer tells that the service is not available.

#### REQ-170 — Limit of failed logins

- **Trigger:** A login fails.
- **Basic Flow:** livekit_bot shall count the failed logins of each network address and of each user ID, also of an unknown user ID.
  1. Block of an address: after LOGIN_ATTEMPTS_MAX (5) failed logins from one address in LOGIN_WINDOW (30 min), livekit_bot shall refuse each login from that address for LOGIN_BLOCK (30 min). This applies to each user ID, also to a login with the right password.
  2. Limit of a user ID: after LOGIN_USER_ATTEMPTS_MAX (20) failed logins of one user ID from all addresses in LOGIN_WINDOW (30 min), livekit_bot shall refuse the logins of that user ID for LOGIN_BLOCK (30 min). It shall still check a login from a known address of the user ID.
  3. A known address of a user ID is an address from which a login of that user ID succeeded since the start of the process. livekit_bot shall keep the last LOGIN_KNOWN_ADDRESSES_MAX (20) known addresses of each user ID.
  4. livekit_bot shall not check a refused login and shall not count it. A refused login does not extend a block or a limit.
  5. A login that succeeds changes no count.
  6. The answers shall not show if a user ID exists.
- The address of a login is the sender of the connection. If the sender is in LOGIN_TRUSTED_PROXIES (empty), the address is the last address of the header `X-Forwarded-For` that is not in LOGIN_TRUSTED_PROXIES. A sender that is not in LOGIN_TRUSTED_PROXIES and sends no such header is the client. The addresses of one IPv6 network with a prefix of 64 bits count as one address.
- A log line shall hold the address of a client only at the start of a block of that address. No log line shall hold a user ID that the user store does not have.
- **Exception Flow:** The address of the client is not known: a sender that is not in LOGIN_TRUSTED_PROXIES sends the header, or the header of a sender in LOGIN_TRUSTED_PROXIES is missing or gives no address of a client → the block and the count of an address do not apply to this login. The limit of the user ID applies, and the login makes no known address. livekit_bot logs a WARNING with the cause, the configuration key and the address of the sender.
- Remaining risk:
  - One address gets at most LOGIN_ATTEMPTS_MAX (5) password checks in each LOGIN_BLOCK (30 min), for all user IDs together: 240 in a day.
  - Many addresses together get at most LOGIN_USER_ATTEMPTS_MAX (20) password checks of one user ID in each LOGIN_BLOCK (30 min): 960 in a day. Only a known address of the user ID gets more.
  - A person with 4 or more addresses can keep a user ID limited. Then the user cannot log in from a new address, e.g. after a change of the address in a mobile network. A connection that exists continues.
  - The clients of one shared address, e.g. behind a NAT or a VPN, share its count: one of them can block the address for the others.
  - The limit of a user ID does not hold a person at a known address of that user ID; the block of the address holds. There, the answer to a wrong password during a limit shows that the user ID exists.
  - A restart of the process clears each count, block, limit and known address.
  - A sender in LOGIN_TRUSTED_PROXIES can give each address in the header.
  - Behind a proxy that is not in LOGIN_TRUSTED_PROXIES, no address is blocked: only the limit of each user ID holds.
  - A program that reaches an address of LOGIN_LISTEN directly, and sends the header, gets no block of its address. LOGIN_LISTEN is not reachable from the internet.
  - The owner of a large IPv6 network has many addresses. Only the limit of the user ID holds such a person.

### 6.3 Front end of the app

#### REQ-171 — Room of each user

- **Basic Flow:** Each user shall have one LiveKit room. The app joins it with the user ID as identity. livekit_bot shall stay in the room of each user that has a connection.
- **Alternative Flow:** The app left the room, or a login gave no join → livekit_bot leaves the room ROOM_KEEP (60 s) later. It stays when a connection of the user comes back.

#### REQ-172 — Replace an earlier connection

- **Trigger:** The app of a user joins the room. An earlier connection of the same user is in the room.
- **Basic Flow:** The earlier connection shall end. The LiveKit server ends it because the identity is the same. The new connection gets the conversation of the user. A command that runs shall continue. Each output after the change goes to the new connection.

#### REQ-173 — Audio from the app

- **Basic Flow:** livekit_bot shall give the audio track of the app to the segmenter of the user, as 16 kHz mono. The user ID is the speaker. livekit_bot shall end the utterances as REQ-015 says. Time without audio frames counts as time without speech.
- **Alternative Flow:** The user speaks while the agent works → the voice client speaks the latest status (REQ-037).

#### REQ-174 — Audio to the app

- **Basic Flow:** livekit_bot shall play the speech and the sounds of the conversation as one audio track in the room. It shall report the end of the playback of each output to the conversation, as discord_bot does.

#### REQ-175 — Mute

- **Trigger:** The app mutes or unmutes its audio track.
- **Basic Flow:** While the track is muted, livekit_bot shall give no audio to the conversation. An open utterance ends as REQ-015 says. The connection and the conversation shall stay. The state of the conversation (REQ-176) shows the mute.

#### REQ-176 — Content to the app

- **Basic Flow:** livekit_bot shall send these items of the conversation to the app through the room, in their order:
  - each conversation entry: a spoken command, a typed command, a reply and a notice; a reply and a notice with their spoken text (REQ-197);
  - the times of the spoken words of each sentence of a reply or a notice, before the sentence plays (REQ-198);
  - each change of the state: Listening, Transcribing, Working or Speaking, the mute, the hold of the speech (REQ-191), the entry of the replay (REQ-193), the current agent and its state, the current agent chat and the latest status;
  - the output of each command of the conversation (REQ-178).
- **Alternative Flow:** The conversation has no connection → livekit_bot sends nothing and keeps nothing. The history keeps the conversation entries (REQ-183).

#### REQ-177 — Typed command from the app

- **Trigger:** The app sends a typed command.
- **Basic Flow:** The voice client shall send the text to the agent session of the conversation with the mode `text` (REQ-045). It shall tell the app each result of the delivery: waits, accepted or failed. The typed command is a conversation entry (REQ-176).
- **Alternative Flow:** The agent session is busy → the command waits in the queue, as REQ-045 says. The app gets the result "waits".

#### REQ-178 — Commands of each front end

- **Basic Flow:** The voice client shall give each front end the same list of commands for a conversation, with their parameters (UI-02). A front end shows the list and runs a command with the values of its parameters. The output of a command goes only to the conversation that ran it. In the app, the output starts empty at each connect.

#### REQ-191 — Hold from the app

- **Trigger:** The app sets or clears its hold of the speech, e.g. at the start and at the end of a phone call.
- **Basic Flow:** livekit_bot shall start or end the hold of the conversation of the user (REQ-190). The state of the conversation (REQ-176) shall show the hold. livekit_bot shall apply the hold of the app at each Hello and at each change after it. The end of the connection ends the hold.
- **Alternative Flow:** The app sets the hold before Hello → the hold starts at Hello.
- During a hold, no output waits for the room. Thus the time limits of the audio end no output and no connection because of the hold.

#### REQ-195 — Guard from the app

- **Trigger:** The app sets or clears its guard values: the guard on or off, and the guard phrase.
- **Basic Flow:** livekit_bot shall give the guard values of the app to the conversation of the user. A value of the app shall replace GUARD_ENABLED (false) or GUARD_PHRASE (`^gusta(v|w)(?P<command>.*)`) for this connection, from the next utterance. livekit_bot shall apply the values at each Hello and at each change after it.
- **Alternative Flow:**
  - The app gives no value → the configuration of the service applies.
  - The end of the connection → the configuration of the service applies until the next Hello.
- **Exception Flow:** The guard phrase of the app is not a valid regular expression → GUARD_PHRASE (`^gusta(v|w)(?P<command>.*)`) of the configuration applies.
- The guard values of the app do not change the configuration and the other conversations.

#### REQ-193 — Replay from the app

- **Trigger:** The app tells livekit_bot to start or to stop the replay of a conversation entry, with the ID of the entry.
- **Basic Flow:** livekit_bot shall start or stop the replay in the conversation of the user (REQ-192). The state of the conversation (REQ-176) shall show the ID of the entry while its replay plays or waits. Each Hello and each end of the connection ends the replay.
- **Exception Flow:** The app sends the call before Hello, or the voice client refuses the replay → livekit_bot refuses the call.

### 6.4 History

#### REQ-183 — History store

- **Pre-condition:** The history store of the conversation is on. livekit_bot turns it on. discord_bot does not.
- **Basic Flow:** The voice client shall store each conversation entry of the conversation when it occurs, also without a connection: spoken and typed commands, replies and notices. An entry keeps the original text: the text that the agent gave, and for a spoken command also the text of the transcription before the guard. An entry of a reply or a notice also keeps its spoken text (REQ-197), and the times of its spoken words when its speech ended (REQ-198).
- **Exception Flow:** The store fails → the command continues.

#### REQ-184 — History at the connect

- **Trigger:** The app connects.
- **Basic Flow:** livekit_bot shall send the last HISTORY_LOAD (50) entries of the history of the conversation, the oldest first, each with its spoken text and the times of its spoken words (REQ-198) when the history has them. They come before each new entry. Each entry shall come one time.

#### REQ-185 — Retention of the history

- **Trigger:** The voice client starts, and then each HISTORY_CLEANUP_INTERVAL (24 h).
- **Basic Flow:** The voice client shall delete the history entries that are older than HISTORY_RETENTION (30 days).

### 6.5 Connection to the LiveKit server

#### REQ-187 — Reconnect to the LiveKit server

- **Trigger:** The connection of livekit_bot to the LiveKit server, or to a room, ends without a request.
- **Basic Flow:** livekit_bot shall connect again every LIVEKIT_REJOIN (5 s), with no limit. It shall join again each room of its list: the rooms that it must be in (REQ-171). It shall attach the audio streams again. The conversations and their agent sessions shall stay.
- **Alternative Flow:**
  - A login comes while livekit_bot has no connection to the LiveKit server → the login answer tells that the service is not available (REQ-169).
  - ROOM_KEEP (60 s) ends during the outage → livekit_bot removes the room from its list. It joins the room again at the next login.

---

## User interface

The same views apply to the Discord realization and to the Android app. The SRS of the project gustav_voice_code_android describes the views of the app. livekit_bot gives them their content (REQ-169 to REQ-187).

Principles:

- Each view has one purpose.
- Each action gets feedback: a sound, a reaction, a spoken message or a text.
- A spoken or a typed answer is enough for each action. Do not depend on a screen while the user drives.
- A menu gives numbered actions. A touch, a key or a typed number selects an action. In a submenu, Back (`0`) is the first entry.
- An error tells the reason in one short sentence.

### UI-01 — Conversation

- **Purpose:** Give commands to the agent and get the replies, by voice or by text.
- **Shows:** The replies as text (REQ-050). In the app: the conversation entries, the state and the history (REQ-176, REQ-184).
- **Actions:**
  - Speak a command → sounds 2 and 3, status cues, spoken reply (REQ-025 to REQ-037).
  - Type a command → reaction, spoken and written reply (REQ-045). In the app: the result of the delivery (REQ-177).
  - In the app: mute the microphone (REQ-175).
  - In the app: hold the speech during a phone call; the app does this itself (REQ-191).
  - In the app: replay a conversation entry, and stop the replay (REQ-193).
  - Speak while the agent works → the latest status (REQ-037).
- **Feedback:** Sounds 1 and 2 (REQ-029, REQ-030), the reactions 👍 and ⏳ (REQ-045), spoken messages (REQ-027, REQ-042 to REQ-044).
- **Realization:** The Discord voice channel for speech, and a Discord text channel for typed commands and replies. The text chat of the voice channel is not used (REQ-139). In the app: the view Conversation, with the audio through the LiveKit room (REQ-173, REQ-174).

### UI-02 — Commands

- **Purpose:** Control and maintain the system.
- **Shows:** The output of the last command, then the numbered list of commands (REQ-055). No status header (REQ-055). Each front end gets the same list (REQ-178). A conversation of a user that is not an administrator has only the commands 1, 6, 10, 11 and 12 (REQ-167).
- **Actions:**

  | No. | Command | Requirements |
  | --- | --- | --- |
  | 1 | Status: voice client (uptime, commit, voice connection, state, free memory, model files, log levels) and the current agent of the conversation (name, container state, agent state, version, agent session ID, state of the agent session, current agent chat) | REQ-057 |
  | 2 | Start agent: starts the current agent through the Agent Broker | REQ-153 |
  | 3 | Stop agent: stops the current agent through the Agent Broker | REQ-153 |
  | 4 | Restart agent: restarts the current agent through the Agent Broker | REQ-153 |
  | 5 | Restart bot | REQ-061 |
  | 6 | Agent: lists the agents; send `[number] [name]` to select the current agent of the conversation; an unknown name gives an error line | REQ-141 |
  | 7 | Log levels: send `[number] [level]`; one entry for all voice client components, one for all server components of the current agent | REQ-064 |
  | 8 | Edit configuration: send `[number] [value]`; a list is comma-separated; `0` goes back; each entry shows `(now)` or `(restart)` | REQ-065 |
  | 9 | Server configuration of the current agent: send `[number] [value]` | REQ-066 |
  | 10 | New chat: makes a new agent chat the current agent chat of the agent session of the current agent; the earlier agent chat stays at the agent | REQ-160 |
  | 11 | Chats: lists the agent chats of the user at the current agent; send `[number]` to make one the current agent chat | REQ-188, REQ-189 |
  | 12 | Delete chat: lists the agent chats of the user at the current agent; send `[number]`, then `1` to confirm the deletion; a new agent chat replaces a deleted current agent chat | REQ-196 |

- **Feedback:** The answer of the command in text. For a changed value: "applies now", or "applies after Restart bot" or "applies at restart" for a value that needs a restart.
- **Realization:** The Discord command channel. In the app: the view Commands, with a button for each command and a form for each parameter.

### UI-03 — Log

- **Purpose:** Follow what the system does, for troubleshooting.
- **Shows:** The log lines of the voice client and of the agents, at the levels of their components (REQ-087). The app gets no log lines; only an ERROR line of the current agent can be the latest status of an administrator (REQ-167).
- **Actions:** None. The levels change in UI-02.
- **Feedback:** —
- **Realization:** The Discord log channel.

### UI-04 — Command line

- **Purpose:** Test the connection to an agent through the Agent Broker, without Discord and without audio.
- **Shows:** Each event of the session stream as its type and JSON body (REQ-096).
- **Actions:** Type one command on each line (REQ-096).
- **Feedback:** The events of the session stream.
- **Realization:** `run.sh cli` of the component process. It runs the command-line mode in a container of the system.

---

## Story map

| Story | Requirements |
| --- | --- |
| S-01 | REQ-001, REQ-005, REQ-006, REQ-007, REQ-010, REQ-011, REQ-012, REQ-013, REQ-014, REQ-015, REQ-016, REQ-020, REQ-021, REQ-022, REQ-023, REQ-025, REQ-027, REQ-029, REQ-030, REQ-032, REQ-033, REQ-034, REQ-037, REQ-042, REQ-044, REQ-045, REQ-050, REQ-052, REQ-053, REQ-138, REQ-139, REQ-140, REQ-141, REQ-142, REQ-143, REQ-145, REQ-154, REQ-159, REQ-160, REQ-161, REQ-188, REQ-189, REQ-194, REQ-196, REQ-197, REQ-198, REQ-200, UI-01 |
| S-02 | REQ-054, REQ-055, REQ-057, REQ-061, REQ-063, REQ-064, REQ-065, REQ-066, REQ-068, REQ-069, REQ-074, REQ-077, REQ-082, REQ-083, REQ-084, REQ-085, REQ-086, REQ-087, REQ-092, REQ-093, REQ-101, REQ-102, REQ-103, REQ-105, REQ-152, REQ-153, REQ-155, REQ-156, REQ-157, REQ-158, REQ-167, UI-02, UI-03, UI-04 |
| S-03 | REQ-162, REQ-163, REQ-164, REQ-165, REQ-166, REQ-167, REQ-168, REQ-169, REQ-170, REQ-171, REQ-172, REQ-173, REQ-174, REQ-175, REQ-176, REQ-177, REQ-178, REQ-183, REQ-184, REQ-185, REQ-187, REQ-188, REQ-189, REQ-190, REQ-191, REQ-192, REQ-193, REQ-195, REQ-196, REQ-198, UI-01, UI-02 |
| no story | REQ-076, REQ-095, REQ-096, REQ-100, REQ-104, REQ-199 |

---

## Open issues

None.

---

## Default values

| Name | Default | Unit | Configuration key | Meaning |
| --- | --- | --- | --- | --- |
| SUPPORTED_LANGUAGES | `en`, `pl` | — | languages `languages` | Languages of the system |
| DEFAULT_LANGUAGE | `en` | — | languages `default` | Language at start |
| ALLOWED_USERS | the owner | Discord user IDs | client `discord.allowed_user_ids` | Users that the voice client accepts; `*` for all |
| OLD_SESSION_WAIT | 600 | s | — | Maximum time that the old session client stays after a change of agent |
| SILENCE_TIMEOUT | 1500 | ms | client `segmenter.silence_timeout_ms` | Time without speech, or without audio packets, that ends an utterance |
| MAX_UTTERANCE | 90000 | ms | client `segmenter.max_utterance_ms` | Maximum length of an utterance; a safety limit |
| MIN_UTTERANCE | 250 | ms | client `segmenter.min_utterance_ms` | Minimum speech in an utterance |
| PRE_SPEECH_AUDIO | 300 | ms | — | Audio kept before the first speech |
| POST_SPEECH_AUDIO | 150 | ms | client `segmenter.post_speech_ms` | Audio kept after the last speech |
| TRANSCRIPTION_MODEL | `whisper-turbo-parakeet-combo` | — | client `transcription.model` | Configuration ID or alias of the audio service for each utterance |
| AGREE_BELOW | 1300 | ms | client `transcription.agree_below_ms` | An utterance with less speech goes to the agent only if each model of the audio service gives the same words |
| AGREE_MIN_RATIO | 0.5 | — | client `transcription.agree_min_ratio` | Minimum share of common words in the texts of the models |
| HALLUCINATION_PHRASES | en: `thank you`, `thanks`, `thank you for watching`, `thank you very much`, `okay`, `bye`, `you`, `so`, `mm-hmm`; pl: `dziękuję`, `dzięki` | — | languages `hallucinations` | Texts that the models make up from noise, for each language |
| FILLER_WORDS | en: `uh`, `um`, `mm`, `hmm`, `eh`, `ah`; pl: `yyy`, `eee`, `mhm`, `hmm`, `uh`, `um` | — | languages `fillers` | Words without content, for each language. They do not count in the comparison of the models and in the guard. |
| NUMBER_WORDS | en: `zero` to `thousand`; pl: `zero` to `milion` | — | languages `numbers` | Number words, for each language; one model writes digits, the other words |
| SHORT_SPEECH_MIN | 0.78 | — | client `transcription.short_speech_min` | Minimum mean speech probability of the speech frames of an utterance with less speech than AGREE_BELOW |
| REPEAT_MAX | 4 | — | client `transcription.repeat_max` | Count of a word group in a row that makes a text made up |
| REPEAT_GROUP_MAX | 4 | words | client `transcription.repeat_group_max` | Longest word group of the check of REPEAT_MAX |
| PROMPT_ECHO_TERMS | 3 | — | client `transcription.prompt_echo_terms` | Count of the terms of VOCABULARY_PROMPT in a row that makes a text made up |
| VOCABULARY_PROMPT | en: `Claude, Claude Code, Cloud, Cowork, GitHub, GitHub Actions, issue, README, commit, push, force push, pull request, branch, main, merge, rebase, pytest, traceback, fixture, Docker, Python, YAML, JSON, API, SDK.`; pl: empty | — | languages `vocabulary_prompt` | Words that the audio service gets as the prompt of each utterance, for each language |
| GUARD_ENABLED | false | — | client `guard.enabled` | Guard on or off |
| GUARD_PHRASE | `^gusta(v\|w)(?P<command>.*)` | — | client `guard.phrase` | The regular expression of the guard phrase that a spoken command must contain |
| DELIVERY_TIMEOUT | 30 | s | — | Maximum time to deliver a command to the current agent |
| DELIVERY_NOTICE_INTERVAL | 5 | s | — | Interval of the spoken notices while a command waits |
| NARRATION_FIRST | 3 | s | client `feedback.narration_first_s` | Time from the start of the work of the agent to the first automatic status cue |
| NARRATION_INTERVAL | 15 | s | client `feedback.narration_interval_s` | Time from each status cue to the next automatic status cue |
| OUTPUT_GAP (voice) | 1 | s | client `outputs.voice.gap_s` | Shortest pause from the end of a spoken output to the start of the next |
| OUTPUT_GAP (text) | 0 | s | client `outputs.text.gap_s` | Shortest pause from the end of a text in the text channel to the start of the next |
| STATUS_COOLDOWN | 10 | s | client `feedback.status_cooldown_s` | Minimum time between two status cues on demand |
| PREBUFFER | 1000 | ms | — | Speech that is made before the voice client starts to speak a text |
| SPEECH_FILTERS | `markdown`, `urls`, `paths`, `hashes`, `parentheses`, `symbols` | — | client `speech.filters` | The speech filters that make the spoken text of a reply or a notice, in order; a change applies at once |
| CODE_OMITTED | en `code omitted`; pl `kod pominięty` | — | languages `phrases.code_omitted` | The phrase that takes the place of a code block in a spoken text, for each language |
| MULTILINGUAL_METHOD (en) | `phonemes` | — | languages `sentences.en.method` | Speech of the parts in another language in an English sentence: `split`, `phonemes` or `none` |
| MULTILINGUAL_METHOD (pl) | `phonemes` | — | languages `sentences.pl.method` | Speech of the parts in another language in a Polish sentence: `split`, `phonemes` or `none` |
| VOICES (en) | `piper_en_us_hfc_male_medium`, `piper_en_us_amy_medium` | — | languages `voices.en` | English voices that exist: names of models |
| VOICES (pl) | `piper_pl_gosia_medium`, `piper_pl_mc_speech_medium` | — | languages `voices.pl` | Polish voices that exist: names of models |
| SENTENCE_VOICES (en) | en `piper_en_us_hfc_male_medium`, pl `piper_pl_mc_speech_medium` | — | languages `sentences.en.voices` | Voice of each language in an English sentence |
| SENTENCE_VOICES (pl) | pl `piper_pl_mc_speech_medium`, en `piper_en_us_hfc_male_medium` | — | languages `sentences.pl.voices` | Voice of each language in a Polish sentence |
| FOREIGN_MARGIN | 1.0 | Zipf | languages `foreign_margin` | Minimum difference of the word frequency that puts a word into another language |
| OWN_COMMON_MIN | 4.5 | Zipf | languages `own_common_min` | A word with this frequency in the language of the sentence keeps that language |
| IDENTIFIER_LANGUAGE | `en` | — | languages `identifier_language` | Language of a code identifier in a sentence |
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
| VOICE_REJOIN | 10 | s | client `watchdog.voice_rejoin_s` | Interval of the voice rejoin tries |
| RECORDING_ENABLED | true | — | client `debug.recording.enabled` | Recording of each voice connection on or off |
| RECORDING_RETENTION | 30 | days | client `debug.recording.retention_days` | Age of a recording before it is deleted |
| RECORDING_STORAGE_MAX | 500 | MB | client `debug.recording.storage_max_mb` | Maximum size of all recordings |
| DISCORD_ENABLED | true | — | process `frontends.discord` | discord_bot on or off |
| LIVEKIT_ENABLED | false | — | process `frontends.livekit` | livekit_bot on or off |
| CHAT_LIST_MAX | 20 | agent chats | client `agents.chat_list_max` | Maximum agent chats in the list of the command Chats |
| USER_STORE_PROVIDER | `file` | — | livekit_bot `users.provider` | Provider of the user store |
| USERS_FILE | `users.yaml` | — | livekit_bot `users.file` | The file of the provider `file`, in the configuration folder |
| TOKEN_TTL | 60 | s | livekit_bot `livekit.token_ttl_s` | Time in which a join with a new token is possible |
| LOGIN_ATTEMPTS_MAX | 5 | logins | livekit_bot `login.attempts_max` | Failed logins from one address in LOGIN_WINDOW that start a block of the address |
| LOGIN_USER_ATTEMPTS_MAX | 20 | logins | livekit_bot `login.user_attempts_max` | Failed logins of one user ID from all addresses in LOGIN_WINDOW that start a limit of the user ID |
| LOGIN_WINDOW | 30 | min | — | Time in which the failed logins count |
| LOGIN_BLOCK | 30 | min | livekit_bot `login.block_min` | Time of a block of an address and of a limit of a user ID |
| LOGIN_KNOWN_ADDRESSES_MAX | 20 | addresses | — | Maximum known addresses of one user ID |
| LOGIN_TRUSTED_PROXIES | empty | — | livekit_bot `login.trusted_proxies` | Addresses or networks of the proxies whose header `X-Forwarded-For` gives the address of a login; a list. The local configuration of a host with a proxy gives it |
| ROOM_KEEP | 60 | s | livekit_bot `livekit.room_keep_s` | Time that livekit_bot stays in a room with no connection of the user |
| HISTORY_LOAD | 50 | entries | client `history.load` | History entries that the app gets at each connect |
| HISTORY_RETENTION | 30 | days | client `history.retention_days` | Age of a history entry before it is deleted |
| HISTORY_CLEANUP_INTERVAL | 24 | h | — | Interval of the deletion of old history entries |
| LIVEKIT_REJOIN | 5 | s | livekit_bot `livekit.rejoin_s` | Interval of the tries of livekit_bot to connect again to the LiveKit server |
| VAULT | empty | — | client `credentials.vault` | The name of the vault of voice_code. The local configuration of the host gives it. Empty: the secrets come from the environment |
| SEGMENTER_PROVIDER | `silero` | — | client; the implementation selects it | Segmenter provider |
| AUDIO_SERVICE_URL | `http://gustav_audio_service:38445` | — | client `transcription.service_url` | Address of the audio service |
| OWNER_IDENTITY | empty | — | client; the implementation selects it | Speaker identity of the owner in the results of the audio service; empty means no check |
| OWNER_FILTER_ENABLED | false | — | client; the implementation selects it | Owner check on or off; on needs OWNER_IDENTITY too |
| AGENT | `claude` | — | client `agents.default` | Default agent |
| CLIENT_ID | `voice_code` | — | client `server.client_id` | Client ID at the Agent Broker |
| DISCORD_USER | empty | — | client `discord.user` | The user of the Discord front end at the Agent Broker: a user ID of the Agent Broker. The local configuration of the host gives it. Empty stops the start |
| WORKSPACE | `voice_code_workspace` | — | client `agents.workspace`; for one agent `agents.workspaces` | Workspace of a new chat, for each agent |
| AGENT_MODEL | `default` | — | client `agents.model`; for one agent `agents.models` | Model of a new chat, for each agent; `default` means the DEFAULT_MODEL of the agent |
| SYSTEM_PROMPT | `Commands marked [Voice mode] were spoken and transcribed by speech recognition. They can contain recognition errors. The reply will be spoken.` | — | client `agents.system_prompt` | Fixed part of the instructions of a session |
| AGENT_KITS | `https://github.com/npstash/maya-agent-kit` | — | client `agents.kits` | Agent kits: git URLs of repositories with an `AGENTS.md`; the kit command tells the agent to clone each one and to read its rules |
| KIT_COMMAND | The steps of REQ-194 for each kit, then `Kits:`, `{kits}` and the request for a reply of one sentence | — | client `agents.kit_command` | Text of the kit command; `{kits}` becomes one line `- <name>: <URL>` for each kit of AGENT_KITS; empty: no kit command |
| LOGIN_LISTEN | `0.0.0.0` | — | livekit_bot `login.listen` | Addresses of the login endpoint; a list |
| RECORDING_CLEANUP_INTERVAL | 24 | h | — | Interval of the deletion of old recordings |
