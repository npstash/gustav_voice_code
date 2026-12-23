"""Unit tests of livekit_bot: the user store, the login limit, the token maker and the room messages."""
import asyncio
import importlib
import itertools
import logging
import math
import os
import struct
import traceback
import warnings
from collections.abc import Callable, Iterator
from pathlib import Path

import jwt
import pytest
from fake_livekit import API_KEY, API_SECRET
from fake_rtc import AudioSource, Participant, Room, fake_sdk

from gustav_voice_code_livekit_bot import messages
from gustav_voice_code_livekit_bot import settings as bot_settings
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_livekit_bot.addresses import NO_ADDRESS, TRUSTED_PROXIES_KEY, client_address, networks
from gustav_voice_code_livekit_bot.login import LimitStart, LoginLimit
from gustav_voice_code_livekit_bot.messages import MessageError
from gustav_voice_code_livekit_bot.tokens import BOT_IDENTITY, TokenMaker
from gustav_voice_code_livekit_bot.sdk import RoomError
from gustav_voice_code_livekit_bot.users import FileUserStore, User, UserStoreError, make_store
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.history import HistoryEntry
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue
from gustav_voice_code_voice_client.pcm import Pcm
from gustav_voice_code_voice_client.timing import SpokenWord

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
    assert any("the entry 3 has no password of at least 8 characters" in line for line in errors)
    assert any("the key of the entry 4 is not a user ID" in line for line in errors)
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


def test_the_login_limit_blocks_an_address_after_too_many_failed_logins() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, clock=clock)
    nothing, block = LimitStart(address=False, user=False), LimitStart(address=True, user=False)
    for number in range(4):
        assert limit.failed(user=f"user-{number}", address="a") == nothing       # each user ID counts
        clock.now += 500                              # 5 failed logins in 2000 s: only 4 are in the 1800 s
    assert limit.failed(user="owner", address="a") == nothing and limit.refused_s(user="owner", address="a") == 0
    for _ in range(4):
        clock.now += 15                               # a slow guess
        assert limit.failed(user="owner", address="b") == nothing
    limit.succeeded(user="guest", address="b")        # a login that succeeds changes no count
    assert limit.failed(user="owner", address="b") == block   # the failed login number 5 in 1800 s
    assert limit.refused_s(user="owner", address="b") == limit.refused_s(user="guest", address="b") == 1800
    assert limit.refused_s(user="owner", address="c") == 0    # the user ID is not blocked
    clock.now += 1799
    assert limit.refused_s(user="owner", address="b") == 1    # a login in the block does not extend it
    clock.now += 1
    assert limit.refused_s(user="owner", address="b") == 0
    assert limit.failed(user="owner", address="b") == nothing     # the count started again


def test_one_try_each_15_s_from_one_address_gets_few_password_checks_in_a_day() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, clock=clock)
    checks = 0
    for _ in range(5760):
        if limit.refused_s(user="owner", address="a") == 0:
            checks += 1
            limit.failed(user="owner", address="a")
        clock.now += 15
    assert checks <= 5 * 48


def test_the_login_limit_limits_a_user_id_to_its_known_addresses() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, user_attempts_max=20, clock=clock, known_addresses_max=3)
    limit.succeeded(user="owner", address="home")
    for number in range(19):
        assert not limit.failed(user="owner", address=f"a{number // 5}").user
        clock.now += 1
    assert limit.refused_s(user="owner", address="new") == 0
    assert limit.failed(user="owner", address="a4") == LimitStart(address=False, user=True)   # number 20
    assert limit.refused_s(user="owner", address="new") == 1800       # also for the right password
    assert limit.refused_s(user="owner", address="home") == 0         # a known address is not limited
    assert limit.refused_s(user="guest", address="new") == 0          # another user ID is not limited
    for _ in range(4):
        assert limit.failed(user="owner", address="home") == LimitStart(address=False, user=False)
    assert limit.failed(user="owner", address="home").address         # a known address has its own block
    assert limit.refused_s(user="owner", address="home") == 1800
    clock.now += 1800
    assert limit.refused_s(user="owner", address="new") == 0 and limit.tracked_users == 0
    for address in ("work", "train", "hotel"):                       # the oldest known address goes
        limit.succeeded(user="owner", address=address)
    limit.succeeded(user="owner", address="work")
    for number in range(20):
        limit.failed(user="owner", address=f"b{number // 4}")
    assert [limit.refused_s(user="owner", address=address) > 0 for address in ("home", "work", "train", "hotel")] \
        == [True, False, False, False]


