# ADR-20261214-conversations_livekit_bot: Conversations, users and a LiveKit front end for an Android app

- ADL entry: `20261214-16` in [ADL.md](../ADL.md)
- Name: Nestor
- Commit: c718619be270
- Status: Accepted

## Context

The voice client has one pipeline. One front end, discord_bot, makes it and owns it:

- The class `VoiceClient` holds the models, the speech worker, the broker client, the pipeline, the outputs and the recording together.
- The voice client knows one user: DISCORD_USER. The state file holds one current agent and one session ID for each agent.
- discord_bot starts the process. Its `__main__` loads the configuration and the secrets and makes the voice client.

The owner wants a second front end: an own Android app. The app connects over WebRTC through a self-hosted LiveKit server. The service is public on the internet. More than one user can connect. Discord stays, and both front ends run at the same time.

## Decision

Voice code gets conversations, users and the front end livekit_bot.

- **Conversations.** A front end opens a conversation for itself and one user. A conversation has its own state, command queue, outputs, current agent, history and recordings. It stays when its connection ends. A command and its outputs stay in its conversation. Nothing is mirrored between conversations.
- **One API for each front end.** No part of the API of voice_client exists for one front end only. A front-end need is a generic option of a conversation: the history store and the speech side.
- **Discord.** discord_bot opens one conversation with a fixed key. It gives it the commands of each allowed Discord user.
- **Agents.** The current agent is a setting of each conversation. AGENT is one default for all conversations. Each conversation has one agent session for each agent that it used. Two conversations never share an agent session. A stored agent session of another user is deleted and replaced.
- **Agent chats.** The list, the switch and the new agent chat are commands of the API for each front end.
- **Users.** Users come from a user store behind a provider interface. The default provider reads `users.yaml` with plain-text passwords.
- **livekit_bot.** A new component `components/livekit_bot`. It has an HTTP login endpoint behind Caddy that gives a LiveKit token. Each user has one room. livekit_bot joins the room of each user with a connection. A new connection of a user replaces the earlier one. livekit_bot has its own reconnect loop to the LiveKit server.
- **Content.** All content goes through the room as text streams and RPC. The schemas are independent of LiveKit.
- **History.** A conversation can keep a history in one SQLite file. The app loads the last entries at each connect.
- **Speech side.** The app selects at the connect where the speech is made: on the service, as audio through the room; or on the app, from speech items.
- **Recordings.** A recording is one period with a voice connection of a conversation. The folder `sessions/` becomes `recordings/`.
- **Process.** One process loads the models once. The start of the process moves out of discord_bot. The configuration turns each front end on or off.

## Consequences

- The API of voice_client splits into a shared part and a conversation part. The shared part holds the models, the speech engine, the configuration, the logs, the broker connection and the downloads. The conversation part holds the pipeline, the agent selection and the agent session IDs. It also holds the output channels, the history and the recordings.
- The state file gets one entry for each conversation. Its present content becomes the entry of the Discord conversation.
- The process log, the configuration menus and the agent control stay global. A command of one conversation can act on all conversations, e.g. Restart bot.
- One process serves two front ends. A failure of the process stops both.
- The login endpoint and the LiveKit server are public. The endpoint limits failed logins. A LiveKit token cannot be revoked; its lifetime is short.
- The passwords of the user store are plain text on the target host. This is an accepted exception to the rule that secrets come only from the vault. The follow-up is [#44](https://github.com/npstash/gustaw_voice_code/issues/44).
- The Agent Broker trusts its clients for the user. Nothing separates the users at the agents yet ([gustaw_agent_broker#16](https://github.com/npstash/gustaw_agent_broker/issues/16)).
- The conversations share one speech worker, the audio service, the agents and the broker connection. A busy conversation can delay another one. QAS-002 applies only to speech that is not concurrent.
- An administrator flag of each user selects the global commands. The app gets no log.
- The target host runs a new container: the LiveKit server. The router forwards one UDP port.
