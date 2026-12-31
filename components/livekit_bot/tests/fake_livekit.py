"""A fake room server for the tests, and a rig with livekit_bot, a voice client with fakes and a fake app."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path

import jwt
from maya_creds import CredentialStore
from maya_hostops_client.fake import FakeHost, async_fake_hostops
from broker_fake import Script
from secrets_rig import CREDENTIALS, LIVEKIT_KEY_VALUE, LIVEKIT_SECRET_VALUE
from voice_rig import USER_PASSWORD, Rig, make_rig, reply_script

from gustav_voice_code_livekit_bot import messages
from gustav_voice_code_livekit_bot.connection import Connection
from gustav_voice_code_livekit_bot.frontend import LivekitBot
from gustav_voice_code_livekit_bot.sdk import RoomError, RoomEvents
from gustav_voice_code_livekit_bot import settings as bot_settings
from gustav_voice_code_voice_client.config import ComponentConfig
from gustav_voice_code_web.settings import Web
from web_rig import make_web
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.pcm import Pcm

OLD_ADDRESS, NEW_ADDRESS = "8.8.4.4", "8.8.8.8"      # public addresses; no test connects to them
API_KEY, API_SECRET = LIVEKIT_KEY_VALUE, LIVEKIT_SECRET_VALUE


class FakeSession:
    """livekit_bot in one fake room. It records what livekit_bot sends and plays."""

    def __init__(self, server: FakeServer, room: str, events: RoomEvents):
        self.server, self.room, self.events = server, room, events
        self.sent: list[tuple[str, str, JsonObject]] = []       # topic, identity, item
        self.speech_track = False
        self.played: list[str] = []
        self.cleared = 0
        self.left = False
        self.hold_sends: asyncio.Event | None = None            # a send waits until it is set
        self.hold_audio: asyncio.Event | None = None            # the audio track takes nothing until it is set
        self.hold_playout: asyncio.Event | None = None          # the end of the audio waits until it is set
        self.refuse_track = False                               # the room does not take the track speech

    async def send_text(self, topic: str, text: str, identity: str) -> None:
        if self.server.down or self.left:
            raise RoomError("the room is not connected")
        item = json.loads(text)
        assert isinstance(item, dict)
        if self.hold_sends is not None:
            await self.hold_sends.wait()
        self.sent.append((topic, identity, item))

    async def start_speech(self) -> None:
        if self.refuse_track:
            raise RoomError("the room did not take the track speech in 10 s")
        self.speech_track = True

    async def stop_speech(self) -> None:
        self.speech_track = False

    async def play(self, pcm: Pcm) -> None:
        if self.hold_audio is not None:
            await self.hold_audio.wait()
        if self.speech_track:
            self.played.append(pcm.data.decode())

    async def wait_playout(self) -> None:
        if self.hold_playout is not None:
            await self.hold_playout.wait()

    def clear_playback(self) -> None:
        self.cleared += 1

    async def server_addresses(self) -> frozenset[str]:
        if self.server.addresses is None:
            raise RuntimeError("the room isn't connected")
        return self.server.addresses

    async def leave(self) -> None:
        self.left = True
        if self.server.sessions.get(self.room) is self:         # not the session of a later join
            del self.server.sessions[self.room]

    def items(self) -> list[JsonObject]:
        return [item for _, _, item in self.sent]

    def types(self) -> list[str]:
        return [str(item["type"]) for item in self.items()]


class FakeServer:
    """A room server in memory. ``down``: each join fails, as with a server that does not run. The calls of the app
    get a username."""

    def __init__(self) -> None:
        self.down = False
        # The addresses that the server announces, and the ones of the host name of its public URL. None: an error.
        self.addresses: frozenset[str] | None = frozenset({"172.21.0.4", OLD_ADDRESS})
        self.host_addresses: frozenset[str] | None = frozenset({OLD_ADDRESS})
        self.joins: list[str] = []                 # the room of each join of livekit_bot
        self.failed_joins = 0
        self.sessions: dict[str, FakeSession] = {}
        self.hold_joins: asyncio.Event | None = None            # the answer to a join waits until it is set
        self._sid = 0
        self.ids: dict[str, str] = {}              # the user ID of each username of the test
        self.app_sessions: dict[str, str] = {}     # the session ID of the last login of each username

    async def join(self, url: str, token: str, events: RoomEvents) -> FakeSession:
        if self.down:
            self.failed_joins += 1
            raise RoomError("connection refused")
        claims = jwt.decode(token, API_SECRET, algorithms=["HS256"])
        room = str(claims["video"]["room"])
        self.joins.append(room)
        if self.hold_joins is not None:
            await self.hold_joins.wait()
        session = self.sessions[room] = FakeSession(server=self, room=room, events=events)
        return session

    async def resolve(self, host: str) -> frozenset[str]:
        """The resolver of the host names, for the public URL of the server."""
        assert host == "livekit.example.org"
        if self.host_addresses is None:
            raise OSError("Name or service not known")
        return self.host_addresses

    def stop(self) -> None:
        """The server stops: each room connection ends without a request."""
        self.down = True
        sessions, self.sessions = list(self.sessions.values()), {}
        for session in sessions:
            session.left = True
            session.events.disconnected()

    # --- the app -----------------------------------------------------------------------------------

    def _events(self, user: str) -> RoomEvents:
        return self.sessions[f"voice_code.{self.ids[user]}"].events

    def app_join(self, user: str) -> str:
        """The app of a user joins its room. Return the ID of its presence."""
        self._sid += 1
        sid = f"PA_{self._sid}"
        events = self._events(user=user)
        events.participant_joined(self.ids[user], sid)
        events.attributes(self.ids[user], {})                 # as the SDK: the attributes of the new presence
        return sid

    def app_attributes(self, user: str, attributes: dict[str, str]) -> None:
        """The app of a user sets its participant attributes: all of them."""
        self._events(user=user).attributes(self.ids[user], attributes)

    def app_leave(self, user: str, sid: str) -> None:
        self._events(user=user).participant_left(self.ids[user], sid)

    async def call(self, user: str, method: str, body: JsonObject, caller: str | None = None) -> JsonObject:
        """An RPC call of the app. Raise RpcRefused as the app gets an RPC error. A Hello without a session gets the
        one of the last login."""
        if method == messages.HELLO:
            body = {"session": self.app_sessions.get(user, ""), **body}
        answer = await self._events(user=user).rpc(method, self.ids[caller or user], json.dumps(body))
        result = json.loads(answer)
        assert isinstance(result, dict)
        return result


class BotRig:
    """livekit_bot with a fake room server and a voice client with fakes. It has the users ``user-1``, an
    administrator, and ``user-2``."""

    def __init__(self, rig: Rig, bot: LivekitBot, server: FakeServer, web: Web, host: FakeHost):
        self.rig, self.bot, self.server, self.web, self.host = rig, bot, server, web, host

    def user_id(self, user: str) -> str:
        return self.server.ids[user]

    def connection(self, user: str) -> Connection:
        """The connection object of a username."""
        return self.bot.connection_of(user_id=self.user_id(user))

    def joined(self, user: str) -> bool:
        return self.bot.rooms.joined(user_id=self.user_id(user))

    def room(self, user: str) -> FakeSession:
        """livekit_bot in the room of a username."""
        return self.server.sessions[f"voice_code.{self.user_id(user)}"]

    async def login(self, user: str) -> FakeSession:
        """A login of the app: a session, and livekit_bot joins the room of the user."""
        session = await self.rig.login(front_end="livekit", username=user)
        self.server.app_sessions[user] = session.id
        await self.bot.rooms.join(user_id=session.user_id)
        return self.room(user)

    async def connect(self, user: str) -> tuple[FakeSession, str, JsonObject]:
        """A login, the join of the app and Hello. Return the session, the presence ID and the Welcome."""
        session = await self.login(user=user)
        sid = self.server.app_join(user=user)
        return session, sid, await self.server.call(user=user, method=messages.HELLO, body={"protocol": 1})

    async def close(self) -> None:
        if self.bot.restart is not None:
            await self.bot.restart.close()
        await self.bot.rooms.close()
        await self.web.close()
        await self.rig.close()


def split_changes(changes: Mapping[str, JsonValue]) -> tuple[dict[str, JsonValue], dict[str, JsonValue],
                                                              dict[str, JsonValue]]:
    """The values of a test for the configuration of voice_client, of livekit_bot and of web, by their keys."""
    service: dict[str, JsonValue] = {}
    livekit: dict[str, JsonValue] = {}
    web: dict[str, JsonValue] = {}
    for key, value in changes.items():
        owner = livekit if key.startswith("livekit.") else web if key.startswith(("web.", "login.")) else service
        owner[key] = value
    return service, livekit, web


def livekit_config(tmp_path: Path, changes: Mapping[str, JsonValue] | None = None) -> ComponentConfig:
    """The configuration of livekit_bot with the values of livekit.yaml of the test."""
    local = tmp_path / "livekit.yaml"
    conf = bot_settings.config(local_path=local).conf
    values: dict[str, JsonValue] = {"livekit.public_url": "wss://livekit.example.org",
                                    "livekit.api_key": {"system": "Example LiveKit 01", "key": "api_key"},
                                    "livekit.api_secret": {"system": "Example LiveKit 01", "key": "api_secret"},
                                    **(changes or {})}
    for key, value in values.items():
        conf.set(key, value)
    return bot_settings.config(local_path=local)


async def make_bot_rig(tmp_path: Path, store: CredentialStore, script: Script = reply_script,
                       changes: dict[str, JsonValue] | None = None) -> BotRig:
    service, livekit, web_values = split_changes(changes=changes or {})
    rig = await make_rig(tmp_path=tmp_path, store=store, script=script, changes=service)
    server = FakeServer()
    for user, administrator in (("user-1", True), ("user-2", False)):
        server.ids[user] = (await rig.account(username=user, administrator=administrator)).user_id
    web = make_web(tmp_path=tmp_path, users=rig.client.users, changes=web_values)
    host = FakeHost(containers=[{"Names": ["/livekit"]}])
    bot = LivekitBot(client=rig.client, config=livekit_config(tmp_path=tmp_path, changes=livekit), web=web, store=store,
                     vault=CREDENTIALS.vault, server=server, hostops=async_fake_hostops(host), resolver=server.resolve)
    bot.rooms.start()
    return BotRig(rig=rig, bot=bot, server=server, web=web, host=host)


__all__ = ["API_KEY", "API_SECRET", "BotRig", "FakeServer", "FakeSession", "NEW_ADDRESS", "OLD_ADDRESS",
           "USER_PASSWORD", "livekit_config", "make_bot_rig", "split_changes"]
