# Product Requirements Document (PRD) — Voice Code

**SDD template version:** 2

## Terms

- **Account:** the data that the voice client keeps of one user: the user ID, the username, the password, the account type and the user settings.
- **Administrator:** a user whose account has the type `administrator`.
- **Agent:** a coding agent that the Agent Broker gives by its name.
- **Agent chat:** a chat of an agent at the Agent Broker, with its messages, model, effort and workspace.
- **Agent session:** a session of an agent at the Agent Broker. It has a stable ID, a client, a user and one current agent chat.
- **Console:** the web pages for the administration of the service and of the accounts, and for the settings of each user.
- **Conversation:** the unit that a front end opens in the voice client, for one front end and one user.
- **Front end:** a part of the system that connects one type of client to the voice client: discord_bot for Discord, livekit_bot for the app.
- **Notice:** a message of the Agent Broker that is not a reply to a command: a change of the lifecycle of an agent or of an agent session, a failed command, a dropped command or the result of a background task.
- **Room:** the LiveKit room of one user. The app and livekit_bot are its participants.
- **Status cue:** the latest status of the work of the agent, spoken while the agent works.
- **Target machine:** the machine that runs the system: one Ubuntu Server machine with Docker. The target host is the same machine.
- **Text channel:** the Discord text channel of the conversation. The user types commands there. The voice client writes the spoken commands, the replies and the notices there.
- **User:** a person or a client program with an account.
- **User ID:** the random ID of an account. The Agent Broker and the agents know a user by it.
- **User setting:** a value that a user selects for all own conversations, e.g. the voices.
- **Username:** the name with which a user logs in.

## 1. Goal and context

- **Problem:** The owner cannot develop software while driving. A coding agent needs a keyboard and a screen.
- **Why now:** PRD-OI-01
- **Vision:** Speak to a coding agent while you drive, and hear the result. The communication is smooth and clear enough to develop software hands-free, by voice only.

## 2. Target group

- **Main users:** The owner: one developer who works with coding agents. Other users with an account, with the Android app.
- **Personas / segments:** The developer in a car, with the Discord app or the Android app on the phone. The same developer at a desk, for maintenance.
- **Key needs:** Give commands and hear replies without hands and without a screen. Know what the agent does while it works. Maintain the system remotely.

## 3. Success criteria (metrics)

| Metric | Current state | Target |
| :-: | :-: | :-: |
| An app created hands-free by voice, from the design to the implementation | PRD-OI-03 | 1 app, a complete success |
| Time from speech to command | PRD-OI-04. Before the audio service, with Whisper in the voice client: 1.3–1.6 s for 10 s of speech, 0.9–2.0 s for 24–30 s of speech (median, tests on the target machine, 2026-10-28) | At most 1 s for 10 s of speech, at most 2 s for 30 s of speech |
| Time from reply to speech | 0.18–0.28 s to the first sentence (median, tests on the target machine, 2026-10-28) | At most 0.25 s |

## 4. Scope

### In scope

- A voice conversation with a coding agent through a Discord voice channel. The agents are the agents of the Agent Broker.
- A voice conversation through an own Android app (the project gustav_voice_code_android), over WebRTC with a self-hosted LiveKit server. Both front ends at the same time.
- Several users. Each user has an own account, an own conversation for each front end and an own history in the app.
- User settings: the voices, the start language, the guard phrase, the agent and the models of the agents.
- The list, the switch and the deletion of the agent chats of a user.
- Typed commands in a Discord text channel and in the app.
- Replies in voice and in text.
- Status cues while the agent works.
- Administration through the console, for administrators only: accounts, configuration, start and stop of the agents, restart, log. Each user can change the own settings there. The console is reachable from the internet.
- The status of the system in each front end. Only Discord shows the log.
- English and Polish.
- Operation on one Ubuntu Server machine, in Docker containers, with free components. The only remote services of Voice Code are Discord and the public STUN servers of the LiveKit clients.

### Out of scope (non-goals)

PRD-OI-02

## 5. User stories

### S-01 — Voice conversation with a coding agent

As the owner, I talk hands-free with a coding agent by voice, so that I can develop software while I drive.

### S-02 — Remote maintenance

As the owner, I do maintenance actions and troubleshooting remotely, so that the system stays usable without access to the machine.

### S-03 — Own Android app

As a user, I talk with a coding agent through my own Android app, with my own conversation and history.

### S-04 — Administration of users and service

As an administrator, I manage the accounts and the service in a web console, so that no user or setting needs access to the machine.

## 6. Drivers

- **D-01** — The owner drives. Commands and replies need no hands and no screen.
- **D-02** — The communication must be smooth: the time from speech to command and the time from reply to speech are short.
- **D-03** — The user speaks in a moving car. The noise of the car is in the audio.
- **D-04** — The owner has no access to the machine while the system runs. The maintenance is remote.
- **D-07** — The system is reachable from the internet.
- **D-08** — Several persons use one system.
- **D-09** — The microphone hears each person near it.
- **D-10** — The system holds secrets of other systems. No image, repository file, log or client gets them.
- **D-11** — A fault in the system container must not give access to the host.

## 7. Constraints

- **C-01** — All components are free. Discord is the only remote service of Voice Code for the conversation. The clients of the LiveKit rooms use public STUN servers. GitHub and Hugging Face are used only for git and for model downloads.
- **C-02** — The system runs on one Ubuntu Server machine, in Docker containers.
- **C-03** — The system uses the agents only through the Agent Broker.
- **C-04** — The automatic tests run on a GitHub runner. It has no Discord account, no audio device and no secret.

## 8. Open issues

- **PRD-OI-01** — [#32](https://github.com/npstash/gustav_voice_code/issues/32): the reason to do this now.
- **PRD-OI-02** — [#33](https://github.com/npstash/gustav_voice_code/issues/33): the owner fills the section "Out of scope" later.
- **PRD-OI-03** — [#34](https://github.com/npstash/gustav_voice_code/issues/34): the current state of the metric "An app created hands-free by voice".
- **PRD-OI-04** — [#5](https://github.com/npstash/gustav_voice_code/issues/5): a measurement of the time from speech to command with the audio service.
