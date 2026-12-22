# Product Requirements Document (Living PRD) — Voice Code

Change the stable core of this document only through a pull request. User stories are GitHub Issues. They are linked below.

## 1. Goal and context

- **Problem:** The owner cannot develop software while driving. A coding agent needs a keyboard and a screen.
- **Why now:** **MISSING:** the reason to do this now ([#32](https://github.com/npstash/gustav_voice_code/issues/32)).
- **Vision:** Speak to a coding agent while you drive, and hear the result. The communication is smooth and clear enough to develop software hands-free, by voice only.

## 2. Target group

- **Main users:** The owner: one developer who works with coding agents. Other users of the user store, with the Android app.
- **Personas / segments:** The developer in a car, with the Discord app or the Android app on the phone. The same developer at a desk, for maintenance.
- **Key needs:** Give commands and hear replies without hands and without a screen. Know what the agent does while it works. Maintain the system remotely.

## 3. Success criteria (metrics)

| Metric | Current state | Target |
| :-: | :-: | :-: |
| An app created hands-free by voice, from the design to the implementation | **MISSING** ([#34](https://github.com/npstash/gustav_voice_code/issues/34)) | 1 app, a complete success |
| Time from speech to command | **MISSING:** a measurement with the audio service ([#5](https://github.com/npstash/gustav_voice_code/issues/5)). Before the audio service, with Whisper in the voice client: 1.3–1.6 s for 10 s of speech, 0.9–2.0 s for 24–30 s of speech (median, tests on the target machine, 2026-10-28) | QAS-001 |
| Time from reply to speech | 0.18–0.28 s to the first sentence (median, tests on the target machine, 2026-10-28) | QAS-002 |

## 4. Scope

### In scope

- A voice conversation with a coding agent through a Discord voice channel. The agents are the agents of the Agent Broker.
- A voice conversation through an own Android app (the project gustav_voice_code_android), over WebRTC with a self-hosted LiveKit server. Both front ends at the same time.
- Several users. Each user has an own login, an own conversation for each front end and an own history in the app.
- The list, the switch and the deletion of the agent chats of a user.
- Typed commands in a Discord text channel and in the app.
- Replies in voice and in text.
- Status cues while the agent works.
- Maintenance through Discord text channels and, for an administrator, through the app: status, start and stop, restarts, log levels, configuration. Only Discord shows the log.
- English and Polish.
- A command-line client for tests.
- Operation on one Ubuntu Server machine, in Docker containers, with free components. The only remote services of Voice Code are Discord and the public STUN servers of the LiveKit clients.

### Out of scope (non-goals)

**MISSING:** the owner fills this section later ([#33](https://github.com/npstash/gustav_voice_code/issues/33)).

## 5. Functional requirements

Write the required behaviour of the system as requirements in [SRS.md](SRS.md).

## 6. Non-functional requirements

Write measurable quality attributes as scenarios in [QAS.md](QAS.md). Each line links to its QAS.

- **Performance:** QAS-001, QAS-002, QAS-003, QAS-014
- **Security:** QAS-011
- **Scalability:** A few users, each with own conversations: QAS-015
- **Availability:** QAS-007, QAS-008, QAS-017
- **Reliability:** QAS-004, QAS-015, QAS-018
- **Testability:** QAS-013

## 7. User stories (living layer — GitHub Issues)

Add them progressively. Each entry links to its issue.

| # | Story | Requirements | Link |
| :-: | :-: | :-: | :-: |
| 1 | As the owner, I talk hands-free with a coding agent by voice, so that I can develop software while I drive. | REQ-001 to REQ-053, REQ-138 to REQ-145, REQ-154, REQ-159 to REQ-161 | [#16](https://github.com/npstash/gustav_voice_code/issues/16) |
| 2 | As the owner, I do maintenance actions and troubleshooting remotely, so that the system stays usable without access to the machine. | REQ-054 to REQ-105, REQ-152, REQ-153, REQ-155 to REQ-158 | — |
| 3 | As a user, I talk with a coding agent through my own Android app, with my own conversation and history. | REQ-162 to REQ-193, REQ-195 | — |
