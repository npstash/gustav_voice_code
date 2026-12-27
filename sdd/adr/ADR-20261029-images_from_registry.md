# ADR-20261029-images_from_registry: Run the containers from a local image registry on the target machine

- SDD template version: 2
- ADL entry: n/a
- Name: Nestor
- Commit: b5dfed22cc44
- Status: Rejected

## Context

Each part has a launcher on the host ([DESIGN.md](../DESIGN.md), section 9.5; [SRS.md](../SRS.md), REQ-071 to REQ-075). The launcher is a Bash loop:

1. Get the latest commit of the current branch (`git pull --ff-only`).
2. Build the image from the committed code (`git archive`, `docker compose build`).
3. Run the container (`docker compose run --rm`).
4. Act on the exit code: 0 stops, RESTART_EXIT_CODE (3) starts again at once, another code starts again after CRASH_RESTART_DELAY (10 s).

On the target machine the launchers do not run as systemd units now. They run as detached processes. The start units (`deployment/install_units.sh`) are not installed.

### Problem found

Commit `b5dfed2` added the commit date and the commit subject to the start line. The launcher passes them to the build as build arguments. After the commit, the start line of the voice client showed `version b5dfed22cc44 unknown`.

The cause:

- The launchers started at 2026-10-28 11:05, before the change.
- Bash reads the function `build()` one time, when the script starts. A later `git pull` changes `launcher.sh` on disk, but not the loop that runs.
- The old `build()` gave only `VOICE_CODE_COMMIT`. The new `compose.yaml` set the two new build arguments to empty values.
- The image has no git data, thus the code cannot use `git log` as a fallback.

A manual restart of both launchers on 2026-10-29 corrected the start line. The problem occurs again after each change of `launcher.sh`.

An option to correct this in the launcher is: after each pull, if `launcher.sh` changed, the launcher starts itself again with `exec`. The user did not select this option. The user wants to examine a different model instead.

### Requirement of the user

- A Docker image registry on the target machine.
- Images are built on the target machine and pushed to the registry.
- A different process pulls the images from the registry and runs the containers, also at boot.
- The launcher does not start the containers directly.

### Facts

- dockerd starts containers at boot and after a crash, with a restart policy, e.g. `restart: unless-stopped`. The service `docker.service` must be enabled.
- dockerd does not pull a newer image itself. A different process must pull the image and make the container again.
- Docker accepts a registry at `localhost` without TLS. A push from a different machine needs TLS, or `insecure-registries` in `daemon.json`. That is a change to the OS of the target machine.
- The original Watchtower (`containrrr/watchtower`) is archived. Only forks continue it. Watchtower needs the Docker socket, which gives root access to the host.

## Roles and options

| Role | Options |
| --- | --- |
| Registry | `registry:2` (CNCF Distribution) as a container on the target machine, at `localhost:5000`, with a volume for the data. |
| Builder: git → image → registry | (a) A systemd timer on the target machine: `git pull`; if the commit is new, build, tag with the commit ID, push. (b) A GitHub Actions self-hosted runner on the target machine: build on each push to `main`. (c) A build on the development PC and a push through the LAN. |
| Runner: start at boot, start again after a crash | (a) dockerd: Compose services with a restart policy, `docker.service` enabled. (b) A systemd unit for each part: it pulls the latest image, then runs the container in the foreground. `Restart=` of systemd starts it again. The launcher loops are removed. |
| Updater: registry → new container | (a) The builder runs `docker compose pull` and `docker compose up -d` after the push. (b) A Watchtower fork: it polls the registry and makes the containers again. (c) Podman instead of Docker: Quadlet units and `podman auto-update` with a systemd timer. |

### Evaluation

| Option | Advantages | Disadvantages |
| --- | --- | --- |
| Builder (a), timer | No third-party software. All code in the repository. | A delay of one timer period after a push. |
| Builder (b), self-hosted runner | A build at each push, no polling. | The runner runs code of the repository with access to Docker. One more service to install and update. |
| Builder (c), development PC | No build load on the target machine. | A manual step. TLS or `insecure-registries` is necessary. |
| Runner (a), dockerd | No more units. Native to Docker. | A restart by dockerd uses the same container and image. It does not pull. |
| Runner (b), systemd unit | Each start pulls the latest image. `systemctl restart` is the manual restart. Exit code 0 stops the unit. | One unit for each part. One restart delay for all exit codes. |
| Updater (a), in the builder | No third-party software. No container with the Docker socket. | The builder script has more steps. |
| Updater (b), Watchtower fork | Ready to use. It has an HTTP API to start an update. | Third-party software from a fork. It needs the Docker socket. |
| Updater (c), Podman | Native to systemd. Auto-update is a part of Podman. | Docker is replaced. The images, Compose file, scripts and documents change. |

