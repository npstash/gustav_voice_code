# ADR-20261231-separate_component_configs: Each component has its own configuration file; the web server is a component; the guard settings leave the service

- SDD template version: 2
- ADL entry: `20261231-05` in [ADL.md](../ADL.md)
- Name: Nestor
- Commit: 554dfb635fee
- Status: Accepted

## Context

One process runs the components voice_client, discord_bot, livekit_bot, admin_console and process. At start, the process merges the default file `config/config.yaml` of each component into one configuration. One local file `local.yaml` holds the local values of all components. Each component can read each key. The console edits all keys in this one configuration.

This structure has these problems:

- A component reads keys of other components. livekit_bot reads `history.load` of voice_client. discord_bot uses `outputs.text.gap_s` in a section of voice_client. process reads `web.listen` and `web.port` of voice_client.
- A key in the wrong section can still have an effect, because all sections are in one namespace.
- The owner of a key is not clear. Only a comment in the default files and a table of the design give it.
- The web server is a part of voice_client. But the console and the login endpoint of livekit_bot add their pages to it, and process starts it.

The guard had two sources. The service configuration had `guard.enabled` and `guard.phrase`. The app set the guard on or off for its connection, and the user settings had the guard phrase of each user. discord_bot used the value of the service configuration.

## Decision

### Configuration files

- Each component has its own configuration: its committed default file `config/config.yaml` and its own local file. No component shares a file or a configuration object with another component.
- The local files are in the configuration folder of the process user, where `local.yaml` is now:

  | Component | Local file |
  | --- | --- |
  | voice_client | `voice_client.yaml` |
  | discord_bot | `discord.yaml` |
  | livekit_bot | `livekit.yaml` |
  | admin_console | `console.yaml` |
  | process | `process.yaml` |
  | web | `web.yaml` |

- The process does not read `local.yaml` any more.
- Each component reads and writes only its own files.
- A key that is not in the default file of the component is an unknown key. The component does not use it, as for each other unknown key today. No code reads, moves or converts an old key.
- process owns the section `frontends`. admin_console owns the section `console`.
- Each error message about a configuration value names the local file of its component.
- discord_bot keeps all its keys in the section `discord`, also `discord.guard_enabled` and `discord.watchdog`.
- A key that a front end reads from a section of the service moves into the file of that front end, e.g. `history.load` for livekit_bot and `outputs.text.gap_s` for discord_bot.

### Web component

- The web server moves out of voice_client into a new component `web`, with its own configuration and local file `web.yaml`.
- It stays in the same process.
- The console and the login endpoint of livekit_bot add their pages to it, as now.
- web owns WEB_TRUSTED_PROXIES. The address of a client comes from the web server.
- web owns the limit of the failed logins and its keys `login.*`. It counts the failed logins by address and by username, and blocks. voice_client keeps the check of the account and of the password. The login endpoint of livekit_bot and the login of the console go through the login path of web. A wrong current password at a change of the own password counts in the same limit.

### Process

- discord_bot and livekit_bot stay in the one process with the service. Each is a component with its own file.
- The components share only the start program (process) and the loaded speech models.
- General rule: an item that more than one component uses belongs to process. The voice service keeps only what belongs to its core work.
- process owns the log levels `logging.levels.*`. The components only write log lines. The console changes the levels through the configuration of process.
- process owns the vault `credentials.vault` and the socket of the credential daemon `credentials.socket`. It opens the one credential store and gives it to each component. Each component keeps the references of its own secrets.

### Guard

- The service configuration has no guard keys.
- The guard phrase is only a user setting. Its default `^agent(?P<command>.*)` is a part of the user settings.
- The guard on or off comes only from the front ends.
  - A connection starts with the guard off. The end of the connection turns it off.
  - The app sets it with its participant attribute. An attribute without a value keeps the last value of the connection.
  - discord_bot sets it with `discord.guard_enabled` of its own file. A change applies from the next utterance, with no restart.

### Keys that more than one component uses

- voice_client owns the model keys `models`, `host_models`, `vad.model` and the voices. process calls the check of the models of voice_client. discord_bot has no check of the models.
- voice_client owns SILENCE_TIMEOUT `segmenter.silence_timeout_ms`. discord_bot uses it through voice_client.
- A key that only a front end reads moves into the file of the front end: HISTORY_LOAD becomes `livekit.history.load`, and OUTPUT_GAP (text) becomes `discord.outputs.text.gap_s`. The same rule applies to a gap of the content channel of livekit_bot.

### Console

- Each component gives the console its own configuration, with its checks and its keys that apply at once.
- The console only changes values. It gives the whole changed configuration back to the component. The component checks it and writes its own local file. The console never writes a file of a component.

## Consequences

- Each component has a clear set of keys. A key in a wrong file or section has no effect.
- The deployment must split `local.yaml` into the files of the components. It must move `watchdog` to `discord.watchdog`. It must remove `guard`. The deployment projects change on a branch with the same name.
- The console must read and write more than one file. It must keep the comments of each file (REQ-103).
- The tests of the configuration change: one load for each component, and unknown keys for a key in the wrong file.
- The console reads and changes the configuration of more than one component, and needs the name of the component of each key.
- The login endpoint and the console depend on the component web.
- The SDD and the code show the decision in version 0.7.0, together with the guard part.
