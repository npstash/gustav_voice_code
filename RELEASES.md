# Releases

## 0.8.2 — 2027-01-02 — 7ccf5f622d10

A stored guard phrase that is not one word, e.g. a regular expression, does not apply any more. The user has the default `agent` until the user sets one word.

### Functional changes
- REQ-021: a guard phrase is one word at the start of a spoken command. Regular expressions and phrases of more words are removed.
- REQ-202: the spaces at the edges of the guard phrase are removed when the setting changes.

### UI changes
- gustav_voice_code, admin_console, console: the tab User settings tells that the guard phrase is one word.

## 0.8.1 — 2027-01-02 — f9b0bd6d620f

Remove `discord.log_channel_id` and `discord.command_channel_id` from `discord.yaml`, and `logging` from `process.yaml`. The version does not use them. A stored guard phrase of a user stays as it is.

### Functional changes
- REQ-021: the default guard phrase is the word `agent` at the start of a command. A guard phrase can be plain words; a regular expression is still possible.
- REQ-054, REQ-055: removed, with the Discord command channel. Discord has no commands of the conversation any more.
- REQ-064, REQ-083: removed. The components of the service have no log levels.
- REQ-065: the console changes only the settings of the operation. It shows the other settings as read only, or does not show them.
- REQ-066: the console changes only the models, the default model, the default effort and the log levels of an agent.
- REQ-087: the log file gets each line, also the lines of the agents. The Discord log channel is removed.
- REQ-178: the command Settings is removed.
- REQ-205: each user can log in at the console. Only an administrator can use the administration.
- REQ-210 is added: a user changes the own settings and the own password in the console. An administrator changes the settings of each user.
- REQ-211 is added: an administrator reads the last log lines in the console.
- gustav_voice_code, discord_bot, configuration: the keys `discord.log_channel_id` and `discord.command_channel_id` are removed.
- gustav_voice_code, process, configuration: the section `logging` is removed.
- gustav_voice_code, voice_client, API of voice_client: the option of the command Settings, the listeners of agent log lines and the login for administrators only are removed.
- gustav_voice_code, admin_console, console: the paths under `/admin/settings` and the path `/admin/logs` are added. The path `/admin/commands/level` is removed.

### UI changes
- UI-02: the view is only in the app. It has no command Settings.
- UI-03: removed, with the Discord log channel.
- UI-05: the tabs User settings and Logs are added. The log levels are removed.

## 0.8.0 — 2026-12-31 — d05563b23c6a

The restart of the LiveKit server needs maya-hostops and a grant for `containers.control` of its container. Without the grant, the log gets an error and the server keeps its old address.

### Functional changes
- REQ-209: a login after a change of the public address of the host restarts the LiveKit server. The app connects at one of its next tries.
- REQ-169: a login that starts this restart, or that comes during it, tells that the service is not available.
- livekit_bot: hostops: the new API to restart the container of the LiveKit server.

## 0.7.0 — 2026-12-31 — 2026d27675ba

This version needs the app 0.9.0. An earlier app does not work with it: each `SpokenWord` has the new fields `text_start` and `text_end`. The version does not read `local.yaml`: each component reads its own local file `process.yaml`, `voice_client.yaml`, `web.yaml`, `console.yaml`, `discord.yaml` or `livekit.yaml`. Move each value into the file of its component. A key in another file is not used: also the keys of the sections `guard` and `watchdog`. The values of `watchdog` go into `discord.watchdog`, `history.load` into `livekit.history.load`, and `outputs.text.gap_s` into `discord.outputs.text.gap_s`.

