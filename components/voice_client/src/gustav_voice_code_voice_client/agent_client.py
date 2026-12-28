"""The agents through the Agent Broker: the broker link of the process and the agent selection of a conversation.

``BrokerLink`` holds the one broker client of the process and reads the broker stream. ``AgentClient`` is the
agent selection of one conversation: its current agent, one agent session for each agent, and the current
agent chat of that agent session. It sends the commands with the delivery rules and gives the events of the
streams to its caller.
This module loads no front end library, no audio library and no model.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from gustav_agent_broker_client import (AgentInfo, AgentResult, AgentUnavailableError, BrokerError, Chat, ChatEvent,
                                        ChatInUseError, CommandMode, ErrorCode, ExistingChat,
                                        BrokerEvent, BrokerUnreachableError, BusyError,
                                        ConfigSetResult, ConfigValue, ConnectionState, Deletion, HttpBrokerClient,
                                        HttpSessionClient, InvalidEvent, LogEvent, ModelList, NewChat, NotFoundError, NoticeEvent,
                                        NoticeKind,
                                        ReplyEvent, Session, SessionClient, SessionEvent, SessionGoneError,
                                        SessionState, StateEvent, StatusEvent, UnauthorizedError,
                                        WorkspaceNotFoundError)
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.jsontypes import JsonValue, clean_text
from gustav_voice_code_voice_client.state import ConversationState

log = logs.get("server_client")

DELIVERY_TIMEOUT_S = 30.0      # DELIVERY_TIMEOUT
DELIVERY_NOTICE_S = 5.0        # DELIVERY_NOTICE_INTERVAL
RETRY_PAUSE_S = 1.0
OLD_SESSION_WAIT_S = 600.0     # the longest wait for the reply of an old session after a change of agent
DEFAULT_WORKSPACE = "default"                # DEFAULT_WORKSPACE: the workspace of the first chat of a user at an agent
DEFAULT_MODEL = "default"                    # AGENT_MODEL: the DEFAULT_MODEL of the agent
# The reason of a wait for each session state that the client knows.
STATE_REASONS: dict[SessionState | None, str] = {
    None: "unreachable", SessionState.STOPPED: "stopped", SessionState.WORKING: "busy"}
# A command goes out in these states. In stopped, the Agent Broker tries the session again with the command.
SEND_STATES = (SessionState.IDLE, SessionState.STOPPED)

type Event = SessionEvent | BrokerEvent
type EventHandler = Callable[[Event], Awaitable[None] | None]
type ConnectionHandler = Callable[[bool], Awaitable[None] | None]
type BrokerHandler = Callable[[BrokerEvent], Awaitable[None] | None]


def clean_event[T](event: T) -> T:
    """The event with texts that UTF-8 can hold: an agent can cut a text inside a character."""
    if isinstance(event, ReplyEvent):
        return dataclasses.replace(event, message=clean_text(text=event.message))
    if isinstance(event, (NoticeEvent, StatusEvent)):
        return dataclasses.replace(event, text=clean_text(text=event.text))
    if isinstance(event, LogEvent):
        return dataclasses.replace(event, message=clean_text(text=event.message))
    if isinstance(event, ChatEvent) and event.chat.title is not None:
        return dataclasses.replace(event, chat=dataclasses.replace(event.chat, title=clean_text(text=event.chat.title)))
    return event


class AgentClientError(RuntimeError):
    """A request to the Agent Broker failed."""


class AgentBusyError(AgentClientError):
    """The Agent Broker answered ``409`` ``busy``: a command of the session runs."""


class AgentChatInUseError(AgentClientError):
    """The Agent Broker answered ``409`` ``chat_in_use``: the chat is the current chat of another session."""


class AgentChatGoneError(AgentClientError):
    """The Agent Broker answered ``404`` for a selected chat: the chat is gone."""


class DeliveryFailed(AgentClientError):
    """A command did not go to the agent. ``reason``: unreachable, busy, stopped, refused or session_gone."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


