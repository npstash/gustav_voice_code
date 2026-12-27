# ADR-20261115-service_split: Use an agent broker and an audio service; move the Claude server to its own project; move Voice Code into the group gustav

- SDD template version: 2
- ADL entry: `20261115-01` to `20261115-27`, `20261117-09`, `20261117-12`, `20261117-13`, `20261206-01` to `20261206-16` in [ADL.md](../ADL.md)
- Name: Nestor
- Commit: 40d86ef1d4e4
- Status: Accepted
- Changed: 2026-11-17. The Claude server leaves voice_code (ADL `20261117-09`, `20261117-12`, `20261117-13`).
- Changed: 2026-12-06. The dependencies changed. The voice client selects a configuration of the audio service and the model of a new session. It gets its secrets from vaultkeeper. The deployment follows the rule docker-deployment. The agent selection follows ADL `20261115-33`. The certificate of the Agent Broker comes from the host. Voice Code becomes the project gustav_voice_code with the components voice_client and discord_bot.

## Context

Voice Code has two containers on the target machine ([DESIGN.md](../DESIGN.md), section 4):

- The voice client does all audio work: speech detection, speech to text with Whisper on the GPU, text to speech.
- The Claude server holds one Claude Code session and gives an HTTPS API with an event stream.

The owner made a draft of a larger architecture for the target machine. Voice Code is one part of it. Three needs come from the draft:

- **More than one agent.** A second coding agent runs on the target machine. The voice client must be able to use it.
- **More than one client.** A future RAG client must use the agents and the speech to text. Its recordings are long.
- **Speaker functions.** Voice Code must accept only the commands of the owner. Later versions must tell speakers apart.

The current design cannot give this:

- The API of the Claude server knows one agent and one session.
- Speech to text is inside the voice client. No other program can use it.
- The models are loaded in the voice client. A second user of the models would load them a second time.

Separate projects give these functions through their APIs: the Agent Broker gives the agents, and the audio service gives the speech to text. Voice Code uses only these APIs. Each project can be replaced. The inside of each project is out of scope of this ADR.

## Decision

### Target architecture

```mermaid
flowchart TD
    U[Owner<br/><i>Discord app</i>] -->|voice, text| D[Discord]
    D --> DB
    subgraph VCS[gustav_voice_code: one container, one process]
        DB[discord_bot] -->|API of voice_client| VC[voice_client]
    end
    VC -->|clips, HTTP on 127.0.0.1| AS[Audio service<br/><i>other project</i>]
    VC -->|commands, events; HTTPS| AB[Agent Broker<br/><i>other project</i>]
```

### Project and components

- Voice Code becomes the project gustav_voice_code in the group gustav. It follows the rules of the gustav projects.
- The repository, the service, the image and the container have the name gustav_voice_code. The vault is `vault-gustav_voice_code`.
- The project has two components in one container and one process:
  - voice_client: the voice client with an API that has no Discord dependency. Another program can use each function of the voice client through this API.
  - discord_bot: the Discord front end. It connects Discord to the API of voice_client. It holds no function of the voice client.
- discord_bot depends on voice_client. voice_client does not depend on discord_bot.
- The packages are `gustav_voice_code_voice_client` and `gustav_voice_code_discord_bot`.
- The component `common` is removed. Its modules `config`, `logs`, `gitinfo`, `jsontypes` and `dependencies` move into voice_client. `secrets_proxy` replaces `vault`. The client library of the Agent Broker replaces `messages`, `sse` and `tls`.

| Part | Component |
| --- | --- |
| Segmenter: a helper that a front end calls; the front end ends the utterance | voice_client |
| Transcriber, owner check, guard, engines (Piper, Silero), sounds, model plan, downloader | voice_client |
| Agent client | voice_client |
| Speech output, status cues, spoken messages | voice_client |
| Pipeline: the states Listening, Working and Speaking, the delivery of commands, the replies | voice_client |
| Command-line mode | voice_client |
| Discord gateway, channels, presence, voice watchdog, typed commands, reactions | discord_bot |
| Audio sink and audio source of Pycord | discord_bot |
| Audio conversion: 48 kHz stereo to 16 kHz mono, and the speech to 48 kHz stereo | discord_bot |
| End of an utterance: the segmenter or the end of the Discord frames | discord_bot |
| Command channel and its menus, log channel | discord_bot |
| Installation of Pycord, start of the process | discord_bot |
| Settings | Each component checks its own keys |

**Audio format.** The API of voice_client has fixed audio formats. The front end converts its own formats.