def test_many_addresses_get_few_password_checks_of_one_user_id_in_a_day() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=5, block_s=1800, user_attempts_max=20, clock=clock)
    checks = 0
    for second in range(0, 86400, 10):                                # a new address every 10 s
        address = f"a{second}"
        if limit.refused_s(user="owner", address=address) == 0:
            checks += 1
            limit.failed(user="owner", address=address)
        clock.now += 10
    assert checks <= 20 * 48


def test_the_address_of_a_login_is_the_last_one_of_the_header_that_a_trusted_proxy_gives() -> None:
    trusted = networks(values=["172.18.0.0/16", "10.0.0.1", "fd00:1::/64"])
    proxy = "172.18.0.5"
    cases: list[tuple[str | None, list[str], str | None]] = [
        ("203.0.113.9", [], "203.0.113.9"),                                   # a client with no proxy
        ("fe80::1%eth0", [], "fe80::/64"),
        (proxy, ["198.51.100.1"], "198.51.100.1"),
        (proxy, ["6.6.6.6, 198.51.100.1"], "198.51.100.1"),                   # the client wrote the first one
        (proxy, ["6.6.6.6", "198.51.100.1"], "198.51.100.1"),                 # two headers
        (proxy, ["198.51.100.1, 10.0.0.1 ,172.18.0.9"], "198.51.100.1"),      # a second trusted proxy
        (proxy, ["2001:db8:1:2:aaaa:bbbb:cccc:dddd"], "2001:db8:1:2::/64"),   # an IPv6 network is one address
        (proxy, ["::ffff:198.51.100.1"], "198.51.100.1"),                     # IPv4 in the IPv6 form
        ("fd00:1::5", ["198.51.100.1"], "198.51.100.1"),
        ("::ffff:172.18.0.5", ["198.51.100.1"], "198.51.100.1"),
        (None, ["198.51.100.1"], NO_ADDRESS), ("a unix socket", [], NO_ADDRESS),
        # The address of the client is not known.
        ("203.0.113.9", ["198.51.100.1"], None),                              # a sender that is not trusted
        ("172.19.0.5", ["198.51.100.1"], None),
        (proxy, ["198.51.100.1, unknown"], None),                             # no address
        (proxy, ["198.51.100.1:4711"], None),
        (proxy, ["172.18.0.9, 10.0.0.1"], None),                              # only trusted proxies
        (proxy, [""], None),
        (proxy, [], None)]                                                    # no header
    for peer, forwarded, expected in cases:
        found = client_address(peer=peer, forwarded=forwarded, trusted=trusted)
        assert found.address == expected, (peer, forwarded)
        assert (TRUSTED_PROXIES_KEY in found.problem) is (expected is None)   # the cause names the key
    not_trusted = client_address(peer="172.19.0.5", forwarded=["hunter2, 198.51.100.1"], trusted=trusted)
    assert "the sender 172.19.0.5 " in not_trusted.problem and "hunter2" not in not_trusted.problem
    no_client = client_address(peer=proxy, forwarded=["hunter2"], trusted=trusted)
    assert f"the trusted proxy {proxy} " in no_client.problem and "hunter2" not in no_client.problem
    assert client_address(peer=proxy, forwarded=[], trusted=[]).address == proxy             # the default: no proxy
    assert client_address(peer=proxy, forwarded=["198.51.100.1"], trusted=[]).address is None


