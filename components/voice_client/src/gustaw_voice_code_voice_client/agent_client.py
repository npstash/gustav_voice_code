"""The agent client: the agents through the Agent Broker.

It holds the broker client, the current agent and one session for each agent. It sends the
commands with the delivery rules and gives the events of the streams to its caller.
This module loads no Discord library, no audio library and no model.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import enum
import json
import os
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from gustaw_agent_broker_client import (AgentInfo, AgentResult, AgentUnavailableError, BrokerClient, BrokerError,
                                        CommandMode,
                                        BrokerEvent, BrokerTlsError, BrokerUnreachableError, BusyError,
                                        ConfigSetResult, ConfigValue, ConnectionState, HttpBrokerClient,
                                        InvalidEvent, LogEvent, NotFoundError, NoticeEvent, ReplyEvent,
                                        SessionClient, SessionEvent, SessionGoneError, SessionState, StateEvent,
                                        StatusEvent, UnauthorizedError)
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.jsontypes import JsonValue

log = logs.get("server_client")

DELIVERY_TIMEOUT_S = 30.0      # DELIVERY_TIMEOUT
DELIVERY_NOTICE_S = 5.0        # DELIVERY_NOTICE_INTERVAL
RETRY_PAUSE_S = 1.0
OLD_SESSION_WAIT_S = 600.0     # the longest wait for the reply of an old session after a change of agent
DEFAULT_WORKSPACE = "voice_code_workspace"   # only this workspace gets force at the creation of a session
DEFAULT_MODEL = "default"                    # AGENT_MODEL: the DEFAULT_MODEL of the agent
# The reason of a wait for each session state that the client knows.
STATE_REASONS: dict[SessionState | None, str] = {
    None: "unreachable", SessionState.STOPPED: "stopped", SessionState.WORKING: "busy"}
# A command goes out in these states. In stopped, the Agent Broker tries the session again with the command.
SEND_STATES = (SessionState.IDLE, SessionState.STOPPED)

type Event = SessionEvent | BrokerEvent
type EventHandler = Callable[[Event], Awaitable[None] | None]
type ConnectionHandler = Callable[[bool], Awaitable[None] | None]


EVENT_NAMES: dict[type[object], str] = {StateEvent: "state", StatusEvent: "status", ReplyEvent: "reply",
                                NoticeEvent: "notice", LogEvent: "log"}


def event_name(event: Event) -> str:
    """The type of an event in the message schema, e.g. reply."""
    return EVENT_NAMES[type(event)]


def event_body(event: Event) -> dict[str, JsonValue]:
    """The fields of an event as JSON values. Enums give their value, times give ISO 8601."""
    body: dict[str, JsonValue] = {}
    for key, value in dataclasses.asdict(event).items():
        if isinstance(value, enum.Enum):
            body[key] = value.value
        elif isinstance(value, datetime.datetime):
            body[key] = value.isoformat()
        elif value is None or isinstance(value, (str, int, float, bool)):
            body[key] = value
        else:
            body[key] = str(value)
    return body


class AgentClientError(RuntimeError):
    """A request to the Agent Broker failed."""


class DeliveryFailed(AgentClientError):
    """A command did not go to the agent. ``reason``: unreachable, busy, stopped, refused or session_gone."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


KITS_FOLDER = ".agent_kits"      # the folder of the workspace into which the agent clones a kit


def kit_name(url: str) -> str:
    """The name of an agent kit: the last part of its URL, without ``.git``."""
    return url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")


def instructions_text(system_prompt: str, kits: Sequence[str]) -> str:
    """The instructions of a session: the fixed part, then the steps for the agent kits."""
    parts = [system_prompt.strip()] if system_prompt.strip() else []
    if kits:
        lines = [
            "Agent kits. An agent kit is a git repository with rules for agents in its file AGENTS.md.",
            "At the start of the session, before the first answer, do these steps for each kit of the list:",
            "1. If the workspace holds the kit already, e.g. as a folder or a git submodule, use that copy.",
            f"2. Else clone the kit into the folder {KITS_FOLDER}/<name> of the workspace. If this folder exists, "
            "update it with git pull.",
            "3. Read the file AGENTS.md of the kit. Apply its rules in this session.",
            "Kits:",
            *(f"- {kit_name(url)}: {url}" for url in kits),
        ]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