- voice_client takes a finished utterance as 16 kHz mono PCM. The segmenter needs this format, and the audio service decodes no 16 kHz mono WAV.
- voice_client gives the speech and the sounds as mono PCM with its sample rate.
- The front end finds the end of each utterance. It can use the segmenter of voice_client. discord_bot ends an utterance at the end of the segmenter or at the end of the Discord frames.
- discord_bot plays sound 2 when it ends an utterance.

### Voice client

The voice client keeps: Discord, the segmenter, text to speech, the command handling. It gets an agent client. It loses the local speech to text. It has no denoiser.

**Segmenter.** The segmenter becomes a provider. SEGMENTER_PROVIDER (`silero`) selects it. The current implementation is the default.

**No denoiser.** The voice client removes no noise. The audio service gives only the speech parts of a clip to its models. If a removal of noise becomes necessary, the audio service gets it.

**Transcriber.** The transcriber provider calls the audio service with HTTP. The Whisper code, the Whisper models and their download leave the voice client.

- The request is a WAV file, 16 kHz mono, with the vocabulary prompt, `priority=true` and `audio_preprocessing=true`.
- TRANSCRIPTION_MODEL (`whisper-turbo-parakeet-combo`) is the `model` of each request: the ID of a configuration or an alias of the audio service.
- The voice client does not select the model by the length of the clip.
- AUDIO_SERVICE_URL (`http://127.0.0.1:38445`) gives the address.

**Owner check.** OWNER_IDENTITY (empty) is the speaker identity of the owner in the results of the audio service.

- Empty: no check.
- Set: the voice client sends `speakers=identify`. It accepts the command only if the identity of the result is OWNER_IDENTITY.
- If the result says `not_possible`, or the identity is missing, the voice client rejects the command and says so.
- The check works only when the audio service gives speaker identities.

**Agent client.** The voice client uses the client library of the Agent Broker.

- One broker client with CLIENT_ID (`voice_code`). CLIENT_ID and WORKSPACE keep their values after the move into the group gustav.
- AGENT (`claude`) gives the default agent. A numbered command in the command channel changes the current agent. The state folder holds the current agent.
- The state folder holds one session ID for each agent.
- For the current agent, the voice client takes the stored session ID. If it has none, or the session is gone, it creates a session and stores the new ID.
- The workspace of a new session is WORKSPACE (`voice_code_workspace`), one value for each agent. For this default value only, the voice client sends `force`.
- The model of a new session is AGENT_MODEL (`default`), one value for each agent. With `default`, the voice client sends the DEFAULT_MODEL of the agent from `GET /agents/{agent}/models`.
- The voice client sends no effort and no tool policy. The defaults of the agent apply.
- One session client is open at a time. After a change of agent, the old session client stays until it expects no more events, then it closes.
- A change to another session of the same agent is not a part of this change.
- The broker stream gives the lifecycle and log events of the agents.

### Claude server

The Claude server leaves voice_code. It becomes the separate project gustav_claude_server behind the Agent Broker. Voice Code knows it only as an agent of the broker.

### Deployment

- The launcher loop is removed. The Docker Compose file of voice_code defines the voice client, with the restart policy `unless-stopped`.
- The deployment follows the rule docker-deployment of the workspace. The service name is `gustav_voice_code`. It is the name of the image, the container, the Compose project and the app folder.
- The process runs as the service user `gustav`. The data is in the XDG folders of the service user, with the container layout of the rule.
- The project holds `Dockerfile`, `compose.yaml`, `prepare.sh` and `update.sh`. The compose file has `image:` and no `build:`.
- The deployment project of the host holds `deploy.sh`, the configuration files and the grants files of the voice client.
- The image holds the code. A restart of the container does not update the code.
- The container keeps the host network. It has no GPU device.
- voice_code finds the Agent Broker through `dependencies.txt`. The image build takes the client library and the schema from that folder.
- The client library has no default certificate. The local configuration of each host gives the certificate of the Agent Broker in `server.ca_file`.

### Secrets

gustav_voice_code uses no vault directly. vaultkeeper reads the vault `vault-gustav_voice_code` for it. The vault holds only the secrets of gustav_voice_code and shares no entry with another system. The login of the Agent Broker is a copy.

- The copy of the login of the Agent Broker has the entry name of the copies of the other clients of the Agent Broker.
- The TLS key of the old Claude server is deleted from the vault.
- The voice client gets each secret from the daemon vaultkeeper of the host, with `credentials.vaultkeeper`.
- The container mounts `/run/gustav` read-only. It has no vault and no vault tool.
- The project names no vault and no vault entry. The local configuration of the host names the vault and the entry of each secret.
- `vaultkeeper-grants.override.yaml` of the deployment project grants each pair of vault and entry.
- A host with no vault gives the secrets in environment variables.