### Functional changes
- REQ-101, REQ-102, REQ-103, REQ-105: each component has its own configuration and its own local file. The console gives a change to the component, which checks it and writes its own file.
- REQ-104: the local file of process gives the vault; the file of each component gives the systems of its secrets.
- REQ-170: the web server applies the limit of the failed logins.
- REQ-021: the guard phrase has the default `^agent(?P<command>.*)`. The configuration has no guard phrase; each user sets the own guard phrase.
- REQ-195: a connection starts with the guard off. When the app gives no value, the guard keeps the last value of the app in this connection.
- REQ-197: each word of the spoken text has its place in the text of the entry. A word of a replacement has the whole replaced text, e.g. a code block, a path or a URL.
- REQ-198: the words of the speech have the place of each word in the text of the entry.
- REQ-208 is added: DISCORD_GUARD_ENABLED turns the guard of discord_bot on or off, with no restart.
- gustav_voice_code, livekit_bot, room protocol: `SpokenWord` has the fields `text_start` and `text_end`. An attribute `voice_code.guard_enabled` with no value keeps the guard as it is.
- gustav_voice_code, voice_client, API of voice_client: the guard of a connection is on or off; it starts off and reads no configuration.
- gustav_voice_code, discord_bot, configuration: the keys `discord.guard_enabled`, `discord.watchdog` and `discord.outputs.text.gap_s` are in `discord.yaml`.
- gustav_voice_code, web: the component is added. It has the web server and the login path with the limit of the failed logins, with `web.yaml`.
- gustav_voice_code, web, web server: it replaces the web server of voice_client, on the same port.
- gustav_voice_code, voice_client, API of voice_client: the web server and the limit of the failed logins are removed. The configuration holds only the keys of voice_client.
- gustav_voice_code, process, configuration: `process.yaml` holds the front ends, the log levels, the vault and the socket of the credential daemon.
- gustav_voice_code, admin_console, console: the settings show the component and the file of each key; a change goes to its component.

## 0.6.0 — 2026-12-28 — 4dd0f77fbf79

This version needs a PostgreSQL database, the Agent Broker 0.2.0 and the app 0.7.0. An earlier app cannot log in. The version does not read the user store file, the history file or the state file of an earlier version: it starts with the account `admin` only.

### Functional changes
- REQ-006: the voice client loads the voices of all voice pairs.
- REQ-010: the user can set the start language.
- REQ-013, REQ-054: ALLOWED_USERS has no default user.
- REQ-021: the user can set the own guard phrase.
- REQ-037: the account type of the user decides if an error of an agent is a status, also in Discord.
- REQ-061, REQ-064, REQ-065, REQ-066, REQ-153: the restart, the log levels, the configuration and the control of the agents are in the console. They are not in Discord and not in the app.
- REQ-068: administration is only through the console and the API of the Agent Broker.
- REQ-103: a value that goes back to its default leaves the local file.
- REQ-104: the passwords of the users are hashes in the database.
- REQ-140, REQ-141, REQ-142: a new conversation uses the agent and the model that the user selected, and the workspace that the user used last. The database holds the current agent and the agent sessions.
- REQ-154: the voices and the method come from the voice pair of the user.
- REQ-155, REQ-156: the voice client records only the users in RECORDING_USERS.
- REQ-160, REQ-194: the command New chat in… starts an agent chat in a workspace of the user, or in a new one.
- REQ-163: a front end needs a user session to open a conversation.
- REQ-165, REQ-166: discord_bot logs in an account with the Discord flag. A missing Discord ID stops the start.
- REQ-167: the entry has only the error status of an agent for administrators. The global commands are removed.
- REQ-168: the users are accounts in the database. The user store is removed.
- REQ-169: the login uses the username and gives a session ID.
- REQ-170: the app and the console have one limit of failed logins.
- REQ-171, REQ-176: the room and its messages use the user ID, the user session and the user settings.
- REQ-178: each user has the same commands. An administrator has no more commands than a user.
- REQ-183: the history is in the database.
- REQ-195: the app sets the guard on or off, and no guard phrase.
- REQ-201 is added: rules for the passwords.
- REQ-202 is added: settings of each user.
- REQ-203 is added: user sessions.
- REQ-204 is added: the deletion of a user with all data.
- REQ-205 is added: the console for the administration.
- REQ-206 is added: predefined voice pairs, four for English and four for Polish.
- REQ-207 is added: the app shows and changes the user settings and the password.
- AC-02: the speech worker uses the voice pair of the user.
- gustav_voice_code, voice_client, Agent Broker: the sessions, the chats and the workspaces belong to a user ID, and the deletion of a user is new.
- gustav_voice_code, voice_client, web server: the API is added. It replaces the web server of livekit_bot, on the same port.
- gustav_voice_code, voice_client, PostgreSQL: the API is added.
- gustav_voice_code, livekit_bot, login endpoint: the request has the username, and the answer has the session ID.
- gustav_voice_code, livekit_bot, room protocol: Hello has the session ID, and the calls for the user settings and the password are added. Welcome has no administrator flag.
- gustav_voice_code, admin_console, console: the API is added.
- gustav_voice_code, admin_console, configuration: it replaces the configuration through the commands.
- gustav_voice_code, voice_client, API of voice_client: login, user sessions, accounts, user settings and the web server are added. The operation Restart is removed.
- gustav_voice_code, voice_client, `database` and `user_settings`: the APIs are added.
- gustav_voice_code, voice_client, `users`, `history`, `state` and broker link: they use the user ID and the database.
- gustav_voice_code, livekit_bot, `login`: it checks a login with voice_client.
- gustav_voice_code, admin_console, `console`, `sessions` and `values`: the APIs are added.
### UI changes
- UI-02: the commands are Status, Agent, New chat, New chat in…, Chats, Delete chat and, only in Discord, Settings.
- UI-03: the log levels are set in the console.
- UI-05 is added: the console with the tabs of the configuration, the commands and the users.

