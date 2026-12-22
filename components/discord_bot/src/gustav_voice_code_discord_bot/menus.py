"""The command channel.

It shows the list of the commands of the conversation as numbered text, and the choices of a command as a
menu. It changes a text ``[number] [value]`` into a run of a command. It holds no command logic.
Each output ends with the numbered list of the available commands.
The bot sends the text of ``handle()`` to the channel.
"""
from __future__ import annotations

from gustav_voice_code_voice_client import commands
from gustav_voice_code_voice_client.commands import Choice, Commands, UnknownChoice

# Discord renders "0. Back" after "9. ..." as item 10 of a numbered list.
# The escaped dot shows the text as it is. Back is the first line of each submenu.
BACK = "0\\. Back"

# The last line of the menu of each command: what the user sends.
HINTS: dict[str, str] = {
    commands.AGENT: "Send <number> <name>, for example: 1 claude.",
    commands.LOG_LEVELS: "Send <number> <level>, for example: 1 debug. Levels: error, warning, info, debug. "
                         "The bot levels apply to the log channel. The log files get all levels.",
    commands.CONFIGURATION: "Send <number> <new value>. For a list, separate the items with commas. "
                            "A change applies now, or after Restart bot for the entries marked (restart).",
    commands.SERVER_CONFIGURATION: "Send <number> <new value>. For a list, separate the items with commas.",
    commands.CHATS: "Send <number> to make an agent chat the current agent chat.",
    commands.DELETE_CHAT: "Send <number> to select an agent chat. Then send 1 to delete it.",
}


def choice_line(choice: Choice) -> str:
    """One line of a menu: the number, the label, the current value and the note."""
    if choice.number == commands.BACK_NUMBER:
        return BACK
    line = f"{choice.number}. {choice.label}"
    if choice.current is not None:
        line += f" = {choice.current}"
    if choice.note is not None:
        line += f" ({choice.note})"
    return line


class CommandChannel:
    """The command channel of one conversation. ``commands`` are the commands of the conversation."""

    def __init__(self, commands: Commands):
        self.commands = commands
        self.menu: str | None = None              # the ID of the command of the open menu; None: the main list
        self._choices: list[Choice] = []          # the choices of the open menu

    def _list(self) -> list[str]:
        if self.menu is None:
            return [f"{command.number}. {command.title}" for command in self.commands.catalog()]
        lines = [choice_line(choice=choice) for choice in self._choices]
        if self.menu in HINTS:
            lines.append(HINTS[self.menu])
        return lines

    def _output(self, lines: list[str]) -> str:
        body = list(lines)
        if body:
            body.append("")
        return "\n".join(body + ["Commands:" if self.menu is None else "Menu:"] + self._list())

    async def handle(self, text: str) -> str:
        text = (text or "").strip()
        first, _, rest = text.partition(" ")
        if not first.isdigit():
            return self._output(["Send a number from the list."] if text else [])
        number = int(first)
        if self.menu is None:
            command = next((c for c in self.commands.catalog() if c.number == number), None)
            if command is None:
                return self._output([f"There is no command {number}."])
            output = await self.commands.run(command=command.id)
        else:
            try:
                output = await self.commands.run(command=self.menu, choice=number, value=rest)
            except UnknownChoice:
                return self._output([f"There is no entry {number}."])
        self.menu = output.command if output.choices else None
        self._choices = output.choices
        return self._output(output.lines)
