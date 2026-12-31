"""The start of the process: one voice client and each front end that the configuration turns on.

The process loads the configuration and the secrets one time, downloads the models and loads them one time.
Then it starts the web server with the console, and runs the front ends together. When one front end ends, it
stops the other front ends and ends with the exit code of that front end. A restart from the console ends the
process with the exit code 3: Docker starts it again.
"""
from __future__ import annotations

import asyncio
import logging
import signal
import sys
from collections.abc import Callable, Sequence

from gustav_voice_code_admin_console.console import AdminConsole
from gustav_voice_code_voice_client import credentials, gitinfo, logs
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.client import VoiceClient, fetch_models
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.credentials import CredentialStore, CredentialStoreError, SecretRef
from gustav_voice_code_web.settings import Web, open_web

from . import settings
from .frontends import RunningFrontEnd

log_watchdog = logs.get("watchdog")

RESTART = 3                  # the exit code that asks Docker for a restart
RESTART_WAIT_S = 1.0         # the browser gets the answer of the console before the web server stops
STOP_TIMEOUT_S = 15.0        # the longest wait for a front end to stop


async def supervise(fronts: Sequence[tuple[str, RunningFrontEnd]]) -> int:
    """Run the front ends together. When one ends, stop the others. Return the exit code of the first end;
    1 if it ended with an error."""
    loop = asyncio.get_running_loop()
    tasks = {loop.create_task(front.run()): (name, front) for name, front in fronts}
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    code = 0
    for task in done:
        name, _ = tasks[task]
        error = task.exception()
        if error is not None:
            log_watchdog.error("The front end %s stopped with an error", name, exc_info=error)
            code = code or 1
        else:
            log_watchdog.info("The front end %s ended with the exit code %d", name, task.result())
            code = code or task.result()
    for task in pending:
        name, front = tasks[task]
        log_watchdog.info("The front end %s stops", name)
        try:
            await asyncio.wait_for(front.stop(), STOP_TIMEOUT_S)
            await asyncio.wait_for(task, STOP_TIMEOUT_S)
        except asyncio.TimeoutError:
            task.cancel()
        except Exception:  # noqa: BLE001 - the process ends: the log has the cause
            log_watchdog.exception("The front end %s did not stop", name)
    return code


async def run(client: VoiceClient, web: Web, configs: settings.Configurations,
              fronts: Sequence[tuple[str, RunningFrontEnd]], *, needs_web_server: bool = False) -> int:
    """Load the models one time, start the voice client and the web server with the console, and run the front ends
    until one ends. Return the exit code. ``needs_web_server``: no front end can work without the web server."""
    # After the front ends are made: the start line goes also to their log handlers, e.g. the log channel.
    log_watchdog.info("Voice client starts, version %s, front ends %s", gitinfo.version(settings.COMPONENT),
                      ", ".join(name for name, _ in fronts))
    await asyncio.to_thread(client.load_models)
    await client.start()
    loop = asyncio.get_running_loop()
    restarts = False

    def stop_fronts() -> None:
        for _, front in fronts:
            loop.create_task(front.stop())

    def terminate() -> None:
        """SIGTERM, e.g. of a deploy: each front end stops cleanly, e.g. livekit_bot leaves its rooms."""
        log_watchdog.info("The process got SIGTERM: the front ends stop")
        stop_fronts()

    def restart() -> None:
        """A restart from the console: each front end stops cleanly."""
        nonlocal restarts
        restarts = True
        loop.call_later(RESTART_WAIT_S, stop_fronts)

    loop.add_signal_handler(signal.SIGTERM, terminate)
    try:
        AdminConsole(client=client, web_server=web, configs=configs.all(), levels=configs.process, own=configs.console,
                     restart=restart)
        await web.start(values=configs.web.values, needed=needs_web_server)
        code = await supervise(fronts=fronts)
        return RESTART if restarts else code
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await web.close()
        await client.close()


def open_fronts(configs: settings.Configurations, client: VoiceClient, web: Web,
                store: CredentialStore) -> list[tuple[str, RunningFrontEnd]]:
    """Make each front end that the configuration turns on."""
    return [(front.name, front.open(client=client, config=configs.fronts[front.name], web=web, store=store, vault=configs.vault))
            for front in configs.enabled()]


def _setup_logs(configs: settings.Configurations | None) -> None:
    levels = configs.process.conf.get_str_map(settings.LEVELS) if configs is not None else {}
    logs.setup(levels=levels, log_file=settings.LOG_FILE, components=voice_settings.COMPONENTS)


def log_unknown_keys(configs: settings.Configurations) -> None:
    """Write each key of a local file that is no key of its component to the log: e.g. a key in the file of another
    component. The component does not use it."""
    for config in configs.all():
        for key in config.conf.unknown_keys:
            log_watchdog.warning("%s: the key %s is no configuration key of %s; the value is not used",
                                 config.conf.shown_path, key, config.name)


def _service_refs(configs: settings.Configurations) -> list[SecretRef]:
    return list(credentials.from_config(conf=configs.service.conf, vault=configs.vault).refs())


def prepare(load: Callable[[], settings.Configurations] = settings.load_for_start,
            refs: Callable[[settings.Configurations], list[SecretRef]] = settings.secret_refs, *,
            handler: logging.Handler | None = None) -> tuple[settings.Configurations, CredentialStore] | None:
    """Load the configuration of each component, set up the logs, open the credential store with the secrets of
    ``refs`` and fetch the models. None: the start failed. ``handler``: one more log handler."""
    try:
        configs = load()
    except ConfigError as exc:
        _setup_logs(configs=None)
        log_watchdog.error("Configuration: %s", exc)
        return None
    _setup_logs(configs=configs)
    if handler is not None:
        logs.add_handler(handler=handler)
    log_unknown_keys(configs=configs)
    try:
        store = credentials.open_store(socket=configs.process.values.get_str(settings.SOCKET_KEY),
                                       vault=configs.vault, refs=refs(configs))
    except CredentialStoreError as exc:
        log_watchdog.error("Start failed: %s", exc)
        return None
    creds = credentials.from_config(conf=configs.service.conf, vault=configs.vault)
    if fetch_models(conf=configs.service.conf, creds=creds, store=store) != 0:
        return None
    return configs, store


def main() -> int:
    prepared = prepare()
    if prepared is None:
        return 1
    configs, store = prepared

    async def start() -> int:
        service = configs.service
        client = VoiceClient(conf=service.conf, creds=credentials.from_config(conf=service.conf, vault=configs.vault),
                             store=store, at_restart=service.at_restart)
        web = open_web(values=configs.web.values, users=client.users)
        return await run(client=client, web=web, configs=configs,
                         fronts=open_fronts(configs=configs, client=client, web=web, store=store),
                         needs_web_server=settings.needs_web_server(configs=configs))

    try:
        return asyncio.run(start())
    except KeyboardInterrupt:
        return 0
    except Exception:  # noqa: BLE001 - write the cause to the log, then let Docker restart
        log_watchdog.exception("The process stopped with an error")
        return 1


def download_main() -> int:
    """Only the model download, with the configuration of the process and the secrets of voice_client."""
    return 0 if prepare(load=settings.load, refs=_service_refs, handler=logging.StreamHandler(sys.stdout)) else 1