## 0.5.4 — 2026-12-28 — 0ee993f5dbbd

### Functional changes
- REQ-159: the instructions of an agent session hold the rules for a reply to a spoken command: short paragraphs, lists for 3 or more items, headings for separate parts, and details only for reading in code blocks or parentheses. The rules do not depend on an agent kit. A reply to a typed command has no rules of form.

## 0.5.3 — 2026-12-28 — cb26fcc04b1f

### Functional changes
- The release signs the image with a GitHub artifact attestation, `image-signature.json`. `prepare.sh` copies it into the deploy folder.
- The host mounts `/run/maya` in place of `/run/gustav`: the sockets of the host daemons moved. Change the mount in `compose.override.yaml` and `credentials.socket`.
- The labels `org.opencontainers.image.base.name`, `org.opencontainers.image.base.digest` and `org.opencontainers.image.created` replace the labels `gustav.base.image` and `gustav.build.time`.

## 0.5.2 — 2026-12-27 — ae4824471fd1

### Functional changes
- REQ-022: the prompt of each utterance gets up to CONTEXT_TERMS_MAX (10) rare terms of the last reply of the current agent chat after VOCABULARY_PROMPT, so that names and code terms of the reply are transcribed correctly.
- REQ-161: the echo check covers the context terms of the prompt too.
- REQ-155: each input of a recording that went to the audio service has the context terms of its prompt.
- gustav_voice_code, voice_client, audio service: the field `prompt` holds the context terms after VOCABULARY_PROMPT.
- gustav_voice_code, voice_client, `transcriber`: takes the prompt with each utterance.

## 0.5.1 — 2026-12-27 — 18d6b4ae9084

### Bug fixes
- The app gets the times of the spoken words of the sentences of a reply or a notice in the order of the sentences. Before, the times of a later sentence could come first (REQ-176).
- The container of the file `compose.yaml` of the project is in the Docker network `edge` too: the reverse proxy of the host reaches the login endpoint. Before, the file gave the container only the network `gustav`.

## 0.5.0 — 2026-12-26 — 33bc096d9750

### Functional changes
- REQ-095 is removed: the voice client has no command-line mode.
- REQ-096 is removed: the voice client reads no commands from standard input.
- REQ-100 is removed: only the front ends connect the voice client to the Agent Broker.
- AC-03 names no requirement.
- gustav_voice_code, process, command line: the launcher and the image do not start a command-line mode.

