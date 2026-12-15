"""Unit tests of livekit_bot: the user store, the login limit, the token maker and the room messages."""
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path

import jwt
import pytest
from fake_livekit import API_KEY, API_SECRET

from gustaw_voice_code_livekit_bot import messages
from gustaw_voice_code_livekit_bot.login import LoginLimit
from gustaw_voice_code_livekit_bot.messages import MessageError
from gustaw_voice_code_livekit_bot.tokens import BOT_IDENTITY, TokenMaker
from gustaw_voice_code_livekit_bot.users import FileUserStore, User, UserStoreError, make_store
from gustaw_voice_code_voice_client.jsontypes import JsonObject
from gustaw_voice_code_voice_client.pcm import Pcm

USERS = """users:
  owner:
    password: "a long password"
    administrator: true
  guest:
    password: "12345678"
  short:
    password: "1234567"
  Bad User:
    password: "a long password"
"""


def write(path: Path, text: str, stamp: int) -> None:
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(stamp, stamp))          # a new modification time, also on a coarse clock


def test_the_file_provider_checks_the_users_and_reads_a_changed_file_again(tmp_path: Path,
                                                                          caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "users.yaml"
    write(path, USERS, 1_000_000_000)
    store = make_store(provider="file", file=path)
    with caplog.at_level(logging.ERROR, logger="voice_code"):
        assert store.check(user="owner", password="a long password") == User(id="owner", administrator=True)
    assert store.check(user="guest", password="12345678") == User(id="guest", administrator=False)
    assert store.check(user="owner", password="a wrong password") is None
    assert store.check(user="nobody", password="a long password") is None
    assert store.check(user="short", password="1234567") is None        # shorter than PASSWORD_MIN: no user
    assert store.check(user="Bad User", password="a long password") is None
    errors = [record.getMessage() for record in caplog.records]
    assert any("short" in line and "8 characters" in line for line in errors)
    assert any("Bad User" in line for line in errors)
    assert not any("a long password" in line or "1234567" in line for line in errors)   # no password in the log
    write(path, USERS.replace("a long password", "another password"), 2_000_000_000)
    assert store.check(user="owner", password="a long password") is None           # the change applies at once
    assert store.check(user="owner", password="another password") is not None
    with pytest.raises(UserStoreError):
        make_store(provider="ldap", file=path)


def test_a_file_that_is_missing_or_not_valid_refuses_each_login_and_keeps_no_earlier_content(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "users.yaml"
    store = FileUserStore(path=path)
    with caplog.at_level(logging.ERROR, logger="voice_code"), pytest.raises(UserStoreError):
        store.check(user="owner", password="a long password")
    assert any("not readable" in record.getMessage() for record in caplog.records)
    write(path, USERS, 1_000_000_000)
    assert store.check(user="owner", password="a long password") is not None
    for stamp, text in ((2_000_000_000, "users: [a, b]\n"), (3_000_000_000, "users: {owner: {password: [\n")):
        write(path, text, stamp)
        with pytest.raises(UserStoreError):
            store.check(user="owner", password="a long password")
    write(path, USERS, 4_000_000_000)
    assert store.check(user="owner", password="a long password") is not None


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_login_limit_blocks_a_user_id_after_too_many_failed_logins() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, clock=clock)
    for _ in range(4):
        assert not limit.failed(user="owner")
        clock.now += 20                               # 4 failed logins in 80 s: only 3 are in the 60 s
    assert not limit.failed(user="owner") and limit.blocked_s(user="owner") == 0
    for _ in range(3):
        clock.now += 1
        assert not limit.failed(user="nobody")        # an unknown user ID counts too
    assert not limit.failed(user="nobody")
    assert limit.failed(user="nobody")                # the failed login number 5 in 60 s starts the block
    assert limit.blocked_s(user="nobody") == 1800 and limit.blocked_s(user="owner") == 0
    clock.now += 1799
    assert limit.blocked_s(user="nobody") == 1        # a login in the block does not extend it
    clock.now += 1
    assert limit.blocked_s(user="nobody") == 0
    assert not limit.failed(user="nobody")            # the count started again
    for _ in range(4):
        assert not limit.failed(user="guest")
    limit.succeeded(user="guest")                     # a login that succeeds starts the count again
    assert not limit.failed(user="guest") and limit.blocked_s(user="guest") == 0


def test_a_token_allows_only_the_room_of_its_user() -> None:
    maker = TokenMaker(api_key=API_KEY, api_secret=API_SECRET, ttl_s=60)
    claims = jwt.decode(maker.app_token(user="owner"), API_SECRET, algorithms=["HS256"])
    assert (claims["iss"], claims["sub"]) == (API_KEY, "owner")
    assert claims["video"] == {"roomJoin": True, "room": "voice_code.owner", "canPublish": True,
                               "canSubscribe": True, "canPublishData": True, "canPublishSources": ["microphone"]}
    assert 55 <= claims["exp"] - claims["nbf"] <= 65              # TOKEN_TTL
    bot = jwt.decode(maker.bot_token(user="owner"), API_SECRET, algorithms=["HS256"])
    assert (bot["sub"], bot["video"]["room"]) == (BOT_IDENTITY, "voice_code.owner")
    assert maker.app_token(user="guest") != maker.app_token(user="owner")
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(maker.app_token(user="owner"), "another secret of the same length 0123", algorithms=["HS256"])


def test_each_call_of_the_app_is_checked_against_its_schema() -> None:
    hello = messages.Hello.of(body={"protocol": 1, "unknown_field": True})
    assert (hello.protocol, hello.speech_side, hello.app_version) == (1, "service", None)   # an unknown field is ignored
    assert messages.Hello.of(body={"protocol": 2, "speech_side": "app", "app_version": "0.1.0"}).speech_side == "app"
    typed = messages.TypedCommand.of(body={"request": "r1", "text": "run the tests"})
    assert (typed.request, typed.text) == ("r1", "run the tests")
    run = messages.CommandRun.of(body={"request": "r2", "command": "agent", "choice": 2, "value": None})
    assert (run.command, run.choice, run.value) == ("agent", 2, None)
    assert messages.CommandRun.of(body={"request": "r3", "command": "status"}).choice is None
    report = messages.PlaybackReport.of(body={"output": "o1", "index": 0, "event": "started"})
    assert (report.output, report.index, report.event) == ("o1", 0, "started")
    assert messages.LoginRequest.of(body={"user": "owner", "password": "x"}).user == "owner"
    bad: list[tuple[Callable[[JsonObject], object], JsonObject]] = [
        (messages.Hello.of, {}), (messages.Hello.of, {"protocol": "1"}), (messages.Hello.of, {"protocol": True}),
        (messages.Hello.of, {"protocol": 1, "speech_side": "phone"}),
        (messages.TypedCommand.of, {"request": "r1"}), (messages.TypedCommand.of, {"request": "", "text": "x"}),
        (messages.TypedCommand.of, {"request": "r" * 65, "text": "x"}), (messages.TypedCommand.of, {"request": 1, "text": "x"}),
        (messages.CommandRun.of, {"request": "r1"}), (messages.CommandRun.of, {"request": "r1", "command": "agent", "choice": "2"}),
        (messages.CommandRun.of, {"request": "r1", "command": "agent", "value": 5}),
        (messages.PlaybackReport.of, {"output": "o1", "index": 0, "event": "paused"}),
        (messages.PlaybackReport.of, {"output": "o1", "event": "ended"}),
        (messages.LoginRequest.of, {"user": "owner"}), (messages.LoginRequest.of, {"user": "owner", "password": 5})]
    for check, body in bad:
        with pytest.raises(MessageError):
            check(body)
    for text in ("not json", "[1, 2]", '"text"'):
        with pytest.raises(MessageError):
            messages.parse(text=text)


def test_the_items_for_the_app_have_the_fields_of_their_schemas() -> None:
    assert messages.login_error("blocked", "Wait.", retry_after_s=5) == {"error": "blocked", "message": "Wait.",
                                                                         "retry_after_s": 5}
    assert "retry_after_s" not in messages.login_error("invalid_login", "No.")
    state = messages.state_item(state="Working", muted=True, agent="claude", agent_state="working", chat=None,
                                status=("editing a.py", "en"))
    assert state == {"type": "state", "state": "Working", "muted": True, "agent": "claude", "agent_state": "working",
                     "chat": None, "status": "editing a.py", "status_language": "en"}
    long_text = "ż" * (messages.ENTRY_TEXT_MAX // 2 + 10)            # 2 bytes for each character
    cut = messages.cut(text=long_text)
    assert cut.endswith(" (cut)") and len(cut.encode()) <= messages.ENTRY_TEXT_MAX + 6
    assert messages.cut(text="short") == "short"
    sounds = messages.sounds_item(sounds=[(1, Pcm(b"\x01\x00" * 100, 48000))])
    assert sounds["type"] == "sounds" and json.loads(messages.encode(item=sounds)) == sounds
    import base64
    import io
    import wave
    first = sounds["sounds"]
    assert isinstance(first, list) and isinstance(first[0], dict)
    with wave.open(io.BytesIO(base64.b64decode(str(first[0]["wav"]))), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()) == (48000, 1, 2, 100)