KIT_FAILURES = (NoticeKind.COMMAND_FAILED, NoticeKind.COMMAND_DROPPED)
KITS_PLACEHOLDER = "{kits}"      # the place of the list of the agent kits in the kit command


def kit_name(url: str) -> str:
    """The name of an agent kit: the last part of its URL, without ``.git``."""
    return url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")


def kit_command_text(template: str, kits: Sequence[str]) -> str:
    """The kit command: the template with the list of the agent kits in place of ``{kits}``."""
    return template.strip().replace(KITS_PLACEHOLDER, "\n".join(f"- {kit_name(url=url)}: {url}" for url in kits))


@dataclass
class AgentSettings:
    """The service settings of a new session and of a new chat."""
    model: str = DEFAULT_MODEL
    models: dict[str, str] = field(default_factory=dict)
    system_prompt: str = ""                                   # the fixed part of the instructions of a session
    kits: tuple[str, ...] = ()                                # the git URLs of the agent kits
    kit_command_template: str = ""                            # the kit command, with {kits} for the list of kits

    @property
    def instructions(self) -> str:
        """The instructions of the voice client for the agent in a session: the fixed part."""
        return self.system_prompt.strip()

    @property
    def kit_command(self) -> str:
        """The kit command for each new chat. Empty without agent kits or without a template."""
        if not self.kits or not self.kit_command_template.strip():
            return ""
        return kit_command_text(template=self.kit_command_template, kits=self.kits)

    def model_of(self, agent: str) -> str:
        return self.models.get(agent, self.model)


async def _call[T](handler: Callable[[T], Awaitable[None] | None] | None, arg: T) -> None:
    if handler is None:
        return
    result = handler(arg)
    if asyncio.iscoroutine(result):
        await result


