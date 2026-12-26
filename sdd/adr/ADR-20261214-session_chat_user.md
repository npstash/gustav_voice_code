# ADR-20261214-session_chat_user: The voice client names a user; a session has a current chat; New chat keeps the session

- SDD template version: 2
- ADL entry: `20261214-03` in [ADL.md](../ADL.md)
- Name: Nestor
- Commit: c49634a32708
- Status: Accepted

## Context

The Agent Broker 0.1.0 and its client library 0.1.0 change the broker API (API of the Agent Broker, section 6.1.1). The change is not compatible:

- A session has a client, a user, a state, a tool policy and one current chat. The session ID never changes.
- A chat is its own object. It holds the workspace, the model, the effort and the history. A chat keeps its workspace.
- The client names a user in each new session. A user ID is a short name of `a-z`, `0-9`, `_` and `-`.
- The folder of a chat is below the folder of its user at the agent.
- A client can make a new chat the current chat of a session. The session stream gives the event `chat` for each new current chat.

The voice client stores one session ID for each agent. It gives the workspace and the model to a new session. The command "New session" creates a new session. It has no user.

## Decision

The voice client uses sessions, chats and a user of the Agent Broker.

- The voice client names one user: DISCORD_USER, the user of the Discord front end. discord_bot gives it to the API of voice_client. The committed default is empty. The local configuration of the host gives the value. An empty value stops the start with an error in the log. A value that is not a user ID stops the start too. The command-line mode uses the same user.
- The voice client keeps the stored session ID of each agent. A new session gets the user and a new chat. The new chat gets WORKSPACE and AGENT_MODEL. Only the default workspace gets `force`.
- The voice client keeps the current chat of the session in memory. The transcript line of the session recording has `agent_chat` next to `agent_session`.
- The command "New chat" replaces "New session". It makes a new chat with WORKSPACE and AGENT_MODEL the current chat of the session. The session and its stream stay. The earlier chat stays at the agent. While a command runs, the menu answers with a line and changes nothing.
- The voice client writes the event `chat` to the log at INFO. The event gives no output.
- A gone session gives a new session with a new chat, as before.
- A change to an earlier chat is out of scope. More than one user and more than one front end are out of scope.

## Consequences

- The voice client needs the Agent Broker 0.1.0 and the client library 0.1.0. An earlier broker refuses its requests.
- Each host must give `discord.user` in its `local.yaml`. Without it, the voice client does not start.
- The folder of a chat moves below the folder of the user at the agent. The voice client does not continue the existing chats after the deployment: their folders are not below the folder of the user. When a stored session is gone, the voice client creates a new session. Its new chat is in the new folder. The files of the earlier workspace stay at the agent.
- The agent can start a new chat itself, e.g. for `/clear`. The voice client follows it through the event `chat`.
- The earlier chats stay at the agent. No command lists them or deletes them.