### UI changes
- UI-04 is removed: the system has no command line for commands to an agent.

### Quality attributes
- QAS-013: the artifact is the tests of the system.

## 0.4.4 — 2026-12-26 — cbf6963887b3

### Functional changes
- REQ-199 is added. It states a behaviour that the system had before: no secret value goes into an output. The behaviour does not change.
- REQ-200 is added. It states a behaviour that discord_bot had before: it joins the voice channel again after the end of its voice connection. The behaviour does not change.

### Bug fixes
- discord_bot opens its conversation only after the models are in memory. Before, it opened the conversation before the models loaded (REQ-006).

### Quality attributes
- The quality scenarios QAS-003, QAS-004, QAS-007, QAS-008, QAS-011, QAS-015, QAS-017 and QAS-018 are removed.

## 0.4.3 — 2026-12-23 — a406b82d7a3a

### Functional changes
- The voice client speaks a reply and a notice through the speech filters SPEECH_FILTERS: Markdown markup, URLs, paths, hashes, text in parentheses and symbols are spoken in a short form or not at all. A code block is spoken as CODE_OMITTED. The text that the agent gave stays in the text channel, in the history and in the app (REQ-197).
- The voice client gives the app the time of each spoken word of a reply, a notice and a replay before each sentence plays, and stores the spoken text and the spoken words in the history. The app gets them with the history at each connect (REQ-198).
- The history file gets the schema version 2 at the start. The earlier entries keep no spoken text and no spoken words.
- The transcript of a recording has the spoken text of each reply and each notice, and the spoken words of each speech (REQ-155).

## 0.4.2 — 2026-12-23 — 6d2256bbc895

### Functional changes
- The voice client can use a model from files of the host. The section `host_models` of `local.yaml` gives the paths, and `languages.yaml` of the host selects the voice. The voice client copies the files at the start, and again when their content changed (REQ-077).

## 0.4.1 — 2026-12-22 — 503f192a1d11

### Functional changes
- The credential store is the wheel maya-creds 0.0.6. It replaces maya-auth. The process uses no name of maya-auth.
- The credential daemon is maya-creds-vaultkeeper-daemon. Its socket is `/run/gustav/maya-creds-vaultkeeper-daemon.sock`. Set CREDENTIALS_SOCKET to this path.
- The environment variable of the daemon socket is CREDS_TRANSPORT_SOCKET. It replaces AUTH_TRANSPORT_SOCKET.
- The deploy bundle has the grants file `maya-creds-vaultkeeper-daemon-grants.yaml`. `prepare.sh` installs the grants of the daemon maya-creds-vaultkeeper-daemon.

## 0.4.0 — 2026-12-22 — 719d24e87549

### Functional changes
- The new command 12 Delete chat lists the agent chats of the user and deletes the selected one after a confirmation. A new agent chat replaces a deleted current agent chat. The app shows the command in its view Commands (REQ-196).

## 0.3.2 — 2026-12-21 — 529caece8dc3

### Functional changes
- The container joins the Docker network `gustav` of the gustav services and has no host network. It publishes no port.
- The defaults address the Agent Broker (`http://gustav_agent_broker:38443`), the audio service (`http://gustav_audio_service:38445`) and the LiveKit server (`ws://livekit:7880`) by their container names.
- The connection to the Agent Broker uses HTTP with no TLS. The client library of the Agent Broker is 0.1.2.
- The login endpoint listens on each address of the container by default (LOGIN_LISTEN `0.0.0.0`).

### Quality attributes
- The quality scenario QAS-010 is removed.

## 0.3.1 — 2026-12-21 — 92f749dd080e

### Bug fixes
- Each spoken text gives the state Speaking while it plays or waits: also a status cue and a message, not only a reply, a notice and a replay. Sound 1 follows each such text (REQ-014).

