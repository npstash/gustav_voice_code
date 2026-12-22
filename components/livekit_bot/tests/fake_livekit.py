"""A fake room server for the tests, and a rig with livekit_bot, a voice client with fakes and a fake app."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import jwt
from maya_creds import CredentialStore
from broker_fake import Script
from secrets_rig import CREDENTIALS, LIVEKIT_KEY_VALUE, LIVEKIT_SECRET_VALUE
from voice_rig import Rig, make_rig, reply_script

from gustav_voice_code_livekit_bot import messages
from gustav_voice_code_livekit_bot.frontend import LivekitBot
from gustav_voice_code_livekit_bot.sdk import RoomError, RoomEvents
from gustav_voice_code_livekit_bot.users import User, UserStoreError
from gustav_voice_code_livekit_bot import settings as bot_settings
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.config import ConfigFile
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.pcm import Pcm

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

    async def leave(self) -> None:
        self.left = True
        if self.server.sessions.get(self.room) is self:         # not the session of a later join
            del self.server.sessions[self.room]

    def items(self) -> list[JsonObject]:
        return [item for _, _, item in self.sent]

    def types(self) -> list[str]:
        return [str(item["type"]) for item in self.items()]


class FakeServer:
    """A room server in memory. ``down``: each join fails, as with a server that does not run."""

    def __init__(self) -> None:
        self.down = False
        self.joins: list[str] = []                 # the room of each join of livekit_bot
        self.failed_joins = 0
        self.sessions: dict[str, FakeSession] = {}
        self.hold_joins: asyncio.Event | None = None            # the answer to a join waits until it is set
        self._sid = 0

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

    def stop(self) -> None:
        """The server stops: each room connection ends without a request."""
        self.down = True
        sessions, self.sessions = list(self.sessions.values()), {}
        for session in sessions:
            session.left = True
            session.events.disconnected()

    # --- the app -----------------------------------------------------------------------------------

    def app_join(self, user: str) -> str:
        """The app of a user joins its room. Return the ID of its presence."""
        self._sid += 1
        sid = f"PA_{self._sid}"
        events = self.sessions[f"voice_code.{user}"].events
        events.participant_joined(user, sid)
        events.attributes(user, {})                 # as the SDK: the attributes of the new presence
        return sid

    def app_attributes(self, user: str, attributes: dict[str, str]) -> None:
        """The app of a user sets its participant attributes: all of them."""
        self.sessions[f"voice_code.{user}"].events.attributes(user, attributes)

    def app_leave(self, user: str, sid: str) -> None:
        self.sessions[f"voice_code.{user}"].events.participant_left(user, sid)

    async def call(self, user: str, method: str, body: JsonObject, caller: str | None = None) -> JsonObject:
        """An RPC call of the app. Raise RpcRefused as the app gets an RPC error."""
        answer = await self.sessions[f"voice_code.{user}"].events.rpc(method, caller or user, json.dumps(body))
        result = json.loads(answer)
        assert isinstance(result, dict)
        return result


class FakeUsers:
    """A user store in memory. ``broken``: the store is not readable. ``broken_with``: an error of the provider
    that is not its own."""

    def __init__(self, users: dict[str, tuple[str, bool]]):
        self.users = users
        self.broken = False
        self.broken_with: Exception | None = None

    def check(self, user: str, password: str) -> User | None:
        if self.broken_with is not None:
            raise self.broken_with
        if self.broken:
            raise UserStoreError("the user store is not readable")
        found = self.users.get(user)
        if found is None or found[0] != password:
            return None
        return User(id=user, administrator=found[1])

    def find(self, user: str) -> User | None:
        if self.broken_with is not None:
            raise self.broken_with
        if self.broken:
            raise UserStoreError("the user store is not readable")
        found = self.users.get(user)
        return User(id=user, administrator=found[1]) if found is not None else None


class BotRig:
    """livekit_bot with a fake room server, a fake user store and a voice client with fakes."""

    def __init__(self, rig: Rig, bot: LivekitBot, server: FakeServer, users: FakeUsers):
        self.rig, self.bot, self.server, self.users = rig, bot, server, users

    async def login(self, user: str, administrator: bool = True) -> FakeSession:
        """livekit_bot joins the room of a user, as after a login."""
        await self.bot.rooms.join(user=User(id=user, administrator=administrator))
        return self.server.sessions[f"voice_code.{user}"]

    async def connect(self, user: str, administrator: bool = True) -> tuple[FakeSession, str, JsonObject]:
        """A login, the join of the app and Hello. Return the session, the presence ID and the Welcome."""
        session = await self.login(user=user, administrator=administrator)
        sid = self.server.app_join(user=user)
        return session, sid, await self.server.call(user=user, method=messages.HELLO, body={"protocol": 1})

    async def close(self) -> None:
        await self.bot.rooms.close()
        await self.bot.endpoint.stop()
        await self.rig.close()


def load_with_bot(path: Path) -> ConfigFile:
    """The configuration of voice_client (the copy ``path``) and of livekit_bot."""
    return voice_settings.load(path, None, extra_paths=[bot_settings.CONFIG_FILE],
                               extra_validators=bot_settings.VALIDATORS)


async def make_bot_rig(tmp_path: Path, store: CredentialStore, script: Script = reply_script,
                       changes: dict[str, JsonValue] | None = None) -> BotRig:
    # The tests listen only on the loopback address of the test machine.
    all_changes: dict[str, JsonValue] = {"login.listen": ["127.0.0.1"], "livekit.public_url": "wss://livekit.example.org",
                                         "livekit.api_key": {"system": "Example LiveKit 01", "key": "api_key"},
                                         "livekit.api_secret": {"system": "Example LiveKit 01", "key": "api_secret"},
                                         **(changes or {})}
    rig = await make_rig(tmp_path=tmp_path, store=store, script=script, changes=all_changes, load=load_with_bot)
    server = FakeServer()
    users = FakeUsers({"user-1": ("password-1", True), "user-2": ("password-2", False)})
    bot = LivekitBot(rig.client, CREDENTIALS, store, server=server, users=users)
    bot.rooms.start()
    return BotRig(rig=rig, bot=bot, server=server, users=users)