@dataclass
class AgentSettings:
    """The settings of a new session: the workspace and the model of each agent."""
    workspace: str = DEFAULT_WORKSPACE
    model: str = DEFAULT_MODEL
    workspaces: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    system_prompt: str = ""                                   # the fixed part of the instructions of a session
    kits: tuple[str, ...] = ()                                # the git URLs of the agent kits

    @property
    def instructions(self) -> str:
        """The instructions of the voice client for the agent in a session: the fixed part, then the agent kits."""
        return instructions_text(self.system_prompt, self.kits)

    def workspace_of(self, agent: str) -> str:
        return self.workspaces.get(agent, self.workspace)

    def model_of(self, agent: str) -> str:
        return self.models.get(agent, self.model)


class StateFile:
    """The current agent and one session ID for each agent, in one JSON file."""

    def __init__(self, path: Path):
        self.path = path
        self.agent: str | None = None
        self.sessions: dict[str, str] = {}

    def load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data: JsonValue = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("The state file %s is not readable: %s; it starts empty", self.path, exc)
            return
        if not isinstance(data, dict):
            log.warning("The state file %s holds no object; it starts empty", self.path)
            return
        agent = data.get("agent")
        self.agent = agent if isinstance(agent, str) and agent else None
        sessions = data.get("sessions")
        if isinstance(sessions, dict):
            self.sessions = {k: v for k, v in sessions.items() if isinstance(v, str) and v}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        body: dict[str, JsonValue] = {"agent": self.agent, "sessions": dict(self.sessions)}
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)


async def _call[T](handler: Callable[[T], Awaitable[None] | None] | None, arg: T) -> None:
    if handler is None:
        return
    result = handler(arg)
    if asyncio.iscoroutine(result):
        await result


