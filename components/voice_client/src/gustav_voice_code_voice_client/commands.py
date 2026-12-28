"""The commands of a conversation: one list for each front end, with the choices of each command.

A front end shows the catalog and runs a command. A command without a next step gives only lines. A command
with a next step gives its choices: the front end runs the command again with the number of a choice and,
for a choice that needs it, a value. The choice 0 is Back.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from gustav_agent_broker_client import AgentInfo, Chat

from gustav_voice_code_voice_client.agent_client import (AgentBusyError, AgentChatGoneError, AgentChatInUseError,
                                                         AgentClient, AgentClientError)
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.user_settings import SettingKind, SettingRefusedError, UserSetting, UserSettings

STATUS, AGENT, NEW_CHAT, NEW_CHAT_IN, CHATS, DELETE_CHAT, SETTINGS = (
    "status", "agent", "new_chat", "new_chat_in", "chats", "delete_chat", "settings")
INPUT_NONE, INPUT_TEXT = "none", "text"
BACK_NUMBER = 0
CONFIRM_NUMBER = 1
DEFAULT_NUMBER = 1                # the first choice of a setting: back to the default
WORKSPACE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}")


@dataclass(frozen=True)
class Command:
    """A command of the list."""
    id: str
    number: int
    title: str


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


CATALOG = (
    Command(id=STATUS, number=1, title="Status"),
    Command(id=AGENT, number=2, title="Agent"),
    Command(id=NEW_CHAT, number=3, title="New chat"),
    Command(id=NEW_CHAT_IN, number=4, title="New chat in…"),
    Command(id=CHATS, number=5, title="Chats"),
    Command(id=DELETE_CHAT, number=6, title="Delete chat"),
)
# Only for a front end without an own view of the user settings.
SETTINGS_COMMAND = Command(id=SETTINGS, number=7, title="Settings")
BACK = Choice(number=BACK_NUMBER, label="Back")
CONFIRM_DELETE = Choice(number=CONFIRM_NUMBER, label="Delete")


def chat_title(chat: Chat) -> str:
    """The title of an agent chat for a list; a chat without a title shows its ID."""
    return chat.title or chat.id


def _shown(setting: UserSetting, value: str) -> str:
    """The value of a setting for a person: the title of a permitted value."""
    return next((item.title for item in setting.values if item.value == value), value)


class Commands:
    """The commands of one conversation. They act on its agent selection and on the settings of its user.

    ``status()`` gives the status lines of the process and of the conversation. ``chat_list_max()`` gives the most
    agent chats of a list. ``settings_command``: the list has the command Settings.
    ``permitted()`` raises SessionEndedError when the user has no session.
    """

    def __init__(self, *, agents: AgentClient, user_settings: UserSettings, username: Callable[[], str],
                 status: Callable[[], list[str]], chat_list_max: Callable[[], int], settings_command: bool,
                 permitted: Callable[[], object]):
        self._agents = agents
        self._user_settings = user_settings
        self._username = username
        self._status_lines = status
        self._chat_list_max = chat_list_max
        self._permitted = permitted
        self._catalog = (*CATALOG, SETTINGS_COMMAND) if settings_command else CATALOG
        self._last: dict[str, list[Choice]] = {}      # the choices of the last output of each command
        self._agent_list: list[AgentInfo] = []
        self._workspace_list: list[str] = []
        self._chat_list: list[Chat] = []
        self._delete_list: list[Chat] = []
        self._delete_target: Chat | None = None     # the agent chat that waits for the confirmation
        self._delete_agent = ""                     # the agent of the list of Delete chat
        self._setting_list: list[UserSetting] = []
        self._setting: UserSetting | None = None    # the setting that waits for its value

    # --- the list -------------------------------------------------------------------------------

    def catalog(self) -> list[Command]:
        """The commands of the conversation."""
        return list(self._catalog)

    def _number(self, command: str) -> int:
        return next(c.number for c in self._catalog if c.id == command)

    def check(self, command: str, choice: int | None = None) -> Command:
        """The command of an ID. Raise UnknownCommand, UnknownChoice or SessionEndedError for a
        run that is refused."""
        self._permitted()
        found = next((c for c in self._catalog if c.id == command), None)
        if found is None:
            raise UnknownCommand(f"There is no command {command}.")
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
            if command == SETTINGS and self._setting is not None:
                return await self._settings(choice=None, value="")
            return [], []
        if command == STATUS:
            return await self._status(), []
        if command == AGENT:
            return await self._agent(choice=choice, name=value.strip())
        if command == NEW_CHAT:
            return await self._new_chat(workspace=None), []
        if command == NEW_CHAT_IN:
            return await self._new_chat_in(choice=choice, name=value.strip())
        if command == SETTINGS:
            return await self._settings(choice=choice, value=value.strip())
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

    # --- agent chats ------------------------------------------------------------------------------------------

    async def _new_chat(self, workspace: str | None) -> list[str]:
        try:
            chat = await self._agents.new_chat(workspace=workspace)
        except AgentBusyError:
            return [f"The agent {self._agents.agent} works on a command: no new chat. "
                    f"Send {self._number(command=NEW_CHAT if workspace is None else NEW_CHAT_IN)} again when it is done."]
        return [f"New chat of the agent {chat.agent}: {chat.id}, workspace {chat.workspace}"]

    def _workspace_choices(self) -> list[Choice]:
        chat = self._agents.chat
        choices = [BACK]
        for number, name in enumerate(self._workspace_list, 1):
            current = " (current)" if chat is not None and chat.workspace == name else ""
            choices.append(Choice(number=number, label=f"{name}{current}"))
        choices.append(Choice(number=len(self._workspace_list) + 1, label="New workspace", input=INPUT_TEXT))
        return choices

    async def _new_chat_in(self, choice: int | None, name: str) -> tuple[list[str], list[Choice]]:
        if choice is None:
            self._workspace_list = await self._agents.workspaces()
            return [], self._workspace_choices()
        if choice <= len(self._workspace_list):
            return await self._new_chat(workspace=self._workspace_list[choice - 1]), []
        if WORKSPACE_NAME.fullmatch(name) is None:
            return ["Give a name for the workspace: 1 to 64 letters, digits, '.', '_' or '-', and no '.' at the start."], \
                self._workspace_choices()
        return await self._new_chat(workspace=name), []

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
            lines = [] if self._chat_list else [f"The user {self._username()} has no agent chat at the agent {agents.agent}."]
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
                return [f"The user {self._username()} has no agent chat at the agent {agents.agent}."], []
            return [], self._chat_choices(chats=self._delete_list)
        if agents.agent != self._delete_agent:
            self._delete_target = None
            return [f"The current agent changed to {agents.agent}: send {self._number(command=DELETE_CHAT)} again."], []
        chat = self._delete_target
        if chat is None:
            chat = self._delete_target = self._delete_list[choice - 1]
            lines = [f"Delete the agent chat {chat_title(chat=chat)}, workspace {chat.workspace}?"]
            if chat.id == agents.chat_id:
                lines.append("It is the current agent chat: a new agent chat replaces it.")
            return lines, [BACK, CONFIRM_DELETE]
        before = agents.chat_id
        try:
            deletion = await agents.delete_chat(chat_id=chat.id)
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
        if deletion.waits:
            lines = [f"The agent {agents.agent} did not confirm the deletion of the agent chat {chat_title(chat=chat)}. "
                     "The Agent Broker tries again."]
        if deletion.replaced is not None:
            lines.append(self._new_chat_line(chat=deletion.replaced))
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

    # --- user settings ------------------------------------------------------------------------------------------

    def _setting_choices(self) -> list[Choice]:
        return [BACK] + [Choice(number=number, label=setting.title, current=_shown(setting=setting, value=setting.value),
                                note="default" if setting.is_default else None)
                         for number, setting in enumerate(self._setting_list, 1)]

    def _value_choices(self, setting: UserSetting) -> list[Choice]:
        choices = [BACK, Choice(number=DEFAULT_NUMBER, label="Default",
                                current=_shown(setting=setting, value=setting.default))]
        if setting.kind is SettingKind.TEXT:
            return [*choices, Choice(number=DEFAULT_NUMBER + 1, label="New value", input=INPUT_TEXT)]
        return choices + [Choice(number=number, label=item.title,
                                 note="current" if item.value == setting.value else None)
                          for number, item in enumerate(setting.values, DEFAULT_NUMBER + 1)]

    async def _settings(self, choice: int | None, value: str) -> tuple[list[str], list[Choice]]:
        user_id = self._agents.user_id
        if choice is None:
            self._setting = None
            self._setting_list = await self._user_settings.list_settings(user_id=user_id)
            return [], self._setting_choices()
        setting = self._setting
        if setting is None:
            setting = self._setting = self._setting_list[choice - 1]
            return [f"{setting.title}: {_shown(setting=setting, value=setting.value)}"], \
                self._value_choices(setting=setting)
        new: str | None = value
        if choice == DEFAULT_NUMBER:
            new = None
        elif setting.kind is SettingKind.CHOICE:
            new = setting.values[choice - DEFAULT_NUMBER - 1].value
        try:
            changed = await self._user_settings.change(user_id=user_id, name=setting.name, value=new)
        except SettingRefusedError as exc:
            return [str(exc)], self._value_choices(setting=setting)
        except DatabaseUnavailableError:
            return ["The service cannot store the setting now. Try again later."], self._value_choices(setting=setting)
        self._setting = None
        self._setting_list = await self._user_settings.list_settings(user_id=user_id)
        return [f"{changed.title}: {_shown(setting=changed, value=changed.value)}"], self._setting_choices()


__all__ = ["BACK_NUMBER", "CATALOG", "Choice", "Command", "CommandError", "CommandOutput", "Commands", "SETTINGS",
           "UnknownChoice", "UnknownCommand"]
