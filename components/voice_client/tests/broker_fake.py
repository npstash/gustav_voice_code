"""The verified fake of the Agent Broker with a scripted agent.

The fake comes from ``gustav_agent_broker_client.testing`` of the wheel of the client library.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from gustav_agent_broker_client.testing import FakeBroker

from gustav_voice_code_voice_client.jsontypes import JsonObject

# The events of the agent for one command: (event type, body without agent and session).
type Script = Callable[[str, str, str], list[tuple[str, JsonObject]]]


@dataclass
class ScriptedBroker(FakeBroker):
    """The fake broker with an agent that answers each accepted command.

    The agent sends the events of ``script(command_id, text, mode)``, then the state idle.
    ``commands`` holds the body of each accepted command.
    """
    script: Script | None = None
    commands: list[JsonObject] = field(default_factory=list)
    _plays: set[asyncio.Task[None]] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.on_command = self._accepted

    def _accepted(self, session_id: str, body: JsonObject) -> None:
        self.commands.append(body)
        task = asyncio.get_running_loop().create_task(self._play(session_id, body))
        self._plays.add(task)
        task.add_done_callback(self._plays.discard)

    async def _play(self, session_id: str, body: JsonObject) -> None:
        session = self.sessions[session_id]
        agent = str(session["agent"])
        await asyncio.sleep(0.02)
        if self.script is not None:
            for event, fields in self.script(str(body["id"]), str(body["text"]), str(body.get("mode", "text"))):
                self.push(session_id, event, {"agent": agent, "session": session_id, **fields})
                await asyncio.sleep(0.01)
        session["state"] = "idle"
        self.push(session_id, "state", {"agent": agent, "session": session_id, "state": "idle"})


__all__ = ["Script", "ScriptedBroker"]
