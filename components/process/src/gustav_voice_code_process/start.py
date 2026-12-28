"""The start of the process: one voice client and each front end that the configuration turns on.

The process loads the configuration and the secrets one time, downloads the models and loads them one time.
Then it starts the web server with the console, and runs the front ends together. When one front end ends, it
stops the other front ends and ends with the exit code of that front end. A restart from the console ends the
process with the exit code 3: Docker starts it again.
"""
from __future__ import annotations

import asyncio
import signal
from collections.abc import Sequence

from gustav_voice_code_admin_console.console import AdminConsole
from gustav_voice_code_voice_client import gitinfo, logs
from gustav_voice_code_voice_client.client import VoiceClient, download_main as voice_download_main, prepare
from gustav_voice_code_voice_client.config import ConfigFile, as_str_list
from gustav_voice_code_voice_client.credentials import CredentialStore, Credentials
from gustav_voice_code_voice_client.frontend import RunningFrontEnd

from . import settings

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


async def run(client: VoiceClient, fronts: Sequence[tuple[str, RunningFrontEnd]], *,
              needs_web_server: bool = False) -> int:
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
        AdminConsole(client=client, restart=restart)
        await client.web.start(addresses=as_str_list("web.listen", client.values.get("web.listen")),
                               port=client.values.get_int("web.port"), needed=needs_web_server)
        code = await supervise(fronts=fronts)
        return RESTART if restarts else code
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await client.close()


def open_fronts(conf: ConfigFile, client: VoiceClient, creds: Credentials,
                store: CredentialStore) -> list[tuple[str, RunningFrontEnd]]:
    """Make each front end that the configuration turns on."""
    return [(front.name, front.open(client, creds, store)) for front in settings.enabled(conf=conf)]


def main() -> int:
    prepared = prepare(settings.load_for_start, settings.secret_refs)
    if prepared is None:
        return 1
    conf, creds, store = prepared

    async def start() -> int:
        client = VoiceClient(conf, creds, store, settings.applies_at_restart, check=settings.check)
        return await run(client=client, fronts=open_fronts(conf=conf, client=client, creds=creds, store=store),
                         needs_web_server=settings.needs_web_server(conf=conf))

    try:
        return asyncio.run(start())
    except KeyboardInterrupt:
        return 0
    except Exception:  # noqa: BLE001 - write the cause to the log, then let Docker restart
        log_watchdog.exception("The process stopped with an error")
        return 1


def download_main() -> int:
    """Only the model download, with the configuration of the process."""
    return voice_download_main(load=settings.load)