## 0.3.0 — 2026-12-20 — e1f2f4133582

### Functional changes
- The conversation has the new state Transcribing, from the end of an utterance until its result. The voice client records the speech after the utterance in this time. A dropped utterance gives Listening again, with no sound 1 (REQ-014, REQ-162, REQ-176).
- The app gets the state Transcribing. An app before 0.4.0 shows it as an unknown state.

## 0.2.11 — 2026-12-20 — 2943743b4dcd

### Functional changes
- The app can set the guard of its own conversation: on or off, and the guard phrase. Its values replace the configuration of the service for this conversation, from the next utterance (REQ-195).
- The app gives its hold of the speech as a participant attribute. The RPC call `voice_code.hold` is removed: an app before 0.3.6 cannot hold the speech (REQ-191).

## 0.2.10 — 2026-12-20 — ede7290752ce

### Functional changes
- The default guard phrase needs only "Gustav" or "Gustaw" at the start; the words after it are the command (REQ-021).

## 0.2.9 — 2026-12-20 — c8d8f55a8fd7

### Functional changes
- An input without the guard phrase, or with the guard phrase but no command, is dropped silently: no sound, no message and no conversation entry. The log and the recording keep it (REQ-021, REQ-025).
- The messages "incomplete" and "no command" are removed.

## 0.2.8 — 2026-12-19 — 1ddf7993fbb7

### Functional changes
- The guard phrase is a regular expression. The default needs "Gustav" or "Gustaw" at the start and "check it" at the end; the words between them are the command (REQ-021).
- The guard ignores case, punctuation and the filler words of all languages, e.g. "um" or "yyy" (REQ-021).
- A guard phrase that is no valid regular expression stops the load of the configuration.

## 0.2.7 — 2026-12-19 — b631b1be6a32

### Functional changes
- The voice mc_speech speaks each Polish sentence. It replaces the voice gosia.
- English sentences use the method phonemes: the English voice speaks the full sentence, also its Polish parts (REQ-154).

### Bug fixes
- The speech is more fluent. Each voice uses SPEECH_NOISE_W (0.333) for the random change of the sound lengths, in place of 0.8 of the voice.

## 0.2.6 — 2026-12-19 — d8638ebb1655

### Functional changes
- The voice client drops texts that the models made up, e.g. "Thank you." from noise: a text with no words, a model with no text, an unsupported language, repeated words, an echo of the vocabulary prompt, a short utterance with a low speech score or different texts, a known made-up phrase, and texts with too few common words. A dropped utterance gives no sound, no message and no conversation entry (REQ-161).
- The voice client keeps listening while it transcribes an utterance. Sound 2 plays only for an accepted utterance; the speech after it is discarded (REQ-014, REQ-030).
- Sound 3 is removed. The voice client has two sounds: the start of listening and the end of an utterance.
- The conversation entry "not sent" is removed. A dropped utterance stays only in the log and the session recording.
- An utterance ends after SILENCE_TIMEOUT (1500 ms) of silence, not 2000 ms (REQ-015).
- Each language setting is in the file `languages.yaml`: voices, methods, vocabulary prompts, filter words and spoken messages. A file `languages.yaml` in the configuration folder of the host changes single values. The file `messages.yaml` is not read any more. Each value of the filters is a configuration value.
- The vocabulary prompt has a part for each language; the audio service gets all parts (REQ-022).
- A failed transcription ends the listening and speaks "error" with no sound 2 (REQ-020).
- An utterance that waits while the conversation stops to listen, or while the voice connection ends, is discarded with no sound.
- The command does not wait for the end of sound 2.
- The echo check of the vocabulary prompt applies only when the models give different words: a real command with prompt terms goes on.
- The Polish number words include the tens from 60, the hundreds, `tysiące`, `tysięcy` and `milion`.