class BrokerLink:
    """The one broker client of the process and its broker stream.

    ``subscribe(handler)`` gives each event of the broker stream to the handler: the ``log`` events and the
    ``lifecycle`` notices of the agents. The other calls act on an agent by its name.
    """

    def __init__(self, broker: HttpBrokerClient):
        self.broker = broker
        self._handlers: list[BrokerHandler] = []
        self._task: asyncio.Task[None] | None = None

    @classmethod
    def http(cls, url: str, username: str, password: str, client_id: str,
             reconnect_s: float = 5.0) -> BrokerLink:
        return cls(broker=HttpBrokerClient(url, username, password, client_id, reconnect_interval=reconnect_s))

    def subscribe(self, handler: BrokerHandler) -> None:
        self._handlers.append(handler)

    def unsubscribe(self, handler: BrokerHandler) -> None:
        if handler in self._handlers:
            self._handlers.remove(handler)

    def start(self) -> None:
        """Start to read the broker stream. A second call does nothing."""
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._broker_events())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        await self.broker.close()

    async def dispatch(self, event: BrokerEvent) -> None:
        """Give one event of the broker stream to each handler."""
        for handler in list(self._handlers):
            await _call(handler, event)

    async def _broker_events(self) -> None:
        try:
            async for event in self.broker.events():
                if isinstance(event, InvalidEvent):
                    log.error("Broker event not correct: %s", event.error)
                    continue
                await self.dispatch(event=clean_event(event=event))
        except asyncio.CancelledError:
            raise
        except BrokerError as exc:
            log.error("The broker stream stops: %s", exc)

    # --- the agents ------------------------------------------------------------------------

    async def agents(self) -> list[AgentInfo]:
        return await _request(self.broker.list_agents())

    async def control(self, agent: str, action: str) -> AgentResult:
        """Start, stop or restart an agent."""
        calls = {"start": self.broker.start_agent, "stop": self.broker.stop_agent,
                 "restart": self.broker.restart_agent}
        if action not in calls:
            raise ValueError(f"unknown action {action}")
        return await _request(calls[action](agent))

    async def config(self, agent: str) -> list[ConfigValue]:
        return await _request(self.broker.get_config(agent))

    async def set_config(self, agent: str, key: str, value: JsonValue) -> ConfigSetResult:
        return await _request(self.broker.set_config(agent, key, value))

    async def models(self, agent: str) -> ModelList:
        """The models of an agent and its default model."""
        return await _request(self.broker.list_models(agent))

    async def chats(self, agent: str, user_id: str) -> list[Chat]:
        """The agent chats of a user at an agent."""
        return await _request(self.broker.list_chats(agent=agent, user_id=user_id))

    async def workspaces(self, agent: str, user_id: str) -> list[str]:
        """The workspaces of a user at an agent."""
        return await _request(self.broker.list_workspaces(agent=agent, user_id=user_id))

    async def delete_user(self, user_id: str) -> None:
        """Delete the sessions, the chats and the workspaces of a user at each agent.

        The Agent Broker repeats a deletion that an agent does not confirm. Raise AgentClientError when the Agent
        Broker does not accept the deletion for an agent: then call it again later.
        """
        for info in await self.agents():
            await _request(self.broker.delete_user(agent=info.name, user_id=user_id))

    async def deletions(self) -> list[Deletion]:
        """The deletions that an agent did not confirm yet."""
        return await _request(self.broker.list_deletions())

    async def drop_deletion(self, deletion_id: int) -> None:
        """Remove a deletion from the list of the Agent Broker: it does not repeat it any more."""
        await _request(self.broker.drop_deletion(deletion_id=deletion_id))

    async def delete_chat(self, agent: str, chat_id: str) -> Deletion | None:
        """Delete an agent chat at an agent. Give the open deletion when the agent did not confirm it yet: the
        Agent Broker repeats it. Raise AgentChatInUseError when a session has the chat, and AgentChatGoneError when
        the chat is gone."""
        try:
            return await self.broker.delete_chat(agent=agent, chat_id=chat_id)
        except ChatInUseError as exc:
            raise AgentChatInUseError(str(exc)) from exc
        except NotFoundError as exc:
            raise AgentChatGoneError(str(exc)) from exc
        except BrokerError as exc:
            raise AgentClientError(f"the chat {chat_id} was not deleted: {exc}") from exc


async def _request[R](call: Awaitable[R]) -> R:
    try:
        return await call
    except BrokerError as exc:
        raise AgentClientError(str(exc)) from exc


@dataclass(frozen=True)
class ChatDeletion:
    """The result of the deletion of an agent chat. ``replaced``: the new current chat, when the chat was the current
    one. ``waits``: the agent did not confirm the deletion yet, and the Agent Broker repeats it."""
    replaced: Chat | None
    waits: bool


