"""CI tests of the agent client, with the verified fake of the Agent Broker."""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path

import pytest

from gustav_agent_broker_client import (BrokerUnreachableError, ChatChoice, ChatEvent, HttpBrokerClient, LogEvent, ModelList,
                                        ReplyEvent, Session, SessionState)
from gustav_agent_broker_client.testing import PASSWORD, USERNAME, FakeBroker
from voice_rig import close_agent_client, start_agent_client

from gustav_voice_code_voice_client import logs, settings
from gustav_voice_code_voice_client.agent_client import (AgentBusyError, AgentClient, AgentClientError, AgentSettings,
                                                        BrokerLink, DeliveryFailed, Event)
from gustav_voice_code_voice_client.jsontypes import JsonObject
from gustav_voice_code_voice_client.state import ConversationState

WAIT_S = 5.0
USER = "user-1"          # the user of the conversation at the Agent Broker


@pytest.fixture(autouse=True)
def no_logs() -> Iterator[None]:
    logs.setup({}, None, settings.COMPONENTS)
    yield


class MemoryState(ConversationState):
    """The stored entry of the conversation, in memory. ``stored`` is the entry of the last write."""

    def __init__(self, stored: JsonObject) -> None:
        self.stored = stored
        self.agent: str | None = None
        self.sessions: dict[str, str] = {}

    async def load(self) -> None:
        agent, sessions = self.stored["agent"], self.stored["sessions"]
        assert isinstance(sessions, dict)
        self.agent = agent if isinstance(agent, str) else None
        self.sessions = {key: str(value) for key, value in sessions.items()}

    async def save(self) -> None:
        self.stored.update(agent=self.agent, sessions=dict(self.sessions))


def model_of(settings: AgentSettings, agent: str, models: ModelList) -> str:
    """The model without a user setting."""
    model = settings.model_of(agent=agent)
    return models.default if model == "default" else model


class Setup:
    def __init__(self, tmp_path: Path, agent_settings: AgentSettings | None = None):
        self.tmp_path = tmp_path
        self.broker = FakeBroker()
        self.entry: JsonObject = {"agent": None, "sessions": {}}
        self.events: list[Event] = []
        self.connections: list[bool] = []
        self.agent_settings = agent_settings or AgentSettings()
        self.client: AgentClient | None = None
        self.first_agent = "claude"

    def make_client(self, link: BrokerLink | None = None) -> AgentClient:
        link = link or BrokerLink.http(url=self.broker.url, username=USERNAME, password=PASSWORD, client_id="voice_code",
                               reconnect_s=0.2)
        self.client = AgentClient(
            link, MemoryState(stored=self.entry), "claude", lambda: self.agent_settings, user_id=USER,
            first_agent=lambda: self.first_agent, model=lambda agent, models: model_of(self.agent_settings, agent, models),
            on_event=self.events.append, on_connection=self.connections.append)
        return self.client

    def creates(self) -> list[JsonObject]:
        return [r.body for r in self.broker.requests
                if r.method == "POST" and r.path.endswith("/sessions") and isinstance(r.body, dict)]

    def selects(self) -> list[JsonObject]:
        return [r.body for r in self.broker.requests
                if r.method == "POST" and r.path.endswith("/chat") and isinstance(r.body, dict)]

    def commands(self) -> list[JsonObject]:
        return [r.body for r in self.broker.requests
                if r.method == "POST" and r.path.endswith("/commands") and isinstance(r.body, dict)]

    def stored(self) -> JsonObject:
        """The stored entry of the conversation."""
        return dict(self.entry)

    def store(self, entry: JsonObject) -> None:
        """The entry of the conversation at the start."""
        self.entry.update(entry)


async def until(check: Callable[[], bool], timeout: float = WAIT_S) -> None:
    async def wait() -> None:
        while not check():
            await asyncio.sleep(0.02)
    await asyncio.wait_for(wait(), timeout)


def run(tmp_path: Path, scenario: Callable[[Setup], Awaitable[None]],
        agent_settings: AgentSettings | None = None) -> Setup:
    setup = Setup(tmp_path, agent_settings)

    async def main() -> None:
        await setup.broker.start()
        try:
            await scenario(setup)
        finally:
            if setup.client is not None:
                await close_agent_client(client=setup.client)
            await setup.broker.stop()

    asyncio.run(main())
    return setup


