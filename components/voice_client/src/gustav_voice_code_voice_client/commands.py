"""The commands of a conversation: one list for each front end, with the choices of each command.

A front end shows the catalog and runs a command. A command without a next step gives only lines. A command
with a next step gives its choices: the front end runs the command again with the number of a choice and,
for a choice that needs it, a value. The choice 0 is Back. A global command acts on the process or on an
agent for all conversations: only an administrator gets it.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from gustav_agent_broker_client import AgentInfo, Chat, ConfigValue

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs, settings
from gustav_voice_code_voice_client.agent_client import (AgentBusyError, AgentChatGoneError, AgentChatInUseError,
                                                         AgentClient, AgentClientError)
from gustav_voice_code_voice_client.jsontypes import JsonValue

STATUS, START_AGENT, STOP_AGENT, RESTART_AGENT, RESTART_BOT = (
    "status", "start_agent", "stop_agent", "restart_agent", "restart_bot")
AGENT, LOG_LEVELS, CONFIGURATION, SERVER_CONFIGURATION, NEW_CHAT, CHATS, DELETE_CHAT = (
    "agent", "log_levels", "configuration", "server_configuration", "new_chat", "chats", "delete_chat")
INPUT_NONE, INPUT_TEXT = "none", "text"
BACK_NUMBER = 0
DELETE_CHAT_NUMBER = 12
CONFIRM_NUMBER = 1


@dataclass(frozen=True)
class Command:
    """A command of the list. ``is_global``: it acts on the process or on an agent for all conversations."""
    id: str
    number: int
    title: str
    is_global: bool


@dataclass(frozen=True)
class Choice:
    """A choice of the next step of a command.

    ``current``: the current value, e.g. of a configuration key. ``note``: a short note about the choice, e.g.
    when a change applies. ``input``: ``none`` when the choice alone runs the step, ``text`` when the step
    needs a value.
    """
    number: int
    label: str
    current: str | None = None
    note: str | None = None
    input: str = INPUT_NONE


@dataclass(frozen=True)
class CommandOutput:
    """The output of one run: the lines, and the choices of the next step. No choices: the command ended."""
    command: str
    lines: list[str] = field(default_factory=list)
    choices: list[Choice] = field(default_factory=list)


class CommandError(Exception):
    """A command run that the conversation refuses."""


class UnknownCommand(CommandError):
    """The command is not in the list."""


class UnknownChoice(CommandError):
    """The choice is not a choice of the last output of the command."""


class NotAllowed(CommandError):
    """A global command of a user that is not an administrator."""


CATALOG = (
    Command(id=STATUS, number=1, title="Status", is_global=False),
    Command(id=START_AGENT, number=2, title="Start agent", is_global=True),
    Command(id=STOP_AGENT, number=3, title="Stop agent", is_global=True),
    Command(id=RESTART_AGENT, number=4, title="Restart agent", is_global=True),
    Command(id=RESTART_BOT, number=5, title="Restart bot", is_global=True),
    Command(id=AGENT, number=6, title="Agent", is_global=False),
    Command(id=LOG_LEVELS, number=7, title="Log levels", is_global=True),
    Command(id=CONFIGURATION, number=8, title="Edit configuration", is_global=True),
    Command(id=SERVER_CONFIGURATION, number=9, title="Server configuration", is_global=True),
    Command(id=NEW_CHAT, number=10, title="New chat", is_global=False),
    Command(id=CHATS, number=11, title="Chats", is_global=False),
    Command(id=DELETE_CHAT, number=DELETE_CHAT_NUMBER, title="Delete chat", is_global=False),
)
AGENT_ACTIONS = {START_AGENT: "start", STOP_AGENT: "stop", RESTART_AGENT: "restart"}
BACK = Choice(number=BACK_NUMBER, label="Back")
CONFIRM_DELETE = Choice(number=CONFIRM_NUMBER, label="Delete")


def _pairs(values: list[ConfigValue]) -> list[tuple[str, JsonValue]]:
    """(key, value) of each configuration value of the agent."""
    return [(v.key, v.value) for v in values]


def _show(value: JsonValue) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def chat_title(chat: Chat) -> str:
    """The title of an agent chat for a list; a chat without a title shows its ID."""
    return chat.title or chat.id


class Commands:
    """The commands of one conversation. They act on its agent selection, on the agents and on the
    configuration.

    ``status()`` gives the status lines of the process and of the conversation. ``restart()`` asks for the
    restart of the process. ``at_restart(key)`` tells if a configuration key applies only after a restart.
    ``check(conf)`` raises ConfigError for a configuration that stops the next start. ``administrator()``
    tells if the user gets the global commands. ``chat_list_max()`` gives the most agent chats of a list.
    """

    def __init__(self, *, agents: AgentClient, conf: cfg.ConfigFile, status: Callable[[], list[str]],
                 restart: Callable[[], None], at_restart: Callable[[str], bool] = lambda key: True,
                 check: Callable[[cfg.ConfigFile], None] = lambda conf: None,
                 administrator: Callable[[], bool] = lambda: True, chat_list_max: Callable[[], int] = lambda: 20):
        self._agents = agents
        self._conf = conf
        self._status_lines = status
        self._restart = restart
        self._at_restart = at_restart
        self._check = check
        self._administrator = administrator
        self._chat_list_max = chat_list_max
        self._components = settings.COMPONENTS
        self._last: dict[str, list[Choice]] = {}      # the choices of the last output of each command
        self._agent_list: list[AgentInfo] = []
        self._server_keys: list[tuple[str, JsonValue]] = []
        self._server_levels: dict[str, str] | None = None   # None: the agent did not answer
        self._chat_list: list[Chat] = []
        self._delete_list: list[Chat] = []
        self._delete_target: Chat | None = None     # the agent chat that waits for the confirmation
        self._delete_agent = ""                     # the agent of the list of Delete chat

    # --- the list -------------------------------------------------------------------------------

    def catalog(self) -> list[Command]:
        """The commands of the conversation. A user that is not an administrator gets no global command."""
        return [c for c in CATALOG if self._administrator() or not c.is_global]

    def check(self, command: str, choice: int | None = None) -> Command:
        """The command of an ID. Raise UnknownCommand, NotAllowed or UnknownChoice for a run that is refused."""
        found = next((c for c in CATALOG if c.id == command), None)
        if found is None:
            raise UnknownCommand(f"There is no command {command}.")
        if found.is_global and not self._administrator():
            raise NotAllowed(f"The command {found.title} needs an administrator.")
        if choice is not None and choice not in {c.number for c in self._last.get(command, [])}:
            raise UnknownChoice(f"There is no entry {choice}.")
        return found

    async def run(self, command: str, choice: int | None = None, value: str | None = None) -> CommandOutput:
        """Run a command, or the next step of a command with a choice and its value."""
        self.check(command=command, choice=choice)
        try:
            lines, choices = await self._run(command=command, choice=choice, value=value or "")
        except AgentClientError as exc:
            lines, choices = [f"Agent Broker: {exc}"], (self._last.get(command, []) if choice is not None else [])
        self._last[command] = choices
        return CommandOutput(command=command, lines=lines, choices=choices)

    async def _run(self, command: str, choice: int | None, value: str) -> tuple[list[str], list[Choice]]:
        if choice == BACK_NUMBER:
            if command == DELETE_CHAT:
                self._delete_target = None
            return [], []
        if command == STATUS:
            return await self._status(), []
        if command in AGENT_ACTIONS:
            result = await self._agents.control(AGENT_ACTIONS[command])
            return [f"Agent {result.agent}: container {result.container_state}"], []
        if command == RESTART_BOT:
            self._restart()
            return ["The bot restarts."], []
        if command == AGENT:
            return await self._agent(choice=choice, name=value.strip())
        if command == LOG_LEVELS:
            return await self._levels(choice=choice, level=value.strip())
        if command == CONFIGURATION:
            return self._config(choice=choice, text=value)
        if command == SERVER_CONFIGURATION:
            return await self._server_config(choice=choice, text=value)
        if command == NEW_CHAT:
            return await self._new_chat(), []
        if command == DELETE_CHAT:
            return await self._delete_chat(choice=choice)
        return await self._chats(choice=choice)

    # --- status -----------------------------------------------------------------------------------

    async def _status(self) -> list[str]:
        agents = self._agents
        lines = ["Bot:"] + [f"  {line}" for line in self._status_lines()]
        lines.append(f"Agent {agents.agent}:")
        lines.append(f"  session: ID {agents.session_id or 'none'}, "
                     f"state {agents.state or 'unknown'}, "
                     f"stream {'connected' if agents.connected else 'not connected'}")
        chat = agents.chat
        if chat is not None:
            lines.append(f"  chat: {chat_title(chat=chat)}, workspace {chat.workspace}")
        try:
            info = next((a for a in await agents.agents() if a.name == agents.agent), None)
        except AgentClientError as exc:
            lines.append(f"  status not available: {exc}")
            return lines
        if info is None:
            lines.append("  the Agent Broker has no such agent")
            return lines
        lines += [
            f"  container: {info.container_state}",
            f"  agent: {info.agent_state}",
            f"  version: {info.version}",
        ]
        return lines

    # --- change of agent ----------------------------------------------------------------------------

    def _agent_choices(self) -> list[Choice]:
        choices = [BACK]
        for number, info in enumerate(self._agent_list, 1):
            current = " (current)" if info.name == self._agents.agent else ""
            choices.append(Choice(number=number, label=f"{info.name}{current}: container {info.container_state}, "
                                                       f"agent {info.agent_state}, version {info.version}"))
        return choices

    async def _agent(self, choice: int | None, name: str) -> tuple[list[str], list[Choice]]:
        if choice is None:
            self._agent_list = await self._agents.agents()
            return [], self._agent_choices()
        name = name or self._agent_list[choice - 1].name
        if name not in {a.name for a in self._agent_list}:
            return [f"There is no agent {name}."], self._agent_choices()
        await self._agents.select_agent(name)
        return [f"The current agent is {name}."], []

    # --- log levels -----------------------------------------------------------------------------------

    def _level_choices(self) -> list[Choice]:
        levels = logs.levels_now(self._components)
        choices = [BACK] + [Choice(number=number, label=f"bot {component}: {levels[component]}", input=INPUT_TEXT)
                            for number, component in enumerate(self._components, 1)]
        choices.append(Choice(number=len(self._components) + 1, label="all bot components", input=INPUT_TEXT))
        if self._server_levels is None:
            server = "not available"
        else:
            server = ", ".join(f"{c} {v}" for c, v in self._server_levels.items()) or "none"
        choices.append(Choice(number=len(self._components) + 2,
                              label=f"all server components of {self._agents.agent} ({server})", input=INPUT_TEXT))
        return choices

    async def _read_server_levels(self) -> None:
        prefix = "logging.levels."
        try:
            values = await self._agents.config()
        except Exception:  # noqa: BLE001 - the list shows "not available"
            self._server_levels = None
            return
        self._server_levels = {key[len(prefix):]: str(value) for key, value in _pairs(values)
                               if key.startswith(prefix)}

    async def _levels(self, choice: int | None, level: str) -> tuple[list[str], list[Choice]]:
        if choice is None:
            await self._read_server_levels()
            return [], self._level_choices()
        try:
            cfg.log_level(level)
        except cfg.ConfigError as exc:
            return [str(exc)], self._level_choices()
        level = level.upper()
        if choice == len(self._components) + 2:
            lines = await self._set_server_levels(level=level)
            return lines, self._level_choices()
        targets = self._components if choice == len(self._components) + 1 else (self._components[choice - 1],)
        conf = self._conf
        for component in targets:
            logs.set_level(component, level)
            conf.set(f"logging.levels.{component}", level, save=False)
        conf.save()
        return [f"Log level {level}: bot {', '.join(targets)}."], self._level_choices()

    async def _set_server_levels(self, level: str) -> list[str]:
        await self._read_server_levels()
        if not self._server_levels:
            return ["The server levels are not available."]
        for component in self._server_levels:
            await self._agents.set_config(f"logging.levels.{component}", level)
        await self._read_server_levels()
        return [f"Log level {level}: server {', '.join(self._server_levels or {})}."]

    # --- configuration ----------------------------------------------------------------------------------

    def _when(self, key: str) -> str:
        return "after Restart bot" if self._at_restart(key) else "now"

    def _config_choices(self) -> list[Choice]:
        return [BACK] + [Choice(number=number, label=key, current=_show(value),
                                note="restart" if self._at_restart(key) else "now", input=INPUT_TEXT)
                         for number, (key, value) in enumerate(self._conf.items(), 1)]

    def _config(self, choice: int | None, text: str) -> tuple[list[str], list[Choice]]:
        if choice is None:
            return [], self._config_choices()
        conf = self._conf
        key, current = conf.items()[choice - 1]
        try:
            value = cfg.parse_value(text, current)
            if key.startswith("logging.levels."):
                cfg.log_level(value)
                value = cfg.as_str(key, value).upper()
            value = conf.set(key, value, save=False)
            try:
                self._check(conf)       # a value that stops the next start is refused
            except cfg.ConfigError:
                conf.set(key, current, save=False)
                raise
            conf.save()
        except cfg.ConfigError as exc:
            return [f"{key}: {exc}"], self._config_choices()
        if key.startswith("logging.levels."):
            logs.set_level(key.rsplit(".", 1)[1], cfg.as_str(key, value))
        return [f"{key} = {_show(value)}. The change applies {self._when(key)}."], self._config_choices()

    # --- configuration of the agent -----------------------------------------------------------------------

    def _server_choices(self) -> list[Choice]:
        return [BACK] + [Choice(number=number, label=key, current=_show(value), input=INPUT_TEXT)
                         for number, (key, value) in enumerate(self._server_keys, 1)]

    async def _server_config(self, choice: int | None, text: str) -> tuple[list[str], list[Choice]]:
        if choice is None:
            self._server_keys = _pairs(await self._agents.config())
            return [], self._server_choices()
        key, current = self._server_keys[choice - 1]
        try:
            value = cfg.parse_value(text, current)
        except cfg.ConfigError as exc:
            return [f"{key}: {exc}"], self._server_choices()
        result = await self._agents.set_config(key, value)
        self._server_keys = _pairs(await self._agents.config())
        when = "applies now" if result.applied == "now" else "applies at restart"
        return [f"{key} = {_show(result.value)}: {when}."], self._server_choices()

    # --- agent chats ------------------------------------------------------------------------------------------

    async def _new_chat(self) -> list[str]:
        try:
            chat = await self._agents.new_chat()
        except AgentBusyError:
            return [f"The agent {self._agents.agent} works on a command: no new chat. "
                    "Send 10 again when it is done."]
        return [f"New chat of the agent {chat.agent}: {chat.id}, workspace {chat.workspace}"]

    def _chat_choices(self, chats: list[Chat]) -> list[Choice]:
        choices = [BACK]
        for number, chat in enumerate(chats, 1):
            current = " (current)" if chat.id == self._agents.chat_id else ""
            choices.append(Choice(number=number, label=f"{chat_title(chat=chat)}{current}: workspace {chat.workspace}, "
                                                       f"last change {chat.last_modified:%Y-%m-%d %H:%M} UTC"))
        return choices

    async def _chats(self, choice: int | None) -> tuple[list[str], list[Choice]]:
        agents = self._agents
        if choice is None:
            self._chat_list = await agents.chats(limit=self._chat_list_max())
            lines = [] if self._chat_list else [f"The user {agents.user} has no agent chat at the agent {agents.agent}."]
            return lines, self._chat_choices(chats=self._chat_list) if self._chat_list else []
        chat = self._chat_list[choice - 1]
        if chat.id == agents.chat_id:
            return [f"{chat_title(chat=chat)} is the current agent chat already."], []
        try:
            selected = await agents.select_chat(chat_id=chat.id)
        except AgentBusyError:
            return [f"The agent {agents.agent} works on a command: the agent chat does not change. "
                    "Send the number again when it is done."], self._chat_choices(chats=self._chat_list)
        except AgentChatInUseError:
            return ["Another conversation or client uses this agent chat."], self._chat_choices(chats=self._chat_list)
        except AgentChatGoneError:
            return ["This agent chat is gone."], self._chat_choices(chats=self._chat_list)
        return [f"Current agent chat of the agent {selected.agent}: {chat_title(chat=selected)}, "
                f"workspace {selected.workspace}"], []

    async def _delete_chat(self, choice: int | None) -> tuple[list[str], list[Choice]]:
        agents = self._agents
        if choice is None:
            self._delete_target = None
            self._delete_agent = agents.agent
            self._delete_list = await agents.chats(limit=self._chat_list_max())
            if not self._delete_list:
                return [f"The user {agents.user} has no agent chat at the agent {agents.agent}."], []
            return [], self._chat_choices(chats=self._delete_list)
        if agents.agent != self._delete_agent:
            self._delete_target = None
            return [f"The current agent changed to {agents.agent}: send {DELETE_CHAT_NUMBER} again."], []
        chat = self._delete_target
        if chat is None:
            chat = self._delete_target = self._delete_list[choice - 1]
            lines = [f"Delete the agent chat {chat_title(chat=chat)}, workspace {chat.workspace}?"]
            if chat.id == agents.chat_id:
                lines.append("It is the current agent chat: a new agent chat replaces it.")
            return lines, [BACK, CONFIRM_DELETE]
        before = agents.chat_id
        try:
            replaced = await agents.delete_chat(chat_id=chat.id)
        except AgentChatInUseError:
            self._delete_target = None
            return self._replaced_lines(before=before, lines=[
                "Another conversation or client uses this agent chat: it stays."]), []
        except AgentChatGoneError:
            self._delete_target = None
            return self._replaced_lines(before=before, lines=["This agent chat is gone."]), []
        except AgentBusyError:
            return [f"The agent {agents.agent} works on a command: the agent chat stays. "
                    f"Send {CONFIRM_NUMBER} again when it is done."], [BACK, CONFIRM_DELETE]
        except AgentClientError as exc:
            # A new current agent chat stays also when the deletion fails.
            return self._replaced_lines(before=before, lines=[f"Agent Broker: {exc}"]), [BACK, CONFIRM_DELETE]
        self._delete_target = None
        lines = [f"The agent chat {chat_title(chat=chat)} is deleted."]
        if replaced is not None:
            lines.append(self._new_chat_line(chat=replaced))
        return lines, []

    @staticmethod
    def _new_chat_line(chat: Chat) -> str:
        return f"New current agent chat of the agent {chat.agent}: {chat.id}, workspace {chat.workspace}"

    def _replaced_lines(self, before: str | None, lines: list[str]) -> list[str]:
        """The lines of a failed deletion, and a line for a new current agent chat that it made."""
        chat = self._agents.chat
        if chat is not None and chat.id != before:
            lines.append(self._new_chat_line(chat=chat))
        return lines


__all__ = ["BACK_NUMBER", "CATALOG", "Choice", "Command", "CommandError", "CommandOutput", "Commands", "NotAllowed",
           "UnknownChoice", "UnknownCommand"]
