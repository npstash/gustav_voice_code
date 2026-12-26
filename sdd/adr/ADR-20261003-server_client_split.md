# ADR-20261003-server_client_split — Split the system into a Claude server and a voice client

- SDD template version: 2
- ADL entry: `20261003-54` in [ADL.md](../ADL.md)
- Name: Nestor
- Status: Accepted

## Context

The first design had one process: a Discord bot. The bot captured voice, transcribed and repaired the text, and owned the persistent Claude Code session.

A phone app can replace the Discord bot later. The app does the same audio work on the phone and sends the text over the network. If the connection fails, the app sends the text again, so no speech is lost. With one process, the Claude session and the Discord bot are joined. A new client then needs a change in the part that owns the Claude session.

Other facts:

- The target machine is a Windows mini PC with 4 GB of RAM and a Celeron N4100 CPU.
- Discord voice receive depends on an unmerged Pycord change for DAVE encryption. This is the least stable part of the system.
- Claude Code permission prompts get an automatic "allow" (ADL `20261003-12`).

## Options and evaluation

Not recorded for this ADR.

## Decision

Split the system into two processes with an HTTPS API between them.

- The **Claude server** owns the persistent Claude Code session through the Claude Agent SDK. It approves each permission prompt and logs it. It gives an HTTPS API with basic authentication. It streams status with Server-Sent Events. It writes only a log file. It contains nothing specific to Discord.
- The **voice client** does all audio work: capture, segmentation, transcription, guard, repair and speech. It checks the allowed users. It sends cleaned text to the server. It speaks the replies, the status and the notices. The first voice client is the Discord bot with its log and command channels.
- The API is the boundary. Main operations: send a command with a client ID, read the event stream with replay, get the status, control the session, restart the server.

## Consequences

Good:

- A phone app or another client can replace the Discord bot. The server does not change.
- A command sent again with the same ID runs only once. A client that connects again gets the events that it missed. So a client can send again after a network failure.
- The server can be tested without Discord and without audio.
- The parts can run on different machines.
- A failure in Discord voice receive does not stop the Claude session.

Costs:

- Two launchers, two start-at-boot entries, two configurations and two vault locations.
- A second Python process: about 50–100 MB more memory on a 4 GB machine.
- TLS: a server certificate in the repository and a private key in the vault.
- The client and the server need command IDs, event IDs and replay.
- A new failure: the server is not reachable. The client speaks a message and connects again.

## Related ADL items

`20261003-55` to `20261003-59`, `20261003-60` to `20261003-68`, `20261003-71`, `20261003-73`, `20261003-74`.

## Related Design items

- [DESIGN.md](../DESIGN.md), section 4: containers
- [DESIGN.md](../DESIGN.md), section 6.1: container interfaces
- [DESIGN.md](../DESIGN.md), sections 7.3 and 8.3: reconnect, message schemas

## Related Quality Attributes

- [QAS-004](../QAS.md#qas-004--command-sent-again), [QAS-007](../QAS.md#qas-007--connection-to-the-server-lost), [QAS-012](../QAS.md#qas-012--new-client), [QAS-013](../QAS.md#qas-013--tests-without-discord-and-secrets)

## Related Requirements

SRS requirement IDs: REQ-013, REQ-025, REQ-090, REQ-095 to REQ-100, REQ-109