def test_a_login_with_no_known_address_has_only_the_limit_of_its_user_id() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=2, block_s=1800, user_attempts_max=5, clock=clock)
    for _ in range(4):
        assert limit.failed(user="owner", address=None) == LimitStart(address=False, user=False)
        assert limit.refused_s(user="owner", address=None) == 0       # no block of an address
    assert limit.tracked_addresses == 0
    limit.succeeded(user="owner", address=None)                       # it makes no known address
    assert limit.failed(user="owner", address=None) == LimitStart(address=False, user=True)
    assert limit.refused_s(user="owner", address=None) == limit.refused_s(user="owner", address="new") == 1800
    assert limit.refused_s(user="guest", address=None) == 0


def test_the_trusted_proxies_are_a_list_of_addresses_or_networks() -> None:
    check = bot_settings.VALIDATORS[TRUSTED_PROXIES_KEY]
    good: list[JsonValue] = [[], ["172.18.0.0/16"], ["172.18.0.5", "fd00:1::/64"]]
    not_valid: list[JsonValue] = ["172.18.0.0/16", ["caddy"], [5], ["172.18.0.0/40"], None,
                                  ["0.0.0.0/0"], ["172.18.0.0/16", "::/0"]]       # each sender is a proxy
    for value in good:
        check(value)
    for bad in not_valid:
        with pytest.raises(ConfigError, match="give a list of addresses or networks"):
            check(bad)


def test_the_committed_configuration_addresses_livekit_by_container_name() -> None:
    conf = voice_settings.load(path=voice_settings.CONFIG_FILE, local_path=None, extra_paths=[bot_settings.CONFIG_FILE],
                               extra_validators=bot_settings.VALIDATORS)
    assert conf.get_str("livekit.url") == "ws://livekit:7880"
    assert conf.get("login.listen") == ["0.0.0.0"]


def test_a_token_allows_only_the_room_of_its_user() -> None:
    maker = TokenMaker(api_key=API_KEY, api_secret=API_SECRET, ttl_s=60)
    claims = jwt.decode(maker.app_token(user="owner"), API_SECRET, algorithms=["HS256"])
    assert (claims["iss"], claims["sub"]) == (API_KEY, "owner")
    assert claims["video"] == {"roomJoin": True, "room": "voice_code.owner", "canPublish": True,
                               "canSubscribe": True, "canPublishData": True, "canPublishSources": ["microphone"],
                               "canUpdateOwnMetadata": True}
    assert 55 <= claims["exp"] - claims["nbf"] <= 65              # TOKEN_TTL
    bot = jwt.decode(maker.bot_token(user="owner"), API_SECRET, algorithms=["HS256"])
    assert (bot["sub"], bot["video"]["room"]) == (BOT_IDENTITY, "voice_code.owner")
    assert maker.app_token(user="guest") != maker.app_token(user="owner")
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(maker.app_token(user="owner"), "another secret of the same length 0123", algorithms=["HS256"])