class AgentClient:
    """The agent selection of one conversation: its current agent and its agent session through the Agent Broker.

    ``stored`` is the stored entry of the conversation. ``user_id`` is the user of each new session.
    ``first_agent()`` gives the agent of a conversation without a stored agent; ``default_agent`` takes its place
    when the Agent Broker does not have it. ``model(agent, models)`` gives the model of a new chat.
    ``on_event(event)`` gets each event of the session streams and of the broker stream.
    ``on_connection(connected)`` gets each change of the connection of the current session stream.
    """

    def __init__(
        self,
        link: BrokerLink,
        stored: ConversationState,
        default_agent: str,
        settings: Callable[[], AgentSettings],
        *,
        user_id: str,
        first_agent: Callable[[], str],
        model: Callable[[str, ModelList], str],
        on_event: EventHandler | None = None,
        on_connection: ConnectionHandler | None = None,
    ):
        self.link = link
        self.broker = link.broker
        self.stored = stored
        self.default_agent = default_agent
        self.settings = settings
        self.user_id = user_id
        self._first_agent = first_agent
        self._model = model
        self.on_event = on_event
        self.on_connection = on_connection
        self.on_change: Callable[[], None] | None = None   # the current agent, its state or its chat changed
        self.agent = default_agent
        self.session: SessionClient | None = None
        self.chat: Chat | None = None           # the current chat of the session; None while it is not known
        self._chat_changes = 0                  # counts each change of self.chat
        self.state: SessionState | None = None
        self.connected = False
        self._state_changed = asyncio.Condition()
        self._tasks: list[asyncio.Task[None]] = []
        self._session_task: asyncio.Task[None] | None = None
        self._session_lock = asyncio.Lock()
        # An old session client after a change of agent: set when its agent works no more.
        self._old_done: dict[int, asyncio.Event] = {}
        self._kit_chats: set[str] = set()       # the chats that got the kit command
        self._kit_commands: set[str] = set()    # the IDs of the kit commands
        self._kit_tasks: set[asyncio.Task[None]] = set()
        self._selecting: set[str] = set()        # the chats that this client selects now; they get no kit command
        # False: the user of the stored session is not known yet, e.g. the broker did not answer at the open.
        self._verified = True

    @property
    def session_id(self) -> str | None:
        """The ID of the session of the current agent, or None."""
        return self.session.session_id if self.session is not None else None

    def _set_chat(self, chat: Chat | None) -> None:
        self.chat = chat
        self._chat_changes += 1
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    @property
    def chat_id(self) -> str | None:
        """The ID of the current chat of the session of the current agent, or None."""
        return self.chat.id if self.chat is not None else None

    # --- lifecycle -------------------------------------------------------------------------

    async def start(self) -> None:
        """Take the stored current agent and open its session. Listen to the broker stream."""
        await self.stored.load()
        self.agent = self.stored.agent or await self._agent_of_new_conversation()
        self.link.unsubscribe(self._broker_event)      # a second start after a failure
        self.link.subscribe(self._broker_event)
        try:
            await self._open_session()
        except BrokerError as exc:
            # The bot runs also when the broker or the agent is not available. The next command tries again.
            log.warning("No session of the agent %s: %s", self.agent, exc)

    async def _agent_of_new_conversation(self) -> str:
        wanted = self._first_agent()
        try:
            names = {info.name for info in await self.broker.list_agents()}
        except BrokerError:
            return wanted                    # the open of the session gives the WARNING
        return wanted if wanted in names else self.default_agent

    async def close(self) -> None:
        for task in [*self._tasks, *self._kit_tasks, *([self._session_task] if self._session_task else [])]:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.link.unsubscribe(self._broker_event)
        if self.session is not None:
            with contextlib.suppress(BrokerError):
                await self.session.close()

    async def _broker_event(self, event: BrokerEvent) -> None:
        await _call(self.on_event, event)

    # --- sessions --------------------------------------------------------------------------

    async def _last_workspace(self, agent: str) -> str:
        """The workspace that the user used last at an agent; without a chat there, DEFAULT_WORKSPACE."""
        chats = await self.broker.list_chats(agent=agent, user_id=self.user_id)
        return max(chats, key=lambda chat: chat.last_modified).workspace if chats else DEFAULT_WORKSPACE

    async def _new_chat(self, agent: str, workspace: str | None = None) -> NewChat:
        """A new chat in a workspace, with the model of the user. The agent makes a folder that does not exist."""
        models = await self.broker.list_models(agent)
        return NewChat(workspace=workspace or await self._last_workspace(agent=agent),
                       model=self._model(agent, models), force=True)

    async def _new_session(self, agent: str, workspace: str | None = None) -> tuple[HttpSessionClient, Chat]:
        """Create a session of the user with a new chat. Store its ID. Give the session client and the chat."""
        settings = self.settings()
        chat = await self._new_chat(agent=agent, workspace=workspace)
        listener, owner = self._listener()
        session = await self.broker.create_session(agent=agent, user_id=self.user_id, chat=chat,
                                                   instructions=settings.instructions or None,
                                                   on_connection=listener)
        owner.append(session)
        self.stored.sessions[agent] = session.session_id
        await self.stored.save()
        if session.created is None:
            raise AgentClientError(f"the Agent Broker gave no session for {session.session_id}")
        current = session.created.chat
        log.info("New session %s of the agent %s for the user %s: chat %s, workspace %s, model %s", session.session_id,
                 agent, self.user_id, current.id, current.workspace, current.model)
        return session, current

    async def _open_session(self, force_new: bool = False, workspace: str | None = None) -> bool:
        """Open the session client of the current agent: the stored session, or a new one with a chat in
        ``workspace``, else in the workspace that the user used last.

        Return True if a new session was created.
        """
        async with self._session_lock:
            agent = self.agent
            stored = None if force_new else self.stored.sessions.get(agent)
            session: SessionClient
            chat: Chat | None = None
            verified = True
            if stored is not None:
                listener, owner = self._listener()
                session = self.broker.session(agent, stored, on_connection=listener)
                owner.append(session)
                log.info("Session %s of the agent %s", stored, agent)
                info = await self._send_instructions(session=session)
                verified = info is not None
                if info is not None and info.user_id != self.user_id:
                    # Two users never share an agent session: the session of the other user is gone for this one.
                    log.warning("The session %s of the agent %s belongs to the user %s, not to the user %s: "
                                "it is deleted and a new session starts", stored, agent, info.user_id, self.user_id)
                    await self._delete_foreign(session=session)
                    stored = None
                chat = info.chat if info is not None and stored is not None else None
                if chat is not None:
                    log.info("Current chat %s of the session %s: workspace %s, model %s", chat.id, stored,
                             chat.workspace, chat.model)
            if stored is None:
                session, chat = await self._new_session(agent=agent, workspace=workspace)
            self.session = session
            self._verified = verified
            self._set_chat(chat=chat)
            await self._set_state(None)
            self._session_task = asyncio.get_running_loop().create_task(self._session_events(session))
            if session.connection_state != ConnectionState.CLOSED:
                # The state of the new session: it can connect before it is current, or be down.
                self._connection_changed(state=session.connection_state)
            if stored is None and chat is not None:
                self._start_kits(chat=chat)
            return stored is None

    async def _delete_foreign(self, session: SessionClient) -> None:
        """Delete a stored session of another user at the agent. Its chat stays there."""
        self.stored.sessions.pop(session.agent, None)
        await self.stored.save()
        with contextlib.suppress(BrokerError):
            await session.close()
        try:
            await self.broker.delete_session(agent=session.agent, session_id=session.session_id)
        except BrokerError as exc:
            log.warning("The session %s of the agent %s was not deleted: %s", session.session_id, session.agent, exc)

    async def _replace_foreign(self, session: SessionClient, user_id: str) -> None:
        """The current session belongs to another user: delete it and create a new one."""
        if session is not self.session:
            return
        log.warning("The session %s of the agent %s belongs to the user %s, not to the user %s: "
                    "it is deleted and a new session starts", session.session_id, session.agent, user_id, self.user_id)
        self.session = None
        self.connected = False
        self._set_chat(chat=None)
        await self._set_state(None)
        await self._delete_foreign(session=session)
        try:
            await self._open_session(force_new=True)
        except BrokerError as exc:
            log.warning("No new session of the agent %s: %s", self.agent, exc)

    async def _verify(self, session: SessionClient) -> None:
        """Read the user of a stored session that the open could not read. Replace a session of another user.

        Raise BrokerError while the broker does not answer. No event of the session and no command goes
        through before.
        """
        if self._verified or session is not self.session:
            return
        info = await self.broker.get_session(agent=session.agent, session_id=session.session_id)
        if session is not self.session:
            return
        if info.user_id != self.user_id:
            await self._replace_foreign(session=session, user_id=info.user_id)
        else:
            self._verified = True

    async def _wait_verified(self, session: SessionClient) -> bool:
        """Wait until the user of the session is known. False: the session is not the current one any more."""
        while not self._verified and session is self.session:
            try:
                await self._verify(session=session)
            except NotFoundError:
                await self._session_gone(session=session)
            except BrokerError as exc:
                log.warning("The user of the session %s is not known: %s", session.session_id, exc)
                await asyncio.sleep(RETRY_PAUSE_S)
        return session is self.session

    async def _send_instructions(self, session: SessionClient) -> Session | None:
        """Give the instructions to a stored session. The agent applies them only when they differ.

        Give the session with its current chat. If the setting fails, read the session. Give None if the
        session is gone or not readable: the stream reader handles a gone session.
        """
        try:
            return await session.set_settings(instructions=self.settings().instructions)
        except NotFoundError as exc:
            log.warning("The session %s of the agent %s is not found: %s", session.session_id, session.agent, exc)
            return None
        except BrokerError as exc:
            log.warning("The instructions of the session %s of the agent %s are not set: %s", session.session_id,
                        session.agent, exc)
        return await self._read_session(session=session)

    async def _read_session(self, session: SessionClient) -> Session | None:
        """Read a session with its current chat. Give None if the read fails."""
        try:
            return await self.broker.get_session(agent=session.agent, session_id=session.session_id)
        except BrokerError as exc:
            log.warning("The session %s of the agent %s is not readable: %s", session.session_id, session.agent, exc)
            return None

    async def _refresh_chat(self, session: SessionClient) -> None:
        """Read the current chat after a connect of the session stream: a connect gives no ``chat`` event."""
        changes = self._chat_changes
        info = await self._read_session(session=session)
        if info is not None and info.user_id != self.user_id:
            await self._replace_foreign(session=session, user_id=info.user_id)
            return
        # A newer chat from a select answer, an event or an open wins over this answer.
        if info is not None and session is self.session and changes == self._chat_changes \
                and info.chat.id != self.chat_id:
            self._set_chat(chat=info.chat)
            log.info("Current chat %s of the session %s: workspace %s, model %s", info.chat.id, session.session_id,
                     info.chat.workspace, info.chat.model)

    async def new_chat(self, workspace: str | None = None) -> Chat:
        """Make a new chat the current chat of the session of the current agent. Give the new chat.

        ``workspace`` None: the workspace of the current chat. The session and its stream stay. The earlier chat
        stays at the agent. Raise AgentBusyError while a command runs: nothing changes. If the session is gone,
        a new session with a new chat starts.
        """
        session: SessionClient | None = None
        workspace = workspace or (self.chat.workspace if self.chat is not None else None)
        try:
            # A session that is created here has a new chat already.
            if self.session is None and await self._open_session(workspace=workspace) and self.chat is not None:
                return self.chat
            session = await self.ensure_session()
            info = await session.select_chat(chat=await self._new_chat(agent=session.agent, workspace=workspace))
        except BusyError as exc:
            if exc.error is ErrorCode.BUSY:
                raise AgentBusyError(f"the agent {self.agent} works on a command: {exc}") from exc
            raise AgentClientError(f"no new chat of the agent {self.agent}: {exc}") from exc
        except WorkspaceNotFoundError as exc:
            raise AgentClientError(f"no new chat of the agent {self.agent}: {exc}") from exc
        except NotFoundError:
            if session is not None:
                await self._session_gone(session=session, workspace=workspace)
            async with self._session_lock:     # wait for a new session that the stream reader makes
                pass
            if self.session is None or self.chat is None:
                raise AgentClientError(f"no new session of the agent {self.agent}") from None
            return self.chat
        except BrokerError as exc:
            raise AgentClientError(f"no new chat of the agent {self.agent}: {exc}") from exc
        if session is self.session:
            self._set_chat(chat=info.chat)
            self._start_kits(chat=info.chat)
        return info.chat

    # --- agent kits ------------------------------------------------------------------------

    def is_kit_command(self, command_id: str | None) -> bool:
        """True if the command is a kit command of this client. Its reply is not a reply to the user."""
        return command_id in self._kit_commands

    def _start_kits(self, chat: Chat) -> None:
        """Send the kit command to a new chat of the current session. Each chat gets it one time."""
        text = self.settings().kit_command
        if not text or chat.id in self._kit_chats:
            return
        self._kit_chats.add(chat.id)
        command_id = str(uuid.uuid4())
        self._kit_commands.add(command_id)
        task = asyncio.get_running_loop().create_task(self._send_kits(chat=chat, command_id=command_id, text=text))
        self._kit_tasks.add(task)
        task.add_done_callback(self._kit_tasks.discard)

    async def _send_kits(self, chat: Chat, command_id: str, text: str) -> None:
        """Send the kit command. It waits while the agent is busy. A failure gives a WARNING and no retry."""
        try:
            await self.send_command(text=text, mode=CommandMode.TEXT.value, on_queued=lambda waiting: None,
                                    command_id=command_id)
        except AgentClientError as exc:
            log.warning("The kit command of the chat %s of the agent %s was not sent: %s", chat.id, chat.agent, exc)
            return
        log.info("Kit command %s sent to the chat %s of the agent %s", command_id, chat.id, chat.agent)

    async def ensure_session(self) -> SessionClient:
        if self.session is None:
            await self._open_session()
        if self.session is not None:
            await self._verify(session=self.session)
        if self.session is None:
            raise AgentClientError("no session")
        return self.session

    async def _session_gone(self, session: SessionClient, workspace: str | None = None) -> None:
        """The stored session is gone: create a new one, if it is still the current session."""
        if session is not self.session:
            return
        log.warning("The session %s of the agent %s is gone; a new session starts", session.session_id, session.agent)
        self.stored.sessions.pop(session.agent, None)
        await self.stored.save()
        self.session = None
        self._set_chat(chat=None)
        await self._set_state(None)
        try:
            await self._open_session(force_new=True, workspace=workspace)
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
        if connected and self.session is not None:
            loop.create_task(self._refresh_chat(session=self.session))
        if not connected:
            loop.create_task(self._set_state(None))

    async def _session_events(self, session: SessionClient) -> None:
        try:
            async for event in session.events():
                if isinstance(event, InvalidEvent):
                    log.error("Event not correct: %s", event.error)
                    continue
                if session is self.session and not await self._wait_verified(session=session):
                    return                      # the session of another user: no event of it goes through
                event = clean_event(event=event)
                if session is self.session and isinstance(event, StateEvent):
                    await self._set_state(event.state)
                if session is self.session and isinstance(event, ChatEvent):
                    earlier = self.chat
                    self._set_chat(chat=event.chat)
                    # A newer chat that this client did not select: the agent made it, e.g. after /clear. The event
                    # of a select of this client can come before the answer to the select.
                    if earlier is not None and event.chat.id != earlier.id and event.chat.id not in self._selecting \
                            and event.chat.created_at > earlier.created_at:
                        self._start_kits(chat=event.chat)
                if isinstance(event, NoticeEvent) and event.kind in KIT_FAILURES \
                        and self.is_kit_command(command_id=event.command_id):
                    log.warning("The kit command %s of the agent %s failed: %s", event.command_id, event.agent,
                                event.text)
                self._log_event(event)
                await _call(self.on_event, event)
                done = self._old_done.get(id(session))
                if done is not None and isinstance(event, StateEvent) and event.state != SessionState.WORKING:
                    done.set()      # the old session expects no more events
        except asyncio.CancelledError:
            raise
        except SessionGoneError:
            await self._session_gone(session)
        except UnauthorizedError as exc:
            log.error("The session stream stops: %s", exc)
        except BrokerError as exc:
            log.error("The session stream stops: %s", exc)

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
        elif isinstance(event, ChatEvent):
            log.info("Current chat of the session %s of %s: %s, workspace %s", event.session, event.agent,
                     event.chat.id, event.chat.workspace)

    async def _set_state(self, state: SessionState | None) -> None:
        async with self._state_changed:
            changed, self.state = self.state != state, state
            self._state_changed.notify_all()
        if changed:
            self._changed()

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
        self.stored.agent = name
        await self.stored.save()
        self.session, self._session_task = None, None
        self._set_chat(chat=None)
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
        command_id: str | None = None,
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

        ``command_id`` gives the ID of a kit command. Each other command waits first, for ``timeout_s`` at
        most, until the kit commands of this client are sent: a new chat gets its kit command first.
        """
        if command_id is None:
            kits = [task for task in self._kit_tasks if not task.done()]
            if kits:
                await asyncio.wait(kits, timeout=timeout_s)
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
        session: SessionClient | None = None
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
            if session is not None:
                await self._session_gone(session=session)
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
        return await self.link.agents()

    # --- the agent chats -------------------------------------------------------------------

    async def chats(self, limit: int) -> list[Chat]:
        """The agent chats of the user at the current agent: the last changed first, at most ``limit``."""
        chats = await self.link.chats(agent=self.agent, user_id=self.user_id)
        return sorted(chats, key=lambda chat: chat.last_modified, reverse=True)[:limit]

    async def workspaces(self) -> list[str]:
        """The workspaces of the user at the current agent, the one of the current chat first."""
        names = await self.link.workspaces(agent=self.agent, user_id=self.user_id)
        current = self.chat.workspace if self.chat is not None else None
        return sorted(names, key=lambda name: (name != current, name))

    async def select_chat(self, chat_id: str) -> Chat:
        """Make an existing chat the current chat of the session of the current agent. Give the chat.

        The session and its stream stay. Raise AgentBusyError while a command runs, AgentChatInUseError when
        another session has the chat, and AgentChatGoneError when the chat is gone: nothing changes.
        """
        self._selecting.add(chat_id)
        try:
            session = await self.ensure_session()
            info = await session.select_chat(chat=ExistingChat(chat=chat_id))
        except ChatInUseError as exc:
            raise AgentChatInUseError(str(exc)) from exc
        except BusyError as exc:
            if exc.error is ErrorCode.BUSY:
                raise AgentBusyError(f"the agent {self.agent} works on a command: {exc}") from exc
            raise AgentClientError(f"the chat {chat_id} was not selected: {exc}") from exc
        except NotFoundError as exc:
            raise AgentChatGoneError(str(exc)) from exc
        except BrokerError as exc:
            raise AgentClientError(f"the chat {chat_id} was not selected: {exc}") from exc
        finally:
            self._selecting.discard(chat_id)
        if session is self.session:
            self._set_chat(chat=info.chat)
        return info.chat

    async def delete_chat(self, chat_id: str) -> ChatDeletion:
        """Delete an agent chat of the user at the current agent.

        For the current chat, a new chat first becomes the current chat as in ``new_chat``. Raise AgentBusyError
        while a command runs, AgentChatInUseError when another session has the chat, and AgentChatGoneError when
        the chat is gone: the chat stays.
        """
        if chat_id != self.chat_id and self.state == SessionState.WORKING:
            # The Agent Broker deletes a chat that is not current also while a command runs.
            raise AgentBusyError(f"the agent {self.agent} works on a command")
        replaced = await self.new_chat() if chat_id == self.chat_id else None
        deletion = await self.link.delete_chat(agent=self.agent, chat_id=chat_id)
        return ChatDeletion(replaced=replaced, waits=deletion is not None)


__all__ = ["AgentBusyError", "AgentChatGoneError", "AgentChatInUseError", "AgentClient", "AgentClientError",
           "AgentSettings", "BrokerLink", "ChatDeletion", "DEFAULT_MODEL", "DEFAULT_WORKSPACE", "DeliveryFailed", "Event",
           "LogEvent", "NoticeEvent", "ReplyEvent", "StatusEvent", "StateEvent"]