## Effects on the current design

- **Exit codes (REQ-073).** A Docker restart policy cannot do the current behaviour. `on-failure` stops at exit code 0 and starts again at each other code. Docker uses its own increasing delay, not CRASH_RESTART_DELAY (10 s).
- **Restart with the latest code (REQ-074, Restart bot and Restart server).** A restart of a container uses the same image. To get the latest code, the bot must start the builder or the updater, e.g. with a trigger file or an HTTP call.
- **New code only at a restart (REQ-074).** Now a push does not restart a container. An updater that makes the containers again after each new image changes this behaviour. It can stop a command of Claude Code that runs.
- **Latest code at start (REQ-071) and launcher output (REQ-075).** The builder takes these functions. The runner starts the last image in the registry.
- **Version in the start line.** The build can also add OCI labels: `org.opencontainers.image.revision` and `org.opencontainers.image.created`. The environment variables of the start line can stay. No long-time script stays, thus the problem of the old launcher code does not occur.
- **One host.** If the build and the run are on the target machine only, the local image store and `docker compose up -d` give the same function. The registry adds a history of tagged images, a rollback to an earlier tag, and the pull model.
- **Documents.** SRS.md REQ-071 to REQ-075, DESIGN.md section 9, INSTRUCTIONS.md, `deployment/` and `compose.yaml` change.

## User decisions

- B5: a push does not restart a container. A container uses a new image only in these cases:
  - At boot.
  - At each new start of the containers, for each reason: a restart from the command line, or from the bot menu.

### Effects of B5

- No updater replaces a container after a new image. The updater options of B2 all do that, thus B2 is closed: no updater.
- The builder only builds and pushes. It does not start or stop a container.
- Each start must pull the latest image first. A restart policy of dockerd uses the same image, thus it does not agree with B5. Runner (b), a systemd unit, agrees with B5.
- A start after a crash is also a new start. It also uses the latest image.

## Suggested setup

- Registry: `registry:2` on the target machine, at `localhost:5000`.
- Builder: a systemd timer on the target machine (B1 a). It builds and pushes only.
- Runner: a systemd unit for each part (runner b). At each start: `docker compose pull`, then `docker compose run --rm` in the foreground. The units start at boot.
- Updater: none (B5).
- Restart with the latest code: the bot writes a trigger; the builder runs at once; then the container stops with RESTART_EXIT_CODE (3) (B3 a).

This setup adds no third-party software and no container with the Docker socket. All parts stay in the repository.

## Open questions

| ID | Question | Options | Suggestion |
| --- | --- | --- | --- |
| B1 | Where does the builder run? | (a) systemd timer on the target machine. (b) GitHub self-hosted runner on the target machine. (c) Development PC, push through the LAN. | a |
| B2 | Which updater? | Closed by B5: no updater. | — |
| B3 | What does "Restart with the latest code" from Discord do? | (a) The bot writes a trigger; the builder runs at once. (b) Restart only starts the container again; new code comes only from the timer. | a |
| B4 | Which exit code behaviour? | (a) systemd `Restart=on-failure`: 0 stops; each other code starts again after one delay, CRASH_RESTART_DELAY (10 s). RESTART_EXIT_CODE (3) also waits. (b) Keep 0, RESTART_EXIT_CODE (3) and other codes exactly, with a small wrapper script in the unit. | a |
| B5 | When does a new image replace a running container? | Closed: see "User decisions". | — |
| B6 | Which runner? | (a) A systemd unit for each part, with a pull at each start. (b) dockerd restart policies, with a pull only at boot and at a manual restart; a crash restart uses the same image. | a |

## Decision

Proposed: run the containers from a local image registry on the target machine. A builder builds the images on the target machine and pushes them to the registry. A push does not restart a container. Each start of a container, at boot or for a different reason, uses the latest image in the registry. The launcher loops are removed. The open questions B1, B3, B4 and B6 set the details.

## Consequences

To be completed when the open questions are closed.
