"""Command-line mode of the voice client.

Read one command from each line of standard input. Send it with the mode text to the current
agent of the conversation of the command-line mode, through the Agent Broker. Print each event as one line: the event type, a space, the JSON
body. Load no Discord library, no audio library and no model. Print no log lines.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator, Callable
from typing import Protocol

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.credentials import (CredentialStore, CredentialStoreError, Credentials, from_config,
                                                        open_store)
from gustav_voice_code_voice_client.jsontypes import JsonValue

from . import settings
from .agent_client import (AgentClient, AgentClientError, Event, NoticeEvent, ReplyEvent, event_body, event_name)
from .state import conversation_key

FRONT_END = "cli"              # the front end ID of the command-line mode
CONNECT_TIMEOUT_S = 15.0
END_KINDS = ("command_failed", "command_dropped", "lifecycle")


class UserOf(Protocol):
    """Gives the user of the front end at the Agent Broker from the configuration. Raises ConfigError."""

    def __call__(self, conf: cfg.ConfigFile) -> str: ...


def format_event(event: str, body: JsonValue) -> str:
    return f"{event} {json.dumps(body, ensure_ascii=False, separators=(',', ':'))}"


async def stdin_lines() -> AsyncIterator[str]:
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            return
        yield line


def make_client(conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore, user: str,
                on_event: Callable[[Event], None] | None = None) -> AgentClient:
    """The agent selection of the conversation of the command-line mode: the same rules as each conversation."""
    return AgentClient.http(
        conf.get_str("server.url"),
        store.get_secret(vault=creds.vault, system=creds.broker_username.system, key=creds.broker_username.key),
        store.get_secret(vault=creds.vault, system=creds.broker_password.system, key=creds.broker_password.key),
        conf.get_str("server.client_id"), settings.ca_file(conf.get_str("server.ca_file")), settings.STATE_FILE,
        conf.get_str("agents.default"), lambda: settings.agent_settings(conf.get_str, conf.get), user=user,
        conversation=conversation_key(front_end=FRONT_END, user=user),
        reconnect_s=conf.get_float("server.reconnect_s"), on_event=on_event)


async def run(
    conf: cfg.ConfigFile,
    creds: Credentials,
    store: CredentialStore,
    lines: AsyncIterator[str],
    out: Callable[[str], None],
    err: Callable[[str], None],
    user: str,
    command_timeout_s: float | None = None,
    client: AgentClient | None = None,
) -> int:
    finished: dict[str, asyncio.Event] = {}

    def on_event(event: Event) -> None:
        if isinstance(event, (NoticeEvent, ReplyEvent)) and event.agent != agent_client.agent:
            return
        out(format_event(event_name(event), event_body(event)))
        command_id = getattr(event, "command_id", None)
        if isinstance(command_id, str) and command_id and (
                isinstance(event, ReplyEvent) or (isinstance(event, NoticeEvent) and event.kind in END_KINDS)):
            # The end can come before send_command returns, for example after a retry.
            finished.setdefault(command_id, asyncio.Event()).set()

    agent_client = client or make_client(conf=conf, creds=creds, store=store, user=user)
    agent_client.on_event = on_event
    await agent_client.start()
    code = 0
    try:
        try:
            await agent_client.wait_state(lambda s: s is not None, CONNECT_TIMEOUT_S)
        except asyncio.TimeoutError:
            err(f"error the agent {agent_client.agent} at {conf.get_str('server.url')} is not reachable")
            return 1
        async for line in lines:
            text = line.strip()
            if not text:
                continue
            try:
                command_id = await agent_client.send_command(text, "text")
            except AgentClientError as exc:
                err(f"error {exc}")
                code = 1
                continue
            done = finished.setdefault(command_id, asyncio.Event())
            try:
                await asyncio.wait_for(done.wait(), command_timeout_s)
            except asyncio.TimeoutError:
                err(f"error no answer to the command {command_id}")
                code = 1
        return code
    finally:
        await agent_client.close()


def main(load: Callable[[], cfg.ConfigFile], user: UserOf) -> int:
    """Run the command-line mode. The front end that starts it gives its configuration and its user."""
    logs.setup({}, None, settings.COMPONENTS)
    logs.add_handler(logging.NullHandler())
    try:
        conf = load()
        settings.ca_file(conf.get_str("server.ca_file"))
        user_id = user(conf=conf)
        creds = from_config(conf)
        store = open_store(creds)
    except (cfg.ConfigError, CredentialStoreError) as exc:
        print(f"error {exc}", file=sys.stderr)
        return 1

    def out(text: str) -> None:
        print(text, flush=True)

    def err(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    try:
        return asyncio.run(run(conf=conf, creds=creds, store=store, lines=stdin_lines(), out=out, err=err,
                               user=user_id))
    except KeyboardInterrupt:
        return 0