### Bug fixes
- A word that is common in the language of the sentence keeps that language in the speech, e.g. "ten" in an English sentence (REQ-154).
- A typed command that waits behind a dropped utterance keeps the conversation in Working: no sound 1 comes before its reply.
- The echo check of the vocabulary prompt does not join the last term of one language and the first term of the next.
- The counts of the filters must be integers. FOREIGN_MARGIN and OWN_COMMON_MIN must be 0 or more, and a language must not be two times in the language list.
- The language settings are read one time at the start: their warnings come one time.

### Quality attributes
- The longest pause inside a test utterance of the silence detection is 1.0 s (QAS-014).

## 0.2.5 — 2026-12-19 — c83a6a56e28d

### Functional changes
- The project has the new name gustav. The image is `ghcr.io/npstash/gustav_voice_code`, and the service, its environment variables and its folders use the name `gustav_voice_code`.

## 0.2.4 — 2026-12-19 — a29436ad0172

### Functional changes
- The spoken messages come from the file `messages.yaml`. A file `messages.yaml` in the configuration folder of the host changes single texts or adds a language. An empty text is not spoken.
- A chat that the user selects with the command Chats gets no kit command (REQ-194, REQ-189).

## 0.2.3 — 2026-12-18 — 4439d0befd1d

### Functional changes
- The text of the kit command is the configuration value `agents.kit_command`. `{kits}` in it becomes the list of the agent kits. An empty text sends no kit command (REQ-194).

## 0.2.2 — 2026-12-18 — ea5464acb54f

### Functional changes
- Each new agent chat gets the kit command: a command with the steps for the agent kits. The instructions of an agent session hold only SYSTEM_PROMPT (REQ-159, REQ-194).
- The reply to the kit command goes to the text channel and to the recording. It is not spoken and does not change the language (REQ-194).

## 0.2.1 — 2026-12-18 — a6f45a759425

### Functional changes
- The service sends all content to the app on one topic, `voice_code.content`.

## 0.2.0 — 2026-12-17 — b52aee8ecd71

### Functional changes
- A hold drops the speech. The service does not speak after the hold what came or played during it (REQ-190).
- The app can replay a history entry. The service makes the speech again (REQ-192, REQ-193).
- A replay waits in the same queue as other speech. A hold, a new Hello or the end of the connection stops it.

## 0.1.4 — 2026-12-16 — 9a774faf1f3c

### UI changes
- The command menu shows that a change of `server.reconnect_s` and `history.load` applies only after a restart (UI-02).
- The command menu shows that a change of `history.retention_days` applies at once (UI-02).

## 0.1.3 — 2026-12-15 — 50519efca3b4

### Functional changes
- The app can hold the speech of its conversation during a phone call. Commands still go to the agent (REQ-190, REQ-191).
- An ERROR log line of an agent is a status in each open conversation of an administrator with that agent.

### Bug fixes
- A channel keeps the order of its outputs after a hold.
- Outputs that were not spoken to their end before the connection ends are kept for the next connection.

## 0.1.2 — 2026-12-15 — ddb7c0d9354b

### Functional changes
- The login limit counts failed logins for each network address and for each user ID (REQ-170).
- A user ID with too many failed logins is still accepted from its known addresses (REQ-170).
- `X-Forwarded-For` counts only from a trusted proxy. Without a known client address, only the limit of the user ID applies (REQ-170).
- A reply drops each status cue that did not start to play (REQ-037).

### Bug fixes
- An app that the service knows only from a call must send its join event in time. Else its connection ends.
- A new history entry goes to the app only after its history write.

## 0.1.1 — 2026-12-15 — 1a3bd12c5a7b

### Bug fixes
- The app gets speech of each sample rate. The service converts each output to the rate of the speech track (REQ-174).
- A new device of the same user keeps its connection when the leave event of the earlier device comes late (REQ-172).

## 0.1.0 — 2026-12-15 — 50701097d413