class AgentClient:
    """The current agent and its session through the Agent Broker.

    ``on_event(event)`` gets each event of the session streams and of the broker stream.
    ``on_connection(connected)`` gets each change of the connection of the current session stream.
    """

    def __init__(
        self,
        broker: BrokerClient,
        state_file: StateFile,
        default_agent: str,
        settings: Callable[[], AgentSettings],
        *,
        on_event: EventHandler | None = None,
        on_connection: ConnectionHandler | None = None,
    ):
        self.broker = broker
        self.state_file = state_file
        self.default_agent = default_agent
        self.settings = settings
        self.on_event = on_event
        self.on_connection = on_connection
        self.agent = default_agent
        self.session: SessionClient | None = None
        self.state: SessionState | None = None
        self.connected = False
        self._state_changed = asyncio.Condition()
        self._tasks: list[asyncio.Task[None]] = []
        self._session_task: asyncio.Task[None] | None = None
        self._session_lock = asyncio.Lock()
        # An old session client after a change of agent: set when its agent works no more.
        self._old_done: dict[int, asyncio.Event] = {}

    @classmethod
    def http(cls, url: str, username: str, password: str, client_id: str, cert_file: Path, state_path: Path,
             default_agent: str, settings: Callable[[], AgentSettings], *, reconnect_s: float = 5.0,
             on_event: EventHandler | None = None, on_connection: ConnectionHandler | None = None) -> AgentClient:
        broker = HttpBrokerClient(url, username, password, client_id, cert_file=cert_file,
                                  reconnect_interval=reconnect_s)
        return cls(broker, StateFile(state_path), default_agent, settings,
                   on_event=on_event, on_connection=on_connection)

    @property
    def session_id(self) -> str | None:
        """The ID of the session of the current agent, or None."""
        return self.session.session_id if self.session is not None else None

    # --- lifecycle -------------------------------------------------------------------------

    async def start(self) -> None:
        """Take the current agent of the state file and open its session. Start the broker stream."""
        self.state_file.load()
        self.agent = self.state_file.agent or self.default_agent
        self._tasks.append(asyncio.get_running_loop().create_task(self._broker_events()))
        try:
            await self._open_session()
        except BrokerError as exc:
            # The bot runs also when the broker or the agent is not available. The next command tries again.
            log.warning("No session of the agent %s: %s", self.agent, exc)

    async def close(self) -> None:
        for task in [*self._tasks, *([self._session_task] if self._session_task else [])]:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self.broker.close()

    # --- sessions --------------------------------------------------------------------------

    async def _new_session(self, agent: str) -> SessionClient:
        settings = self.settings()
        workspace = settings.workspace_of(agent)
        model = settings.model_of(agent)
        if model == DEFAULT_MODEL:
            model = (await self.broker.list_models(agent)).default
        listener, owner = self._listener()
        session = await self.broker.create_session(agent, workspace, model, force=workspace == DEFAULT_WORKSPACE,
                                                   instructions=settings.instructions or None,
                                                   on_connection=listener)
        owner.append(session)
        self.state_file.sessions[agent] = session.session_id
        self.state_file.save()
        log.info("New session %s of the agent %s: workspace %s, model %s", session.session_id, agent, workspace, model)
        return session

    async def _open_session(self, force_new: bool = False) -> None:
        """Open the session client of the current agent: the stored session, or a new one."""
        async with self._session_lock:
            agent = self.agent
            stored = None if force_new else self.state_file.sessions.get(agent)
            if stored is not None:
                listener, owner = self._listener()
                session = self.broker.session(agent, stored, on_connection=listener)
                owner.append(session)
                log.info("Session %s of the agent %s", stored, agent)
                await self._send_instructions(session)
            else:
                session = await self._new_session(agent)
            self.session = session
            await self._set_state(None)
            self._session_task = asyncio.get_running_loop().create_task(self._session_events(session))

    async def _send_instructions(self, session: SessionClient) -> None:
        """Give the instructions to a stored session. The agent applies them only when they differ."""
        try:
            await session.set_settings(instructions=self.settings().instructions)
        except BrokerError as exc:
            log.warning("The instructions of the session %s of the agent %s are not set: %s", session.session_id,
                        session.agent, exc)

    async def new_session(self) -> str:
        """Start a new session of the current agent. The earlier session stays at the agent. Return the new ID."""
        old, old_task, old_state = self.session, self._session_task, self.state
        self.session, self._session_task = None, None
        if old is not None:
            asyncio.get_running_loop().create_task(self._close_old(old, old_task, old_state))
        try:
            await self._open_session(force_new=True)
        except BrokerError as exc:
            raise AgentClientError(f"no new session of the agent {self.agent}: {exc}") from exc
        if self.session is None:
            raise AgentClientError("no session")
        return self.session.session_id

    async def ensure_session(self) -> SessionClient:
        if self.session is None:
            await self._open_session()
        if self.session is None:
            raise AgentClientError("no session")
        return self.session

    async def _session_gone(self, session: SessionClient) -> None:
        """The stored session is gone: create a new one, if it is still the current session."""
        if session is not self.session:
            return
        log.warning("The session %s of the agent %s is gone; a new session starts", session.session_id, session.agent)
        self.state_file.sessions.pop(session.agent, None)
        self.state_file.save()
        self.session = None
        await self._set_state(None)
        try:
            await self._open_session(force_new=True)
        except BrokerError as exc:
            log.warning("No new session of the agent %s: %s", self.agent, exc)

    def _listener(self) -> tuple[Callable[[ConnectionState], None], list[SessionClient]]:
        """A connection listener for one session client. Only the client of the current session counts.

        The caller puts the session client into the returned list after it makes the client.
        """
        owner: list[SessionClient] = []

        def listen(state: ConnectionState) -> None:
            if owner and owner[0] is self.session and state != ConnectionState.CLOSED:
                self._connection_changed(state)
        return listen, owner

    def _connection_changed(self, state: ConnectionState) -> None:
        connected = state == ConnectionState.CONNECTED
        if connected == self.connected:
            return
        self.connected = connected
        log.info("Session stream %s", "connected" if connected else state.value)
        loop = asyncio.get_running_loop()
        loop.create_task(_call(self.on_connection, connected))
        if not connected:
            loop.create_task(self._set_state(None))

    async def _session_events(self, session: SessionClient) -> None:
        try:
            async for event in session.events():
                if isinstance(event, InvalidEvent):
                    log.error("Event not correct: %s", event.error)
                    continue
                if session is self.session and isinstance(event, StateEvent):
                    await self._set_state(event.state)
                self._log_event(event)
                await _call(self.on_event, event)
                done = self._old_done.get(id(session))
                if done is not None and isinstance(event, StateEvent) and event.state != SessionState.WORKING:
                    done.set()      # the old session expects no more events
        except asyncio.CancelledError:
            raise
        except SessionGoneError:
            await self._session_gone(session)
        except (UnauthorizedError, BrokerTlsError) as exc:
            log.error("The session stream stops: %s", exc)
        except BrokerError as exc:
            log.error("The session stream stops: %s", exc)

    async def _broker_events(self) -> None:
        try:
            async for event in self.broker.events():
                if isinstance(event, InvalidEvent):
                    log.error("Broker event not correct: %s", event.error)
                    continue
                await _call(self.on_event, event)
        except asyncio.CancelledError:
            raise
        except BrokerError as exc:
            log.error("The broker stream stops: %s", exc)

    @staticmethod
    def _log_event(event: SessionEvent) -> None:
        if isinstance(event, StateEvent):
            log.debug("State of %s: %s", event.agent, event.state)
        elif isinstance(event, StatusEvent):
            log.info("Status of %s: %s", event.agent, event.text)
        elif isinstance(event, ReplyEvent):
            log.info("Reply of %s (%s): %s", event.agent, event.language, event.message)
        elif isinstance(event, NoticeEvent):
            log.info("Notice of %s (%s, %s): %s", event.agent, event.kind, event.language, event.text)

    async def _set_state(self, state: SessionState | None) -> None:
        async with self._state_changed:
            self.state = state
            self._state_changed.notify_all()

    async def wait_state(self, check: Callable[[SessionState | None], bool],
                         timeout: float | None = None) -> SessionState | None:
        async def wait() -> SessionState | None:
            async with self._state_changed:
                await self._state_changed.wait_for(lambda: check(self.state))
                return self.state
        return await asyncio.wait_for(wait(), timeout)

    # --- change of agent -------------------------------------------------------------------

    async def select_agent(self, name: str) -> None:
        """Make ``name`` the current agent. Keep the old session client until it expects no more events."""
        names = [a.name for a in await self.broker.list_agents()]
        if name not in names:
            raise AgentClientError(f"no agent {name}; the agents are {', '.join(names) or 'none'}")
        if name == self.agent:
            return
        old, old_task, old_state = self.session, self._session_task, self.state
        self.agent = name
        self.state_file.agent = name
        self.state_file.save()
        self.session, self._session_task = None, None
        log.info("The current agent is %s", name)
        if old is not None:
            asyncio.get_running_loop().create_task(self._close_old(old, old_task, old_state))
        try:
            await self._open_session()
        except BrokerError as exc:
            log.warning("No session of the agent %s: %s", name, exc)

    async def _close_old(self, session: SessionClient, task: asyncio.Task[None] | None,
                         state: SessionState | None) -> None:
        """The old session client stays while its agent works: the reply of the open command comes on it.

        It closes when its agent reports a state other than working, or after OLD_SESSION_WAIT_S.
        """
        if state == SessionState.WORKING and task is not None:
            done = self._old_done.setdefault(id(session), asyncio.Event())
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(done.wait(), OLD_SESSION_WAIT_S)
            self._old_done.pop(id(session), None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await session.close()

    # --- commands --------------------------------------------------------------------------

    async def send_command(
        self,
        text: str,
        mode: str,
        on_wait: Callable[[str], None] | None = None,
        on_queued: Callable[[bool], None] | None = None,
        timeout_s: float = DELIVERY_TIMEOUT_S,
        notice_s: float = DELIVERY_NOTICE_S,
    ) -> str:
        """Send one command to the current session. Return its ID.

        Send only when the session reports idle or stopped. Try again until ``timeout_s`` ends. A retry
        sends the same command with the same ID. ``on_wait(reason)`` is called every
        ``notice_s`` while the command waits. At the end of ``timeout_s``, raise DeliveryFailed
        with the last reason. A 404 for the command raises DeliveryFailed("session_gone"): the
        command is not sent to the new session.

        With ``on_queued``, a busy session does not count: the command waits in a queue with no
        time limit. ``on_queued(True)`` is called when the command starts to wait for the busy
        session, ``on_queued(False)`` when it stops. If the reason changes from busy, a new
        ``timeout_s`` starts.
        """
        command_id = str(uuid.uuid4())
        progress: dict[str, str] = {"reason": "unreachable", "detail": ""}

        async def notices() -> None:
            elapsed = 0.0
            while elapsed + notice_s < timeout_s:
                await asyncio.sleep(notice_s)
                elapsed += notice_s
                log.info("Command %s waits: %s", command_id, progress["reason"])
                if on_wait is not None:
                    on_wait(progress["reason"])

        while True:
            ticker = asyncio.create_task(notices()) if on_wait is not None else None
            try:
                result = await asyncio.wait_for(
                    self._deliver(command_id, text, mode, progress, on_queued is not None), timeout_s)
            except asyncio.TimeoutError:
                raise DeliveryFailed(progress["reason"], progress["detail"]) from None
            finally:
                if ticker is not None:
                    ticker.cancel()
            if result == "busy":
                log.info("Command %s waits in the queue: the agent is busy", command_id)
                if on_queued is not None:
                    on_queued(True)
                try:
                    result = await self._deliver_queued(command_id, text, mode, progress)
                finally:
                    if on_queued is not None:
                        on_queued(False)
            if result == "sent":
                log.info("Command sent %s (%s) to %s: %s", command_id, mode, self.agent, text)
                return command_id

    async def _post(self, command_id: str, text: str, mode: str, progress: dict[str, str]) -> str:
        """Send the command one time. Return "sent", "busy" or "unreachable"."""
        try:
            session = await self.ensure_session()
            await session.send_command(command_id, text, CommandMode(mode))
        except BusyError as exc:
            progress.update(reason="busy", detail=str(exc))
            return "busy"
        except (AgentUnavailableError, BrokerUnreachableError) as exc:
            log.warning("No answer to command %s: %s", command_id, exc)
            progress.update(reason="unreachable", detail=str(exc))
            return "unreachable"
        except NotFoundError as exc:
            if self.session is not None:
                await self._session_gone(self.session)
            raise DeliveryFailed("session_gone", str(exc)) from None
        except BrokerError as exc:
            raise DeliveryFailed("refused", str(exc)) from None
        return "sent"

    async def _deliver(self, command_id: str, text: str, mode: str, progress: dict[str, str],
                       stop_on_busy: bool) -> str:
        """Try until the command is sent. With ``stop_on_busy``, return "busy" when the agent is busy."""
        while True:
            if self.session is None:
                with contextlib.suppress(BrokerError):
                    await self.ensure_session()
                if self.session is None:
                    progress["reason"] = "unreachable"
                    await asyncio.sleep(RETRY_PAUSE_S)
                    continue
            if self.state not in SEND_STATES:
                progress["reason"] = STATE_REASONS.get(self.state, "busy")
                if stop_on_busy and progress["reason"] == "busy":
                    return "busy"
                with contextlib.suppress(asyncio.TimeoutError):
                    await self.wait_state(lambda s: s in SEND_STATES, RETRY_PAUSE_S)
                continue
            result = await self._post(command_id, text, mode, progress)
            if result == "sent" or (result == "busy" and stop_on_busy):
                return result
            if result == "busy":
                with contextlib.suppress(asyncio.TimeoutError):
                    await self.wait_state(lambda s: s not in SEND_STATES, RETRY_PAUSE_S)
            else:
                if self.state == SessionState.STOPPED:
                    progress["reason"] = "stopped"
                await asyncio.sleep(RETRY_PAUSE_S)

    async def _deliver_queued(self, command_id: str, text: str, mode: str, progress: dict[str, str]) -> str:
        """Wait while the agent is busy, then send. Return "sent", or "other" for another reason."""
        while True:
            if self.state == SessionState.WORKING:
                await self.wait_state(lambda s: s != SessionState.WORKING)
                continue
            if self.state not in SEND_STATES:
                progress["reason"] = STATE_REASONS.get(self.state, "busy")
                return "other"
            result = await self._post(command_id, text, mode, progress)
            if result != "busy":
                return "sent" if result == "sent" else "other"
            with contextlib.suppress(asyncio.TimeoutError):
                await self.wait_state(lambda s: s not in SEND_STATES, RETRY_PAUSE_S)

    # --- the current agent -----------------------------------------------------------------

    async def agents(self) -> list[AgentInfo]:
        return await self._request(self.broker.list_agents())

    async def agent_info(self) -> AgentInfo | None:
        return next((a for a in await self.agents() if a.name == self.agent), None)

    async def control(self, action: str) -> AgentResult:
        """Start, stop or restart the current agent."""
        calls = {"start": self.broker.start_agent, "stop": self.broker.stop_agent,
                 "restart": self.broker.restart_agent}
        if action not in calls:
            raise ValueError(f"unknown action {action}")
        return await self._request(calls[action](self.agent))

    async def config(self) -> list[ConfigValue]:
        return await self._request(self.broker.get_config(self.agent))

    async def set_config(self, key: str, value: JsonValue) -> ConfigSetResult:
        return await self._request(self.broker.set_config(self.agent, key, value))

    @staticmethod
    async def _request[R](call: Awaitable[R]) -> R:
        try:
            return await call
        except BrokerError as exc:
            raise AgentClientError(str(exc)) from exc


__all__ = ["AgentClient", "AgentClientError", "AgentSettings", "DeliveryFailed", "Event", "event_body", "event_name", "LogEvent", "NoticeEvent",
           "ReplyEvent", "StateFile", "StatusEvent", "StateEvent"]