def test_each_call_of_the_app_is_checked_against_its_schema() -> None:
    assert messages.Hello.of(body={"protocol": 1}) == messages.Hello(protocol=1, app_version=None)
    assert messages.Hello.of(body={"protocol": 2, "app_version": "0.1.0"}) == messages.Hello(protocol=2,
                                                                                           app_version="0.1.0")
    assert messages.Hello.of(body={"protocol": 1, "unknown_field": True}) == messages.Hello(protocol=1,
                                                                                           app_version=None)  # ignored
    typed = messages.TypedCommand.of(body={"request": "r1", "text": "run the tests"})
    assert (typed.request, typed.text) == ("r1", "run the tests")
    run = messages.CommandRun.of(body={"request": "r2", "command": "agent", "choice": 2, "value": None})
    assert (run.command, run.choice, run.value) == ("agent", 2, None)
    assert messages.CommandRun.of(body={"request": "r3", "command": "status"}).choice is None
    assert messages.LoginRequest.of(body={"user": "owner", "password": "x"}).user == "owner"
    assert messages.TypedCommand.of(body={"request": "r", "text": "half \ud83d"}).text == "half \ufffd"
    assert messages.CommandRun.of(body={"request": "r", "command": "agent", "value": "\ude00"}).value == "\ufffd"
    assert messages.encode(item={"text": "half \ud83d"}) == '{"text":"half \ufffd"}'
    bad: list[tuple[Callable[[JsonObject], object], JsonObject]] = [
        (messages.Hello.of, {}), (messages.Hello.of, {"protocol": "1"}), (messages.Hello.of, {"protocol": True}),
        (messages.TypedCommand.of, {"request": "r1"}), (messages.TypedCommand.of, {"request": "", "text": "x"}),
        (messages.TypedCommand.of, {"request": "r" * 65, "text": "x"}), (messages.TypedCommand.of, {"request": 1, "text": "x"}),
        (messages.CommandRun.of, {"request": "r1"}), (messages.CommandRun.of, {"request": "r1", "command": "agent", "choice": "2"}),
        (messages.CommandRun.of, {"request": "r1", "command": "agent", "value": 5}),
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
    state = messages.state_item(state="Working", muted=True, hold=True, replay=7, agent="claude",
                                agent_state="working", chat=None, status=("editing a.py", "en"))
    assert state == {"type": "state", "state": "Working", "muted": True, "hold": True, "replay": 7,
                     "agent": "claude", "agent_state": "working", "chat": None, "status": "editing a.py", "status_language": "en"}
    assert messages.AppAttributes.of(attributes={}) == messages.AppAttributes(
        hold=False, guard_enabled=None, guard_phrase=None)
    assert messages.AppAttributes.of(attributes={
        "voice_code.hold": "true", "voice_code.guard_enabled": "false", "voice_code.guard_phrase": "^go",
        "other": "x"}) == messages.AppAttributes(hold=True, guard_enabled=False, guard_phrase="^go")
    assert messages.AppAttributes.of(attributes={
        "voice_code.hold": "yes", "voice_code.guard_enabled": "True", "voice_code.guard_phrase": ""}) == \
        messages.AppAttributes(hold=False, guard_enabled=None, guard_phrase=None)
    assert messages.HOLD_ATTRIBUTE not in messages.METHODS
    assert messages.Replay.of(body={"entry": 7, "active": True, "later": 1}) == messages.Replay(entry=7, active=True)
    bad_replays: list[JsonObject] = [{}, {"entry": 7}, {"active": True}, {"entry": "7", "active": True},
                                     {"entry": True, "active": True}, {"entry": 0, "active": True},
                                     {"entry": 2 ** 63, "active": True}, {"entry": 7, "active": 1}]
    for bad in bad_replays:
        with pytest.raises(MessageError):
            messages.Replay.of(body=bad)
    long_text = "ż" * (messages.ENTRY_TEXT_MAX // 2 + 10)            # 2 bytes for each character
    cut = messages.cut(text=long_text)
    assert cut.endswith(" (cut)") and len(cut.encode()) <= messages.ENTRY_TEXT_MAX + 6
    assert messages.cut(text="short") == "short"
    assert messages.welcome(conversation="livekit/owner", user="owner", administrator=False, load=3) == {
        "protocol": 1, "conversation": "livekit/owner", "user": "owner", "administrator": False, "load": 3}
    words = (SpokenWord(start=0, end=3, start_ms=0, end_ms=200), SpokenWord(start=4, end=9, start_ms=250, end_ms=700))
    stored = HistoryEntry(conversation="livekit/owner", kind="reply", text="See `main.py`.", agent="claude",
                          language="en", spoken_text="See main.", spoken_words=words, id=7)
    assert messages.entry_item(entry=stored, entry_id=7, history=True) == {
        "type": "entry", "id": 7, "kind": "reply", "text": "See `main.py`.", "original": None, "language": "en",
        "notice_kind": None, "agent": "claude", "history": True, "spoken_text": "See main.",
        "spoken_words": [{"start": 0, "end": 3, "start_ms": 0, "end_ms": 200},
                         {"start": 4, "end": 9, "start_ms": 250, "end_ms": 700}]}
    fresh = HistoryEntry(conversation="livekit/owner", kind="typed", text="run it", agent="claude")
    assert messages.entry_item(entry=fresh, entry_id=None, history=False) == {
        "type": "entry", "id": None, "kind": "typed", "text": "run it", "original": None, "language": None,
        "notice_kind": None, "agent": "claude", "history": False, "spoken_text": None, "spoken_words": None}
    assert messages.speech_timing_item(entry=7, words=words[:1]) == {
        "type": "speech_timing", "entry": 7, "words": [{"start": 0, "end": 3, "start_ms": 0, "end_ms": 200}]}


SECRET = "hunter2horse"
MALFORMED = {
    "a key two times": f"users:\n  owner:\n    password: first {SECRET}\n    password: {SECRET}\n",
    "an open quote": f"users:\n  owner:\n    password: \"{SECRET}\n    administrator: true\n",
    "a colon in the value": f"users:\n  owner:\n    password: {SECRET}: more {SECRET}\n",
    "a leading @": f"users:\n  owner:\n    password: @{SECRET}\n",
    "a leading *": f"users:\n  owner:\n    password: *{SECRET}\n",
    "a leading !": f"users:\n  owner:\n    password: !{SECRET} x\n",
    "a tab": f"users:\n  owner:\n\tpassword: {SECRET}\n",
    "a password that is no user ID as a key": "users:\n  Hunter2horse!:\n    password: short\n",
    "a wrong tag": f"users:\n  owner:\n    password: !!bool {SECRET}\n",
    "an anchor two times": f"users:\n  owner:\n    password: &a {SECRET} &a\n  other: &a\n    password: &a {SECRET}\n"
                           "    administrator: 1\n",
    "a deep nesting": f"users:\n  owner:\n    password: {SECRET}\n    x: " + "[" * 5000 + "\n",
    "the password as a key": f"users:\n  {SECRET}:\n  owner:\n    password: short\n",
}


class Collector(logging.Handler):
    """Each record as a process writes it, with its traceback."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(logging.Formatter("%(levelname)s %(message)s").format(record))


@pytest.fixture
def collected() -> Iterator[list[str]]:
    handler = Collector()
    logging.getLogger("voice_code").addHandler(handler)
    yield handler.lines
    logging.getLogger("voice_code").removeHandler(handler)


@pytest.mark.parametrize("form", sorted(MALFORMED))
def test_a_mistake_in_the_user_store_file_writes_no_part_of_a_password(tmp_path: Path, collected: list[str],
                                                                     form: str) -> None:
    path = tmp_path / "users.yaml"
    path.write_text(MALFORMED[form], encoding="utf-8")
    store = FileUserStore(path=path)
    try:
        with warnings.catch_warnings(record=True) as shown:
            warnings.simplefilter("always")
            store.check(user="owner", password="no password")
        assert shown == []                                      # a warning of the library quotes the line
    except UserStoreError as exc:
        text = "".join(traceback.format_exception(exc))         # also the causes and the contexts of the error
        assert SECRET not in text and "hunter2" not in text
    assert any(line.startswith("ERROR User store: ") for line in collected)
    assert not any("hunter2" in line.lower() or "horse" in line for line in collected)


def test_a_file_that_is_no_utf_8_gives_the_error_of_the_store_and_the_place_of_a_yaml_error(
        tmp_path: Path, collected: list[str]) -> None:
    path = tmp_path / "users.yaml"
    path.write_bytes(b"users:\n  owner:\n    password: caf\xe9 12345678\n")
    with pytest.raises(UserStoreError):
        FileUserStore(path=path).check(user="owner", password="x")
    assert any("UnicodeDecodeError" in line for line in collected)
    path.write_text(MALFORMED["a leading @"], encoding="utf-8")
    with pytest.raises(UserStoreError):
        FileUserStore(path=path).check(user="owner", password="x")
    assert any("ScannerError in line 3, column 15" in line for line in collected)


def test_the_same_error_of_the_user_store_is_in_the_log_one_time_in_a_minute(tmp_path: Path,
                                                                            collected: list[str]) -> None:
    clock = Clock()
    store = FileUserStore(path=tmp_path / "users.yaml", clock=clock)
    for _ in range(50):                                          # each login reads the file
        with pytest.raises(UserStoreError):
            store.check(user="owner", password="x")
    assert len(collected) == 1
    clock.now += 60
    with pytest.raises(UserStoreError):
        store.find(user="owner")
    assert len(collected) == 2


def test_a_user_store_file_that_others_can_read_gives_a_warning(tmp_path: Path, collected: list[str]) -> None:
    path = tmp_path / "users.yaml"
    write(path, USERS, 1_000_000_000)
    path.chmod(0o644)
    store = FileUserStore(path=path)
    assert store.find(user="owner") == User(id="owner", administrator=True) and store.find(user="nobody") is None
    assert sum(line.startswith("WARNING User store: each user of the machine can read") for line in collected) == 1
    write(path, USERS, 2_000_000_000)
    path.chmod(0o640)
    collected.clear()
    assert store.find(user="owner") is not None and not any("WARNING" in line for line in collected)


def test_the_login_limit_has_a_maximum_of_addresses_and_of_user_ids_and_keeps_the_users_that_exist() -> None:
    clock = Clock()
    limit = LoginLimit(attempts_max=2, block_s=1800, user_attempts_max=2, clock=clock, tracked_max=100,
                       known=lambda user: user == "owner")
    assert not limit.failed(user="owner", address="o1").user
    assert limit.failed(user="owner", address="o2").user                         # the limit of a user that exists
    for number in range(5000):                                                   # random user IDs and addresses
        limit.failed(user=f"random-{number}", address=f"a{number}")
        assert limit.tracked_users <= 100 and limit.tracked_addresses <= 100
    for number in range(500):                                                    # the ones that get a block
        limit.failed(user=f"blocked-{number}", address=f"b{number}")
        limit.failed(user=f"blocked-{number}", address=f"b{number}")
        assert limit.tracked_users <= 100 and limit.tracked_addresses <= 100
    assert limit.refused_s(user="owner", address="new") == 1800
    assert limit.refused_s(user="blocked-499", address="new") == limit.refused_s(user="nobody", address="b499") == 1800
    assert limit.refused_s(user="blocked-0", address="new") == limit.refused_s(user="nobody", address="b0") == 0
    clock.now += 1800                                                            # each ended entry is gone
    assert limit.refused_s(user="nobody", address="new") == 0
    assert limit.tracked_users == limit.tracked_addresses == 0
    assert not limit.failed(user="owner", address="o3").user
    for number in range(200):
        limit.failed(user=f"random-{number}", address=f"a{number}")
    assert limit.failed(user="owner", address="o4").user                         # its count stayed in the flood


def test_a_password_that_utf_8_cannot_hold_skips_its_user_only(tmp_path: Path, collected: list[str]) -> None:
    path = tmp_path / "users.yaml"
    path.write_text('users:\n  owner:\n    password: "hunter2horse \\ud83d"\n  guest:\n    password: a long password\n',
                    encoding="utf-8")
    store = FileUserStore(path=path)
    assert store.check(user="owner", password="hunter2horse \ud83d") is None and store.find(user="owner") is None
    assert store.check(user="guest", password="half \ud83d") is None
    assert store.check(user="guest", password="a long password") == User(id="guest", administrator=False)
    assert any("the password of the entry 1 is not a text of UTF-8" in line for line in collected)
    assert not any("hunter2" in line for line in collected)


def test_the_warning_for_the_mode_of_the_user_store_comes_one_time_in_a_minute(tmp_path: Path,
                                                                             collected: list[str]) -> None:
    path = tmp_path / "users.yaml"
    path.write_text(MALFORMED["a wrong tag"], encoding="utf-8")
    path.chmod(0o644)
    clock = Clock()
    store = FileUserStore(path=path, clock=clock)
    for seconds in (0, 1, 1, 60):                                # each check reads the file that is not valid
        clock.now += seconds
        with pytest.raises(UserStoreError):
            store.find(user="owner")
    assert sum("each user of the machine can read" in line for line in collected) == 2


class SilentEvents:
    """The events of a room that nobody needs."""

    def __init__(self) -> None:
        self.ended = 0

    def disconnected(self) -> None:
        self.ended += 1


def test_a_failed_registration_leaves_the_room_before_the_join_fails() -> None:
    """livekit_bot must not stay in a room that it cannot serve."""
    events = SilentEvents()
    with fake_sdk():
        server = importlib.import_module("gustav_voice_code_livekit_bot.livekit_sdk").LivekitServer()
        with pytest.raises(RoomError, match="no registration"):
            asyncio.run(server.join("ws://example.org", "token", events))
    assert Room.left == 1 and events.ended == 1


def test_a_publish_of_the_track_speech_that_does_not_end_fails_after_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        module = importlib.import_module("gustav_voice_code_livekit_bot.livekit_sdk")
        monkeypatch.setattr(module, "PUBLISH_TIMEOUT_S", 0.2)
        Participant.publish_never_ends = True
        session = module.LivekitSession(room=Room(), events=SilentEvents())
        with pytest.raises(RoomError, match="did not take the track speech"):
            await asyncio.wait_for(session.start_speech(), 3)
        Participant.publish_never_ends = False
        await session.start_speech()                                         # a later publish works
        await session.play(sine(rate=48000, seconds=0.1))
        assert AudioSource.made[-1].data

    with fake_sdk():
        asyncio.run(scenario())


def sine(rate: int, seconds: float) -> Pcm:
    count = int(rate * seconds)
    return Pcm(struct.pack(f"<{count}h", *(round(8000 * math.sin(2 * math.pi * 440 * n / rate)) for n in range(count))),
               rate)


def largest_step(data: bytes) -> int:
    samples: tuple[int, ...] = struct.unpack(f"<{len(data) // 2}h", data)
    return max(abs(after - before) for before, after in itertools.pairwise(samples))


def test_the_audio_track_gets_each_sample_rate_as_the_one_rate_of_its_source() -> None:
    """The source of the SDK refuses a frame with another rate. The voices have different rates."""
    async def scenario() -> None:
        session = importlib.import_module("gustav_voice_code_livekit_bot.livekit_sdk").LivekitSession(
            room=Room(), events=SilentEvents())
        await session.play(sine(rate=22050, seconds=0.1))                    # no track yet: nothing plays
        await session.start_speech()
        source, = AudioSource.made

        async def output(parts: list[Pcm]) -> bytes:
            source.data = b""
            for part in parts:
                await session.play(part)
            await session.wait_playout()
            return source.data

        assert (source.sample_rate, source.num_channels) == (48000, 1)
        for rate in (48000, 22050, 16000, 24000):                            # one output of each rate
            assert abs(len(await output([sine(rate=rate, seconds=0.5)])) / 2 / 48000 - 0.5) < 0.001
        mixed = await output([sine(rate=rate, seconds=0.5) for rate in (22050, 16000, 48000, 24000)])
        assert abs(len(mixed) / 2 / 48000 - 2.0) < 0.002                     # no lost tail at a change of the rate
        assert source.waits == 5

        # The cuts between the parts of one rate are not in the audio.
        whole = sine(rate=22050, seconds=0.5)
        pieces = [Pcm(whole.data[start:start + 1470], 22050) for start in range(0, len(whole.data), 1470)]
        assert await output(pieces) == await output([whole])
        assert largest_step(await output(pieces)) < 1000                     # a sine of 440 Hz has steps of 460

        # A cut output leaves no rest for the next one.
        source.data = b""
        await session.play(sine(rate=22050, seconds=0.5))
        session.clear_playback()
        cut = len(source.data)
        await session.play(whole)
        await session.wait_playout()
        assert source.data[cut:] == await output([whole])
        assert await output([Pcm(b"", 22050)]) == b""

    with fake_sdk():
        asyncio.run(scenario())