`certtool` and the certificate file leave the component `common`.

### New default values

| Name | Default | Unit | Part | Meaning |
| --- | --- | --- | --- | --- |
| SEGMENTER_PROVIDER | `silero` | — | Voice client | Segmenter provider |
| AUDIO_SERVICE_URL | `http://127.0.0.1:38445` | — | Voice client | Address of the audio service |
| OWNER_IDENTITY | empty | — | Voice client | Speaker identity of the owner in the results of the audio service; empty means no check |
| AGENT | `claude` | — | Voice client | Default agent |
| AGENT_MODEL | `default` | — | Voice client | Model of a new session, for each agent; `default` means the DEFAULT_MODEL of the agent |
| TRANSCRIPTION_MODEL | `whisper-turbo-parakeet-combo` | — | Voice client | Configuration ID or alias of the audio service for each clip |
| CLIENT_ID | `voice_code` | — | Voice client | Client ID at the broker |
| WORKSPACE | `voice_code_workspace` | — | Voice client | Workspace of a new session, for each agent |

## Consequences

### Earlier decisions that change

| ADL entry | Earlier decision | After this ADR |
| --- | --- | --- |
| `20261003-55` | The voice client does all audio work | The audio service does speech to text |
| `20261003-60` | Only the voice client checks the allowed users | No change; the owner check by voice is added in the voice client |
| `20261003-61` | Clients authenticate to the server with basic authentication over HTTPS | The voice client authenticates to the Agent Broker |
| `20261027-02`, `20261027-03` | The launcher loop on the host builds and runs the containers | Docker Compose with a restart policy; a host script for the update |
| `20261027-23` | The build context comes from git archive | The build context also holds files of the Agent Broker |
| `20261003-54` | Split the system into a Claude server and a voice client | Voice Code holds only the voice client |
| `20261115-23` | Docker Compose runs the voice client and the Claude server | The Compose file of voice_code runs only the voice client |
| `20261115-03`, `20261115-04` | `model=auto` and the preferences by the length of the clip | TRANSCRIPTION_MODEL for each clip, with `priority` and `audio_preprocessing` |
| `20261115-06`, `20261115-07` | A denoiser provider before the speech to text | No denoiser in the voice client |
| `20261115-27` | The container reads a copy of the broker login from `vault-voice_code` | The container has no vault; the secrets come from vaultkeeper |

The proposed ADR [ADR-20261029-images_from_registry](ADR-20261029-images_from_registry.md) is rejected. This ADR removes the launcher in another way.

### Documents that change at acceptance

- DESIGN: sections 3 to 9 and 12. The API of section 6.1 and the schema of section 8.3 move to the Agent Broker.
- SRS: the requirements for the launcher (REQ-071 to REQ-075), the model download, the session control and the server restart. New requirements for the agent selection and the owner check. The requirement of the denoiser is removed.
- QAS: QAS-001 now includes the call to the audio service.
- The parts of DESIGN, SRS and QAS about the Claude server are removed.

### Gains

- A second agent needs no change in the voice client.
- voice_code holds only the voice client. Its tests cover only its direct dependencies.
- Another program can use the voice client through the API of voice_client, without Discord.
- The voice client loads no speech recognition model.
- The update of one service does not restart the others.

### Costs and risks

- More parts: a voice command passes the audio service, the broker and an agent.
- QAS-001 has a small margin. The combined configuration needs about 2.5 s for 30 s of speech. QAS-001 allows 3 s for 30 s of speech and keeps 2 s for 10 s.
- The secrets of the voice client depend on the daemon vaultkeeper of the host.
- The owner check does not work until the audio service gives speaker identities.
- Not tested: Discord voice with the new containers.

### Order of the implementation

The steps of voice_code. Other projects use the same step numbers for their own work.

1. No work in voice_code: the Agent Broker.
2. The agent API of the Claude server, before its move.
3. The removal of the Claude server from voice_code.
3b. The move into the group gustav: the names of the repository and of the vault on GitHub, the workspace path `projects/gustav/gustav_voice_code`, the components voice_client and discord_bot, the removal of `common`, the packages, the environment variables, the vault entries. The names on the host change in step 6. The API of voice_client, the audio conversion in discord_bot and the split of the configuration file come with step 4.
4. Voice client: the agent client. The system works again with one agent.
5. Voice client: the transcriber provider of the audio service. Deploy it together with the selection change of the audio service: the audio service has no model `auto`.
6. Deployment with Compose and the rule docker-deployment; secrets from vaultkeeper; removal of the launcher.
7. Voice client: the agent selection.
8. No work: the voice client has no denoiser.
9. Voice client: the owner check.
