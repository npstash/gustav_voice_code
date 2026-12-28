"""The token maker: the tokens of the LiveKit server for the app and for livekit_bot."""
from __future__ import annotations

import datetime

from livekit import api

ROOM_PREFIX = "voice_code."
BOT_IDENTITY = "voice_code.bot"      # LIVEKIT_IDENTITY: no user ID has a dot
BOT_TOKEN_TTL_S = 60.0


def room_of(user_id: str) -> str:
    """The room of a user."""
    return f"{ROOM_PREFIX}{user_id}"


class TokenMaker:
    """Makes tokens with the API key and the API secret of the LiveKit server. It calls no server API."""

    def __init__(self, api_key: str, api_secret: str, ttl_s: float):
        self._api_key = api_key
        self._api_secret = api_secret
        self.ttl_s = ttl_s

    def _token(self, identity: str, room: str, ttl_s: float) -> str:
        grants = api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True,
                                 can_publish_data=True, can_publish_sources=["microphone"],
                                 can_update_own_metadata=True)
        return (api.AccessToken(api_key=self._api_key, api_secret=self._api_secret)
                .with_identity(identity)
                .with_ttl(datetime.timedelta(seconds=ttl_s))
                .with_grants(grants)
                .to_jwt())

    def app_token(self, user_id: str) -> str:
        """The token of the app: only the room of the user, with the user ID as identity, for TOKEN_TTL."""
        return self._token(identity=user_id, room=room_of(user_id=user_id), ttl_s=self.ttl_s)

    def bot_token(self, user_id: str) -> str:
        """A token of livekit_bot for the room of a user. Each join gets a new one."""
        return self._token(identity=BOT_IDENTITY, room=room_of(user_id=user_id), ttl_s=BOT_TOKEN_TTL_S)