### Functional changes
- The service serves several conversations at the same time. Each conversation has one front end and one user (REQ-162, REQ-163).
- A second front end `livekit_bot` connects the Android app through a LiveKit server. Discord and the app run at the same time (REQ-166).
- Users come from a user store. The app logs in with a user ID and a password (REQ-168, REQ-169).
- Failed logins are limited for each user ID (REQ-170).
- Each user has one room. A new connection of the same user replaces the earlier one (REQ-171, REQ-172).
- Each conversation can keep a history. The app gets the last entries at each connect (REQ-183, REQ-184, REQ-185).
- The app can list and switch the agent chats (REQ-188, REQ-189).
- Only an administrator and the Discord conversation get the global commands (REQ-167).
- A recording covers one voice connection of a conversation (REQ-155).
- The service connects to the LiveKit server again after a break (REQ-187).

### UI changes
- The commands of a conversation are one structured catalog. Discord shows numbered text, the app shows buttons (UI-02, REQ-178).

### Quality attributes
- The outputs of two conversations never go to the wrong conversation (QAS-015).
- After a restart of the LiveKit server, the conversations and agent sessions stay (QAS-017).
- A reply while the app is away is in the history at the next connect (QAS-018).

## 0.0.4 — 2026-12-14 — c49634a32708

### Functional changes
- The service names its user in each call to the Agent Broker.
- Each agent session has a current chat with a workspace and a model.
- The command New session becomes New chat. It keeps the session and starts a new chat (REQ-160).
- A gone session gives a new session with a new chat.

### Bug fixes
- An older read of a session does not overwrite a newer chat.
- The service reads the current chat at each connect of the session stream.

## 0.0.3 — 2026-12-14 — 00c9e50c3949

### Functional changes
- Each language has a list of voices. Each sentence language names its voice for each language (REQ-154).
- The service gives the agent instructions for each session, with the agent kits of the configuration (REQ-159).
- The command channel has the command New session.
- An utterance shorter than AGREE_BELOW goes to the agent only if all models give the same words (REQ-161).
- An utterance needs at least 250 ms of speech (REQ-015).
- The session recording keeps the audio of each utterance that is dropped as noise (REQ-155).

### UI changes
- The first status cue comes after 3 s, then each 15 s (REQ-037).
- The text channel shows the spoken commands as quote blocks (REQ-052).
- Each log record is one line (REQ-082).

### Quality attributes
- The end of an utterance comes sooner: VAD_THRESHOLD is 0.3 and END_TOLERANCE is 500 ms (QAS-014).

## 0.0.2 — 2026-12-11 — 7aef0ffd17bc

### Functional changes
- The service reads its secrets through the credential daemon of maya-auth 0.0.5 (REQ-104).

## 0.0.1 — 2026-12-11 — 7d12a696a66a

### Functional changes
- A Discord bot joins the voice channel and sends spoken commands to an agent of the Agent Broker (REQ-011, REQ-025).
- The audio service transcribes the speech (REQ-020).
- The service speaks replies and notices. Parts in another language use the voice of that language (REQ-033, REQ-154).
- The speech of a long output starts before all of it is made (REQ-034).
- Sounds mark the start of listening, the end of an utterance and an accepted command (REQ-029, REQ-030, REQ-031).
- Typed commands, replies and notices go to a text channel (REQ-045, REQ-050, REQ-052).
- The command channel controls the agent, the log levels and the configuration (REQ-055, REQ-064, REQ-065, REQ-153).
- The service records each voice session for debugging (REQ-155, REQ-156, REQ-157, REQ-158).
- A command-line mode sends commands without Discord (REQ-095, REQ-096).
- The service runs as a Docker container from the image of the registry.
- The service gets its secrets from maya-auth (REQ-104).

### UI changes
- Status cues tell what the agent does while it works (REQ-037).
- The command channel has numbered menus (UI-02).

### Quality attributes
- The time from speech to command is at most 1 s, and 2 s for a long utterance (QAS-001).
- The time from reply to speech is at most 0.25 s (QAS-002).