async def started(setup: Setup) -> AgentClient:
    """Start the client and wait for the first state of its session and for the read of the session at the connect."""
    client = setup.make_client()
    await start_agent_client(client=client)
    await client.wait_state(lambda s: s is not None, WAIT_S)
    await until(lambda: any(r.method == "GET" and r.path == f"/agents/{client.agent}/sessions/{client.session_id}"
                            for r in setup.broker.requests))
    return client


class Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def lines(self, level: int) -> list[str]:
        return [r.getMessage() for r in self.records if r.levelno == level]


def test_first_start_creates_a_session_with_the_default_model(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.agent == "claude" and client.state == SessionState.IDLE and client.connected
        assert setup.creates() == [{"client": "voice_code", "user_id": USER, "workspace": "default",
                                    "force": True, "model": "opus"}]
        assert client.session is not None
        assert setup.stored() == {"agent": None, "sessions": {"claude": client.session.session_id}}
        # The current chat of the new session is known; its folder is below the user root.
        assert client.chat is not None and client.chat_id == setup.broker.sessions[client.session.session_id]["chat"]
        assert (client.chat.user_id, client.chat.workspace, client.chat.model) == (USER, "default", "opus")

    run(tmp_path, scenario)


def test_a_session_gets_the_instructions_and_a_new_chat_keeps_the_session(tmp_path: Path) -> None:
    prompt = AgentSettings(system_prompt=" Speak short.\n")

    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert setup.creates()[0]["instructions"] == "Speak short."
        session_id, first_chat = client.session_id, client.chat_id
        assert session_id is not None and first_chat is not None
        chat = await client.new_chat()                          # the command "New chat"
        assert client.session_id == session_id and client.chat_id == chat.id != first_chat
        assert (chat.user_id, chat.workspace, chat.model) == (USER, "default", "opus")
        assert setup.selects() == [{"workspace": "default", "model": "opus", "force": True}]
        assert setup.stored()["sessions"] == {"claude": session_id} and len(setup.creates()) == 1
        assert first_chat in setup.broker.chats and setup.broker.owner(chat_id=first_chat) is None   # it stays
        await until(lambda: any(isinstance(e, ChatEvent) for e in setup.events))
        assert setup.broker.stream_connects[session_id] == 1 and setup.broker.open_streams(session_id) == 1
        await close_agent_client(client=client)
        setup.agent_settings = AgentSettings(system_prompt="Speak long.")
        again = await started(setup)                            # a restart: the stored session gets the new text
        assert again.session_id == session_id and again.chat_id == chat.id and len(setup.creates()) == 1
        assert setup.broker.instructions[session_id] == "Speak long."

    run(tmp_path, scenario, prompt)


KITS = AgentSettings(system_prompt="Speak short.", kits=("https://example.com/org/example-kit.git",),
                     kit_command_template="\nClone the kits:\n{kits}\nThen reply.\n")
LATER = "2026-11-16T11:00:00Z"      # after the time of each chat of the fake


def answer_each_command(setup: Setup, failed: bool = False) -> None:
    """Let the agent of the fake end each command: a reply, or a notice command_failed, then the state idle."""
    def answer(session_id: str, body: JsonObject) -> None:
        session = setup.broker.sessions[session_id]
        same: JsonObject = {"agent": session["agent"], "session": session_id}
        if failed:
            setup.broker.push(session_id, "notice", {**same, "kind": "command_failed", "command_id": body["id"],
                                                     "text": "the agent failed", "language": "en"})
        else:
            setup.broker.push(session_id, "reply", {**same, "command_id": body["id"], "message": "done",
                                                    "language": "en"})
        session["state"] = "idle"
        setup.broker.push(session_id, "state", {**same, "state": "idle"})
    setup.broker.on_command = answer


async def idle_after(setup: Setup, client: AgentClient, commands: int) -> None:
    await until(lambda: len(setup.commands()) == commands and client.state == SessionState.IDLE)


def test_each_new_chat_gets_the_kit_command_one_time(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        answer_each_command(setup=setup)
        text = KITS.kit_command
        assert text == "Clone the kits:\n- example-kit: https://example.com/org/example-kit.git\nThen reply."
        client = await started(setup)
        assert setup.creates()[0]["instructions"] == "Speak short."     # the kit steps are no instructions
        await idle_after(setup=setup, client=client, commands=1)        # the chat of the new session
        first = setup.commands()[0]
        assert (first["text"], first["mode"]) == (text, "text") and client.is_kit_command(command_id=str(first["id"]))
        await until(lambda: any(isinstance(e, ReplyEvent) for e in setup.events))   # the caller gets the reply
        session_id = client.session_id
        assert session_id is not None
        await client.new_chat()                                         # the command "New chat"
        await idle_after(setup=setup, client=client, commands=2)
        assert setup.commands()[1]["text"] == text
        made = setup.broker.add_chat(agent="claude", user_id=USER, workspace="default")
        setup.broker.chats[made]["created_at"] = LATER
        setup.broker.change_chat(session_id=session_id, chat_id=made)   # as the agent after /clear
        await idle_after(setup=setup, client=client, commands=3)
        assert setup.commands()[2]["text"] == text and client.chat_id == made
        older = setup.broker.add_chat(agent="claude", user_id=USER, workspace="default")
        setup.broker.change_chat(session_id=session_id, chat_id=older)  # another client selects an older chat
        await until(lambda: client.chat_id == older)
        command_id = await client.send_command("next", "text")
        assert not client.is_kit_command(command_id=command_id) and not client.is_kit_command(command_id=None)
        await idle_after(setup=setup, client=client, commands=4)
        assert setup.commands()[3]["text"] == "next"                    # the older chat got no kit command
        setup.broker.change_chat(session_id=session_id, chat_id=made)   # a chat that has the kit command already
        await until(lambda: client.chat_id == made)
        await close_agent_client(client=client)
        again = await started(setup)                                    # a restart: the stored session and its chat
        assert again.session_id == session_id and again.chat_id == made
        await again.send_command("after the restart", "text")
        assert [c["text"] for c in setup.commands()[4:]] == ["after the restart"]

    run(tmp_path, scenario, KITS)


def test_a_selected_newer_chat_gets_no_kit_command_when_its_event_comes_first(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        answer_each_command(setup=setup)
        client = await started(setup)
        await idle_after(setup=setup, client=client, commands=1)        # the chat of the new session
        newer = setup.broker.add_chat(agent="claude", user_id=USER, workspace="default")
        setup.broker.chats[newer]["created_at"] = LATER
        session = client.session
        assert session is not None
        select = session.select_chat

        async def event_first(chat: ChatChoice) -> Session:
            answer = await select(chat=chat)
            await until(lambda: client.chat_id == newer)                # the event chat came before the answer
            return answer
        session.select_chat = event_first                               # type: ignore[method-assign]
        chat = await client.select_chat(chat_id=newer)
        assert chat.id == newer and client.chat_id == newer
        await client.send_command("next", "text")
        assert [c["text"] for c in setup.commands()] == [KITS.kit_command, "next"]

    run(tmp_path, scenario, KITS)


def test_the_first_command_follows_the_kit_command(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        answer_each_command(setup=setup)
        client = setup.make_client()
        await start_agent_client(client=client)
        await client.send_command("first", "text", timeout_s=WAIT_S)    # at once, before the session connects
        assert [c["text"] for c in setup.commands()] == [KITS.kit_command, "first"]

    run(tmp_path, scenario, KITS)


def test_a_failed_kit_command_gives_a_warning_and_no_retry(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        answer_each_command(setup=setup, failed=True)
        handler = Collector()
        logs.add_handler(handler)
        client = await started(setup)
        await idle_after(setup=setup, client=client, commands=1)
        await until(lambda: any("kit command" in line for line in handler.lines(logging.WARNING)))
        kit_id = setup.commands()[0]["id"]
        assert handler.lines(logging.WARNING) == [f"The kit command {kit_id} of the agent claude failed: "
                                                  "the agent failed"]
        await client.send_command("next", "text")                       # the chat is used
        assert [c["text"] for c in setup.commands()] == [KITS.kit_command, "next"]

    run(tmp_path, scenario, KITS)


def test_new_chat_while_a_command_runs_changes_nothing(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        session_id, chat_id = client.session_id, client.chat_id
        assert session_id is not None
        setup.broker.sessions[session_id]["state"] = "working"
        with pytest.raises(AgentBusyError):
            await client.new_chat()
        assert client.session_id == session_id and client.chat_id == chat_id
        assert setup.broker.sessions[session_id]["chat"] == chat_id and len(setup.broker.chats) == 1

    run(tmp_path, scenario)


def test_new_chat_without_a_session_creates_one_session_with_one_chat(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.store({"agent": "claude"})
        setup.broker.fail_next = (503, "agent_unavailable")     # no session at the start
        client = setup.make_client()
        await start_agent_client(client=client)
        assert client.session is None and setup.creates() == []
        chat = await client.new_chat()
        assert client.session_id is not None and client.chat_id == chat.id
        assert len(setup.creates()) == 1 and setup.selects() == [] and list(setup.broker.chats) == [chat.id]

    run(tmp_path, scenario)


def test_new_chat_with_another_409_is_no_busy_answer(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        chat_id = client.chat_id
        setup.broker.raw_next = (409, b"{}")                    # a 409 without the error busy
        with pytest.raises(AgentClientError, match="no new chat") as failed:
            await client.new_chat()
        assert not isinstance(failed.value, AgentBusyError) and client.chat_id == chat_id

    run(tmp_path, scenario, AgentSettings(model="opus"))


async def replace_while_a_request_waits(setup: Setup, client: AgentClient) -> str:
    """Hold the next request in the fake; meanwhile the session goes, and the stream reader makes a new session."""
    old = client.session_id
    assert old is not None
    setup.broker.delay = 0.6
    await asyncio.sleep(0.15)                                  # the request waits in the fake
    setup.broker.delay = 0
    del setup.broker.sessions[old]
    setup.broker.close_streams(old)
    await until(lambda: client.session_id not in (None, old) and client.chat_id is not None)
    return old


def test_new_chat_404_after_the_stream_reader_made_a_new_session(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        task = asyncio.create_task(client.new_chat())
        old = await replace_while_a_request_waits(setup=setup, client=client)
        replaced = client.session_id
        chat = await asyncio.wait_for(task, WAIT_S)
        assert client.session_id == replaced != old and chat.id == client.chat_id
        assert len(setup.creates()) == 2                       # no third session

    run(tmp_path, scenario, AgentSettings(model="opus"))


def test_404_for_a_command_after_the_stream_reader_made_a_new_session(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        task = asyncio.create_task(client.send_command("x", "voice", timeout_s=WAIT_S))
        old = await replace_while_a_request_waits(setup=setup, client=client)
        replaced = client.session_id
        with pytest.raises(DeliveryFailed) as failed:
            await asyncio.wait_for(task, WAIT_S)
        assert failed.value.reason == "session_gone"
        assert client.session_id == replaced != old and len(setup.creates()) == 2

    run(tmp_path, scenario, AgentSettings(model="opus"))


def test_new_chat_of_a_gone_session_starts_a_new_session(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        old = client.session_id
        assert old is not None
        del setup.broker.sessions[old]          # the stream stays open: the client still sees the session
        chat = await client.new_chat()
        assert client.session_id not in (None, old) and client.chat_id == chat.id
        assert setup.stored()["sessions"] == {"claude": client.session_id} and len(setup.creates()) == 2

    run(tmp_path, scenario)


def test_chat_event_changes_the_current_chat_and_goes_to_the_log(tmp_path: Path) -> None:
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        session_id = client.session_id
        assert session_id is not None
        handler = Collector(level=logging.INFO)
        logging.getLogger(logs.ROOT).addHandler(handler)
        try:
            # The agent starts a new chat itself, e.g. for /clear.
            new = setup.broker.add_chat(agent="claude", workspace="default")
            setup.broker.sessions[session_id]["chat"] = new
            setup.broker.push(session_id, "chat", {"agent": "claude", "session": session_id,
                                                   "chat": setup.broker.chat_body(chat_id=new)})
            await until(lambda: client.chat_id == new)
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
        event = next(e for e in setup.events if isinstance(e, ChatEvent))
        assert event.chat.id == new
        lines = [r.getMessage() for r in records if r.levelno == logging.INFO and new in r.getMessage()]
        assert lines and "default" in lines[0]

    run(tmp_path, scenario)


def test_stored_session_is_used(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        session_id = setup.broker.add_session(agent="claude", client="voice_code", user_id=USER,
                                              workspace="default")
        setup.store({"agent": "claude", "sessions": {"claude": session_id}})
        client = await started(setup)
        assert client.session is not None and client.session.session_id == session_id
        assert setup.creates() == [] and client.chat_id == setup.broker.sessions[session_id]["chat"]
        assert client.connected

    run(tmp_path, scenario)


@pytest.mark.parametrize("failure", ["busy", "unavailable"])
def test_chat_of_a_stored_session_is_known_when_the_instructions_fail(tmp_path: Path, failure: str) -> None:
    async def scenario(setup: Setup) -> None:
        session_id = setup.broker.add_session(agent="claude", client="voice_code", user_id=USER,
                                              workspace="default",
                                              state="working" if failure == "busy" else "idle")
        setup.store({"agent": "claude", "sessions": {"claude": session_id}})
        if failure == "unavailable":
            setup.broker.fail_next = (503, "agent_unavailable")     # the setting of the instructions fails
        client = await started(setup)
        assert client.session_id == session_id and setup.creates() == []
        assert client.chat_id == setup.broker.sessions[session_id]["chat"]

    run(tmp_path, scenario)


def test_chat_is_read_again_at_each_connect_of_the_session_stream(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        session_id = client.session_id
        assert session_id is not None
        # The current chat changes while the stream is down: the new stream gives no chat event.
        new = setup.broker.add_chat(agent="claude", user_id=USER, workspace="default")
        setup.broker.sessions[session_id]["chat"] = new
        setup.broker.close_streams(session_id)
        await until(lambda: client.chat_id == new)
        assert client.session_id == session_id and not any(isinstance(e, ChatEvent) for e in setup.events)

    run(tmp_path, scenario)


class HeldBroker(HttpBrokerClient):
    """The broker client; while ``hold`` is set and not done, each answer of a session read waits for it."""

    hold: asyncio.Event | None = None

    async def get_session(self, agent: str, session_id: str) -> Session:
        info = await super().get_session(agent=agent, session_id=session_id)
        if self.hold is not None:
            await self.hold.wait()
        return info


def test_an_older_read_of_the_session_does_not_overwrite_a_newer_chat(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        broker = HeldBroker(setup.broker.url, USERNAME, PASSWORD, "voice_code",
                            reconnect_interval=0.2)
        client = setup.make_client(link=BrokerLink(broker))
        await start_agent_client(client=client)
        await client.wait_state(lambda s: s is not None, WAIT_S)
        session_id = client.session_id
        assert session_id is not None
        path = f"/agents/claude/sessions/{session_id}"
        await until(lambda: any(r.method == "GET" and r.path == path for r in setup.broker.requests))
        broker.hold = asyncio.Event()
        setup.broker.close_streams(session_id)              # the reconnect reads the session; the answer waits
        await until(lambda: sum(r.method == "GET" and r.path == path for r in setup.broker.requests) == 2)
        new = setup.broker.add_chat(agent="claude", user_id=USER, workspace="default")
        setup.broker.change_chat(session_id=session_id, chat_id=new)   # a newer chat comes as an event
        await until(lambda: client.chat_id == new)
        broker.hold.set()                                   # the older answer comes now
        await asyncio.sleep(0.2)
        assert client.chat_id == new

    run(tmp_path, scenario)


def test_a_change_to_an_agent_with_a_stream_that_is_down_is_not_connected(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.connected
        setup.broker.stream_status = 503                    # each new session stream fails
        await client.select_agent("opencode")
        assert client.agent == "opencode" and not client.connected
        session_id = client.session_id
        setup.broker.stream_status = None
        await until(lambda: client.connected)
        assert any(r.method == "GET" and r.path == f"/agents/opencode/sessions/{session_id}"
                   for r in setup.broker.requests)          # the read at the connect

    run(tmp_path, scenario)


def test_stored_session_of_another_user_is_deleted_and_replaced(tmp_path: Path) -> None:
    """Two users never share an agent session: the session of the other user is deleted, its chat stays."""
    async def scenario(setup: Setup) -> None:
        session_id = setup.broker.add_session(agent="claude", client="voice_code", user_id="someone-else",
                                              workspace="default")
        chat_id = str(setup.broker.sessions[session_id]["chat"])
        setup.store({"agent": "claude", "sessions": {"claude": session_id}})
        handler = Collector()
        logging.getLogger(logs.ROOT).addHandler(handler)
        try:
            client = await started(setup)
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
        warnings = [line for line in handler.lines(logging.WARNING) if session_id in line]
        assert warnings and "someone-else" in warnings[0] and USER in warnings[0]
        assert any(r.method == "DELETE" and r.path == f"/agents/claude/sessions/{session_id}"
                   for r in setup.broker.requests)
        assert session_id not in setup.broker.sessions and chat_id in setup.broker.chats
        assert client.session_id is not None and client.session_id != session_id
        assert [body["user_id"] for body in setup.creates()] == [USER]
        assert setup.stored()["sessions"] == {"claude": client.session_id}

    run(tmp_path, scenario)


class FailingReads(HttpBrokerClient):
    """A broker client whose first reads of a session and first settings get no answer, as with a broker that
    starts later."""
    failures = 0

    async def get_session(self, agent: str, session_id: str) -> Session:
        if self.failures > 0:
            self.failures -= 1
            raise BrokerUnreachableError("no answer")
        return await super().get_session(agent=agent, session_id=session_id)

    async def set_session_settings(self, agent: str, session_id: str, model: str | None = None,
                                   effort: str | None = None, instructions: str | None = None) -> Session:
        raise BrokerUnreachableError("no answer")


def test_a_session_of_another_user_is_replaced_also_when_the_broker_is_down_at_the_start(tmp_path: Path) -> None:
    """The open cannot read the user: no event and no command goes through before the user is known."""
    async def scenario(setup: Setup) -> None:
        session_id = setup.broker.add_session(agent="claude", client="voice_code", user_id="someone-else",
                                              workspace="default")
        setup.store({"agent": "claude", "sessions": {"claude": session_id}})
        broker = FailingReads(setup.broker.url, USERNAME, PASSWORD, "voice_code",
                              reconnect_interval=0.2)
        broker.failures = 3                                          # the open, the connect, the first check
        client = setup.make_client(link=BrokerLink(broker))
        await start_agent_client(client=client)
        assert client.session_id == session_id and client.state is None      # the user is not known yet
        await client.send_command("run the tests", "text", timeout_s=WAIT_S)
        assert client.session_id not in (None, session_id) and session_id not in setup.broker.sessions
        assert [body["user_id"] for body in setup.creates()] == [USER]
        assert not any(getattr(event, "session", None) == session_id for event in setup.events)
        assert [r.path for r in setup.broker.requests if r.path.endswith("/commands")] == [
            f"/agents/claude/sessions/{client.session_id}/commands"]

    run(tmp_path, scenario)


def test_gone_session_is_replaced_by_a_new_session(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.store({"agent": "claude", "sessions": {"claude": "ses_gone"}})
        client = await started(setup)
        assert client.session is not None and client.session.session_id != "ses_gone"
        assert len(setup.creates()) == 1
        assert setup.stored()["sessions"] == {"claude": client.session.session_id}

    run(tmp_path, scenario)


def test_command_delivery_and_reply(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session is not None
        session_id = client.session.session_id
        command_id = await client.send_command("run the tests", "voice")
        assert setup.commands() == [{"id": command_id, "text": "run the tests", "mode": "voice"}]
        await client.wait_state(lambda s: s == SessionState.WORKING, WAIT_S)
        setup.broker.sessions[session_id]["state"] = "idle"
        setup.broker.push(session_id, "reply", {"agent": "claude", "session": session_id, "command_id": command_id,
                                                "message": "All tests pass.", "language": "en"})
        setup.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "idle"})
        await client.wait_state(lambda s: s == SessionState.IDLE, WAIT_S)
        await until(lambda: any(isinstance(e, ReplyEvent) for e in setup.events))
        reply = next(e for e in setup.events if isinstance(e, ReplyEvent))
        assert (reply.command_id, reply.message) == (command_id, "All tests pass.")

    run(tmp_path, scenario)


def test_typed_command_waits_in_the_queue_while_the_agent_is_busy(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session is not None
        session_id = client.session.session_id
        setup.broker.sessions[session_id]["state"] = "working"
        setup.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "working"})
        await client.wait_state(lambda s: s == SessionState.WORKING, WAIT_S)
        queued: list[bool] = []
        send = asyncio.create_task(client.send_command("next", "text", on_queued=queued.append, timeout_s=0.5))
        await until(lambda: queued == [True])
        await asyncio.sleep(0.8)       # longer than the delivery timeout: a busy agent does not count
        assert not send.done() and setup.commands() == []
        setup.broker.sessions[session_id]["state"] = "idle"
        setup.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "idle"})
        command_id = await asyncio.wait_for(send, WAIT_S)
        assert queued == [True, False] and [c["id"] for c in setup.commands()] == [command_id]

    run(tmp_path, scenario)


def test_command_goes_to_a_stopped_session(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session is not None
        session_id = client.session.session_id
        setup.broker.sessions[session_id]["state"] = "stopped"
        setup.broker.push(session_id, "state", {"agent": "claude", "session": session_id, "state": "stopped"})
        await client.wait_state(lambda s: s == SessionState.STOPPED, WAIT_S)
        command_id = await client.send_command("start again", "voice", timeout_s=WAIT_S)
        assert setup.commands() == [{"id": command_id, "text": "start again", "mode": "voice"}]

    run(tmp_path, scenario)


def test_delivery_to_an_unreachable_agent_gives_notices_then_fails(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.broker.stream_status = 503
        client = setup.make_client()
        await start_agent_client(client=client)
        waits: list[str] = []
        with pytest.raises(DeliveryFailed) as failed:
            await client.send_command("x", "voice", on_wait=waits.append, timeout_s=0.7, notice_s=0.2)
        assert failed.value.reason == "unreachable"
        assert waits and set(waits) == {"unreachable"} and setup.commands() == []

    run(tmp_path, scenario)


def test_agent_unavailable_is_unreachable_then_the_same_command_goes(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        setup.broker.fail_next = (503, "agent_unavailable")
        command_id = await client.send_command("x", "voice", timeout_s=WAIT_S)
        # The first try got 503; the retry sends the same command with the same ID.
        assert setup.commands() == [{"id": command_id, "text": "x", "mode": "voice"}] * 2

    run(tmp_path, scenario)


def test_404_for_a_command_drops_it_and_starts_a_new_session(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session is not None
        old = client.session.session_id
        del setup.broker.sessions[old]          # the stream stays open: the client still sees idle
        with pytest.raises(DeliveryFailed) as failed:
            await client.send_command("x", "voice", timeout_s=WAIT_S)
        assert failed.value.reason == "session_gone"
        await client.wait_state(lambda s: s == SessionState.IDLE, WAIT_S)
        assert client.session is not None and client.session.session_id != old
        assert client.chat_id == setup.broker.sessions[client.session.session_id]["chat"]
        # Only the try that got 404: the command does not go to the new session.
        assert len(setup.creates()) == 2 and len(setup.commands()) == 1
        assert setup.stored()["sessions"] == {"claude": client.session.session_id}

    run(tmp_path, scenario)


def test_other_error_refuses_the_command(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        setup.broker.fail_next = (400, "bad_request")
        with pytest.raises(DeliveryFailed) as failed:
            await client.send_command("x", "voice", timeout_s=WAIT_S)
        assert failed.value.reason == "refused"

    run(tmp_path, scenario)


def test_change_of_agent(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        with pytest.raises(AgentClientError, match="no agent nothing"):
            await client.select_agent("nothing")
        assert client.agent == "claude"
        await client.select_agent("opencode")
        await client.wait_state(lambda s: s is not None, WAIT_S)
        assert client.agent == "opencode"
        assert setup.creates()[-1] == {"client": "voice_code", "user_id": USER, "workspace": "default",
                                       "force": True, "model": "sonnet"}
        stored = setup.stored()
        assert stored["agent"] == "opencode"
        assert isinstance(stored["sessions"], dict) and set(stored["sessions"]) == {"claude", "opencode"}

    run(tmp_path, scenario, AgentSettings(models={"opencode": "sonnet"}))


def test_stored_agent_is_the_current_agent_at_the_start(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.store({"agent": "opencode", "sessions": {}})
        client = await started(setup)
        assert client.agent == "opencode"
        assert setup.broker.requests[0].path != "" and any("/agents/opencode/sessions" in r.path
                                                          for r in setup.broker.requests)

    run(tmp_path, scenario)


def test_old_session_stays_for_the_reply_then_closes(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session is not None
        old = client.session.session_id
        command_id = await client.send_command("long task", "voice")
        await client.wait_state(lambda s: s == SessionState.WORKING, WAIT_S)
        await client.select_agent("opencode")
        await client.wait_state(lambda s: s is not None, WAIT_S)
        await asyncio.sleep(0.2)
        assert setup.broker.open_streams(old) == 1           # the old agent still works
        setup.broker.sessions[old]["state"] = "idle"
        setup.broker.push(old, "reply", {"agent": "claude", "session": old, "command_id": command_id,
                                         "message": "finished", "language": "en"})
        setup.broker.push(old, "state", {"agent": "claude", "session": old, "state": "idle"})
        await until(lambda: setup.broker.open_streams(old) == 0)
        replies = [e for e in setup.events if isinstance(e, ReplyEvent)]
        assert [(r.agent, r.message) for r in replies] == [("claude", "finished")]
        assert client.agent == "opencode" and client.state == SessionState.IDLE

    run(tmp_path, scenario)


def test_old_idle_session_closes_at_once(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session is not None
        old = client.session.session_id
        await client.select_agent("opencode")
        await until(lambda: setup.broker.open_streams(old) == 0)

    run(tmp_path, scenario)


def test_a_new_session_uses_the_workspace_that_the_user_used_last(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        for name, changed in (("older", "2026-11-16T09:00:00Z"), ("newest", LATER), ("oldest", "2026-11-16T08:00:00Z")):
            chat = setup.broker.add_chat(agent="claude", user_id=USER, workspace=name)
            setup.broker.chats[chat]["last_modified"] = changed
        client = await started(setup)
        assert client.chat is not None and client.chat.workspace == "newest"
        assert setup.creates() == [{"client": "voice_code", "user_id": USER, "workspace": "newest", "force": True,
                                    "model": "opus"}]

    run(tmp_path, scenario)


def test_a_new_chat_stays_in_the_workspace_of_the_current_chat_or_takes_the_given_one(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert (await client.new_chat(workspace="project")).workspace == "project"
        setup.broker.add_chat(agent="claude", user_id=USER, workspace="other")
        assert (await client.new_chat()).workspace == "project"
        assert [body["workspace"] for body in setup.selects()] == ["project", "project"]
        assert all(body["force"] is True for body in setup.selects())
        assert await client.workspaces() == ["project", "default", "other", "x"]  # the current one first

    run(tmp_path, scenario)


def test_a_gone_session_starts_a_new_one_in_the_given_workspace(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        assert client.session_id is not None
        del setup.broker.sessions[client.session_id]
        assert (await client.new_chat(workspace="project")).workspace == "project"

    run(tmp_path, scenario)


@pytest.mark.parametrize(("first", "agent"), [("opencode", "opencode"), ("removed", "claude")])
def test_the_first_agent_is_the_one_of_the_user_if_the_broker_has_it(tmp_path: Path, first: str, agent: str) -> None:
    async def scenario(setup: Setup) -> None:
        setup.first_agent = first
        client = await started(setup)
        assert client.agent == agent and setup.stored()["agent"] is None

    run(tmp_path, scenario)


def test_the_deletion_of_a_chat_tells_an_agent_that_did_not_confirm(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        other = setup.broker.add_chat(agent="claude", user_id=USER, workspace="default")
        assert not (await client.delete_chat(chat_id=other)).waits
        setup.broker.hold_deletions = True
        current = client.chat_id
        assert current is not None
        result = await client.delete_chat(chat_id=current)
        assert result.waits and result.replaced is not None and client.chat_id == result.replaced.id
        assert [item.target for item in await client.link.deletions()] == [current]
        await client.link.drop_deletion(deletion_id=(await client.link.deletions())[0].id)
        assert await client.link.deletions() == []

    run(tmp_path, scenario)


def test_the_deletion_of_a_user_goes_to_each_agent(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        for agent in ("claude", "opencode"):
            setup.broker.add_chat(agent=agent, user_id=USER, workspace="default")
            setup.broker.add_chat(agent=agent, user_id="user-2", workspace="default")
        await client.link.delete_user(user_id=USER)
        for agent in ("claude", "opencode"):
            assert await client.link.chats(agent=agent, user_id=USER) == []
            assert len(await client.link.chats(agent=agent, user_id="user-2")) == 1

    run(tmp_path, scenario)


def test_control_and_configuration_act_on_one_agent(tmp_path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        client = await started(setup)
        link = client.link
        assert "claude" in {info.name for info in await link.agents()}
        result = await link.control(agent="claude", action="stop")
        assert result.agent == "claude" and setup.broker.agents["claude"] == "exited"
        assert {v.key for v in await link.config(agent="claude")} == {"claude.model", "log.level"}
        changed = await link.set_config(agent="claude", key="log.level", value="DEBUG")
        assert changed.value == "DEBUG" and setup.broker.config["claude"]["log.level"] == "DEBUG"
        with pytest.raises(ValueError):
            await link.control(agent="claude", action="delete")

    run(tmp_path, scenario)


def test_broker_log_event_goes_to_the_caller_and_not_to_the_log(tmp_path: Path) -> None:
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    async def scenario(setup: Setup) -> None:
        await started(setup)
        await until(lambda: setup.broker.broker_connects > 0)
        await asyncio.sleep(0.1)
        handler = Collector()
        logging.getLogger(logs.ROOT).addHandler(handler)
        try:
            setup.broker.push_broker("log", {"agent": "claude", "component": "api", "level": "ERROR",
                                             "time": "2026-12-06T10:00:00Z", "message": "it failed"})
            await until(lambda: any(isinstance(e, LogEvent) for e in setup.events))
        finally:
            logging.getLogger(logs.ROOT).removeHandler(handler)
        assert not [r for r in records if "it failed" in r.getMessage()]

    run(tmp_path, scenario)
