"""The command channel.

Each output ends with the numbered list of the available commands.
The bot sends the text of ``handle()`` to the channel.
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Protocol

from gustaw_agent_broker_client import AgentInfo, AgentResult, Chat, ConfigSetResult, ConfigValue, SessionState
from gustaw_voice_code_voice_client import config as cfg
from gustaw_voice_code_voice_client import logs
from gustaw_voice_code_voice_client.agent_client import AgentBusyError, AgentClientError
from gustaw_voice_code_voice_client.jsontypes import JsonValue

MAIN = [
    "Status",
    "Start agent",
    "Stop agent",
    "Restart agent",
    "Restart bot",
    "Agent",
    "Log levels",
    "Edit configuration",
    "Server configuration",
    "New chat",
]


# Discord renders "0. Back" after "9. ..." as item 10 of a numbered list.
# The escaped dot shows the text as it is. Back is the first line of each submenu.
BACK = "0\\. Back"


class AgentApi(Protocol):
    """What the menus use of the agents. The agent client of voice_client implements it."""

    agent: str
    connected: bool
    state: SessionState | None

    @property
    def session_id(self) -> str | None: ...

    async def agents(self) -> list[AgentInfo]: ...

    async def control(self, action: str) -> AgentResult: ...

    async def select_agent(self, name: str) -> None: ...

    async def new_chat(self) -> Chat: ...

    async def config(self) -> list[ConfigValue]: ...

    async def set_config(self, key: str, value: JsonValue) -> ConfigSetResult: ...


def _pairs(values: list[ConfigValue]) -> list[tuple[str, JsonValue]]:
    """(key, value) of each configuration value of the agent."""
    return [(v.key, v.value) for v in values]


def _show(value: JsonValue) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


class CommandChannel:
    def __init__(
        self,
        conf: cfg.ConfigFile,
        server: AgentApi,
        components: tuple[str, ...],
        bot_status: Callable[[], list[str]],
        restart_bot: Callable[[], object],
        at_restart: Callable[[str], bool] = lambda key: True,
        check: Callable[[cfg.ConfigFile], None] = lambda conf: None,
    ):
        self.conf = conf
        self.at_restart = at_restart
        self.check = check
        self.server = server
        self.components = components
        self.bot_status = bot_status
        self.restart_bot = restart_bot
        self.menu = "main"
        self._server_keys: list[tuple[str, JsonValue]] = []
        self._agents: list[AgentInfo] = []
        self._server_levels: dict[str, str] | None = None   # None: the server did not answer

    # --- lists ----------------------------------------------------------------------

    def _main_list(self) -> list[str]:
        return [f"{i}. {name}" for i, name in enumerate(MAIN, 1)]

    def _levels_list(self) -> list[str]:
        levels = logs.levels_now(self.components)
        lines = [BACK] + [f"{i}. bot {c}: {levels[c]}" for i, c in enumerate(self.components, 1)]
        lines.append(f"{len(self.components) + 1}. all bot components")
        if self._server_levels is None:
            server = "not available"
        else:
            server = ", ".join(f"{c} {v}" for c, v in self._server_levels.items()) or "none"
        lines.append(f"{len(self.components) + 2}. all server components of {self.server.agent} ({server})")
        lines.append("Send <number> <level>, for example: 1 debug. Levels: error, warning, info, debug. "
                     "The bot levels apply to the log channel. The log files get all levels.")
        return lines

    def _when(self, key: str) -> str:
        return "after Restart bot" if self.at_restart(key) else "now"

    def _config_list(self) -> list[str]:
        lines = [BACK] + [f"{i}. {k} = {_show(v)} ({'restart' if self.at_restart(k) else 'now'})"
                          for i, (k, v) in enumerate(self.conf.items(), 1)]
        lines.append("Send <number> <new value>. For a list, separate the items with commas. "
                     "A change applies now, or after Restart bot for the entries marked (restart).")
        return lines

    def _server_list(self) -> list[str]:
        lines = [BACK] + [f"{i}. {k} = {_show(v)}" for i, (k, v) in enumerate(self._server_keys, 1)]
        lines.append("Send <number> <new value>. For a list, separate the items with commas.")
        return lines

    def _agents_list(self) -> list[str]:
        lines = [BACK]
        for i, a in enumerate(self._agents, 1):
            current = " (current)" if a.name == self.server.agent else ""
            lines.append(f"{i}. {a.name}{current}: container {a.container_state}, agent {a.agent_state}, "
                         f"version {a.version}")
        lines.append("Send <number> <name>, for example: 1 claude.")
        return lines

    def _commands(self) -> list[str]:
        if self.menu == "agents":
            return self._agents_list()
        if self.menu == "levels":
            return self._levels_list()
        if self.menu == "config":
            return self._config_list()
        if self.menu == "server":
            return self._server_list()
        return self._main_list()

    def _output(self, lines: list[str]) -> str:
        body = [line for line in lines if line is not None]
        if body:
            body.append("")
        return "\n".join(body + ["Commands:" if self.menu == "main" else "Menu:"] + self._commands())

    # --- input ----------------------------------------------------------------------

    async def handle(self, text: str) -> str:
        text = (text or "").strip()
        first, _, rest = text.partition(" ")
        if not first.isdigit():
            return self._output(["Send a number from the list."] if text else [])
        number = int(first)
        try:
            if self.menu == "main":
                return self._output(await self._main(number))
            if self.menu == "levels":
                return self._output(await self._levels(number, rest.strip()))
            if self.menu == "config":
                return self._output(self._config(number, rest))
            if self.menu == "server":
                return self._output(await self._server_config(number, rest))
            if self.menu == "agents":
                return self._output(await self._select(number, rest.strip()))
        except AgentClientError as exc:
            return self._output([f"Agent Broker: {exc}"])
        return self._output([])

    async def _main(self, number: int) -> list[str]:
        if number == 1:
            return await self._status()
        if number in (2, 3, 4):
            action = {2: "start", 3: "stop", 4: "restart"}[number]
            result = await self.server.control(action)
            return [f"Agent {result.agent}: container {result.container_state}"]
        if number == 5:
            self.restart_bot()
            return ["The bot restarts."]
        if number == 6:
            self._agents = await self.server.agents()
            self.menu = "agents"
            return []
        if number == 7:
            await self._read_server_levels()
            self.menu = "levels"
            return []
        if number == 8:
            self.menu = "config"
            return []
        if number == 9:
            self._server_keys = _pairs(await self.server.config())
            self.menu = "server"
            return []
        if number == 10:
            try:
                chat = await self.server.new_chat()
            except AgentBusyError:
                return [f"The agent {self.server.agent} works on a command: no new chat. "
                        "Send 10 again when it is done."]
            return [f"New chat of the agent {self.server.agent}: {chat.id}, workspace {chat.workspace}"]
        return [f"There is no command {number}."]

    async def _status(self) -> list[str]:
        lines = ["Bot:"] + [f"  {line}" for line in self.bot_status()]
        lines.append(f"Agent {self.server.agent}:")
        lines.append(f"  session: ID {self.server.session_id or 'none'}, "
                     f"state {self.server.state or 'unknown'}, "
                     f"stream {'connected' if self.server.connected else 'not connected'}")
        try:
            info = next((a for a in await self.server.agents() if a.name == self.server.agent), None)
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

    async def _select(self, number: int, name: str) -> list[str]:
        if number == 0:
            self.menu = "main"
            return []
        if not 1 <= number <= len(self._agents):
            return [f"There is no entry {number}."]
        name = name or self._agents[number - 1].name
        if name not in {a.name for a in self._agents}:
            return [f"There is no agent {name}."]
        await self.server.select_agent(name)
        self.menu = "main"
        return [f"The current agent is {name}."]

    async def _read_server_levels(self) -> None:
        prefix = "logging.levels."
        try:
            values = await self.server.config()
        except Exception:  # noqa: BLE001 - the menu shows "not available"
            self._server_levels = None
            return
        self._server_levels = {key[len(prefix):]: str(value) for key, value in _pairs(values)
                               if key.startswith(prefix)}

    async def _levels(self, number: int, level: str) -> list[str]:
        if number == 0:
            self.menu = "main"
            return []
        if not 1 <= number <= len(self.components) + 2:
            return [f"There is no entry {number}."]
        try:
            cfg.log_level(level)
        except cfg.ConfigError as exc:
            return [str(exc)]
        level = level.upper()
        if number == len(self.components) + 2:
            return await self._set_server_levels(level)
        targets = self.components if number == len(self.components) + 1 else (self.components[number - 1],)
        for component in targets:
            logs.set_level(component, level)
            self.conf.set(f"logging.levels.{component}", level, save=False)
        self.conf.save()
        return [f"Log level {level}: bot {', '.join(targets)}."]

    async def _set_server_levels(self, level: str) -> list[str]:
        await self._read_server_levels()
        if not self._server_levels:
            return ["The server levels are not available."]
        for component in self._server_levels:
            await self.server.set_config(f"logging.levels.{component}", level)
        await self._read_server_levels()
        return [f"Log level {level}: server {', '.join(self._server_levels or {})}."]

    def _config(self, number: int, text: str) -> list[str]:
        if number == 0:
            self.menu = "main"
            return []
        items = self.conf.items()
        if not 1 <= number <= len(items):
            return [f"There is no entry {number}."]
        key, current = items[number - 1]
        try:
            value = cfg.parse_value(text, current)
            if key.startswith("logging.levels."):
                cfg.log_level(value)
                value = cfg.as_str(key, value).upper()
            value = self.conf.set(key, value, save=False)
            try:
                self.check(self.conf)       # a value that stops the next start is refused
            except cfg.ConfigError:
                self.conf.set(key, current, save=False)
                raise
            self.conf.save()
        except cfg.ConfigError as exc:
            return [f"{key}: {exc}"]
        if key.startswith("logging.levels."):
            logs.set_level(key.rsplit(".", 1)[1], cfg.as_str(key, value))
        return [f"{key} = {_show(value)}. The change applies {self._when(key)}."]

    async def _server_config(self, number: int, text: str) -> list[str]:
        if number == 0:
            self.menu = "main"
            return []
        if not 1 <= number <= len(self._server_keys):
            return [f"There is no entry {number}."]
        key, current = self._server_keys[number - 1]
        try:
            value = cfg.parse_value(text, current)
        except cfg.ConfigError as exc:
            return [f"{key}: {exc}"]
        result = await self.server.set_config(key, value)
        self._server_keys = _pairs(await self.server.config())
        when = "applies now" if result.applied == "now" else "applies at restart"
        return [f"{key} = {_show(result.value)}: {when}."]
