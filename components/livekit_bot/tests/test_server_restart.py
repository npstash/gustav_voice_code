"""Functional tests of the restart of the LiveKit server after a change of its public address."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from fake_livekit import NEW_ADDRESS, OLD_ADDRESS, USER_PASSWORD, BotRig, FakeServer, make_bot_rig
from maya_creds import CredentialStore
from maya_hostops_client.fake import FakeHost, async_fake_hostops
from test_login import OWNER, Client, login, run

from gustav_voice_code_livekit_bot import server_restart
from gustav_voice_code_livekit_bot import settings as bot_settings
from gustav_voice_code_livekit_bot.addresses import resolve
from gustav_voice_code_livekit_bot.rooms import RoomLink
from gustav_voice_code_livekit_bot.server_restart import ServerRestart
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.jsontypes import JsonValue

GUEST = "user-2"
RESTART = ("containers.control", {"container": "livekit", "action": "restart"})
type Scenario = Callable[[BotRig, Client], Awaitable[None]]


async def restart_ended(rig: BotRig) -> None:
    async with asyncio.timeout(5):
        while rig.bot.restart is not None and rig.bot.restart.running:
            await asyncio.sleep(0.01)


def test_a_login_after_a_change_of_the_address_restarts_the_server_one_time(tmp_path: Path,
                                                                            store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200         # both addresses are the same
        assert (await login(client, GUEST, USER_PASSWORD))[0] == 200
        assert rig.host.calls == []
        rooms = [rig.room(OWNER), rig.room(GUEST)]
        rig.server.host_addresses = frozenset({NEW_ADDRESS})
        status, body, _ = await login(client, OWNER, USER_PASSWORD)
        assert (status, body["error"]) == (503, "unavailable")
        await restart_ended(rig)
        assert rig.host.calls == [RESTART]
        assert all(room.left for room in rooms) and rig.bot.rooms.user_ids() == []     # no participant delays the stop
        rig.server.addresses = frozenset({"172.21.0.4", NEW_ADDRESS})        # the server found its new address
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200
        assert rig.host.calls == [RESTART]

    lines = run(tmp_path, store, scenario)
    assert (f"WARNING LiveKit: the server restarts: it announces {OLD_ADDRESS}, but livekit.example.org is "
            f"{NEW_ADDRESS}") in lines
    assert "INFO LiveKit: the container livekit restarted" in lines


def test_a_login_during_the_restart_joins_no_room(tmp_path: Path, store: CredentialStore,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        gate = asyncio.Event()
        leave_all = rig.bot.rooms.leave_all

        async def slow() -> None:
            await leave_all()
            await gate.wait()

        monkeypatch.setattr(rig.bot.rooms, "leave_all", slow)
        rig.server.host_addresses = frozenset({NEW_ADDRESS})
        answers = await asyncio.gather(login(client, OWNER, USER_PASSWORD), login(client, GUEST, USER_PASSWORD))
        assert [answer[0] for answer in answers] == [503, 503]
        joins = len(rig.server.joins)
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 503
        assert len(rig.server.joins) == joins
        gate.set()
        await restart_ended(rig)
        assert rig.host.calls == [RESTART]

    run(tmp_path, store, scenario)


@pytest.mark.parametrize(("announced", "current"), [
    (None, {NEW_ADDRESS}),                                  # the SDK gives no statistics
    ({"172.21.0.4", "not an address"}, {NEW_ADDRESS}),      # the server announces no public address
    ({OLD_ADDRESS}, None),                                  # the name server gives no answer
    ({OLD_ADDRESS}, {"192.168.1.10"}),                      # the name server gives a local address
    ({OLD_ADDRESS}, {NEW_ADDRESS, OLD_ADDRESS}),            # one of the addresses is the same
])
def test_a_login_goes_on_when_no_difference_is_known(tmp_path: Path, store: CredentialStore,
                                                     announced: set[str] | None, current: set[str] | None) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rig.server.addresses = None if announced is None else frozenset(announced)
        rig.server.host_addresses = None if current is None else frozenset(current)
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200
        assert rig.host.calls == []

    run(tmp_path, store, scenario)


def test_an_address_that_does_not_come_does_not_hold_the_login(tmp_path: Path, store: CredentialStore,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_restart, "ADDRESS_WAIT_S", 0.05)

    async def never(server: FakeServer, host: str) -> frozenset[str]:
        await asyncio.Event().wait()
        return frozenset()

    monkeypatch.setattr(FakeServer, "resolve", never)

    async def scenario(rig: BotRig, client: Client) -> None:
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200
        assert rig.host.calls == []

    run(tmp_path, store, scenario)


def test_the_app_of_another_user_prevents_the_restart(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        session, sid, _ = await rig.connect(user=GUEST)
        rig.server.host_addresses = frozenset({NEW_ADDRESS})
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200
        assert rig.host.calls == [] and not session.left
        rig.server.app_leave(user=GUEST, sid=sid)
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 503
        await restart_ended(rig)
        assert rig.host.calls == [RESTART]

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("fails", [False, True])
def test_the_next_restart_waits_for_the_interval(tmp_path: Path, store: CredentialStore,
                                                 caplog: pytest.LogCaptureFixture, fails: bool) -> None:
    now = 1000.0
    root = logging.getLogger(logs.ROOT)

    async def main() -> None:
        nonlocal now
        rig = await make_bot_rig(tmp_path=tmp_path, store=store)
        root.addHandler(caplog.handler)                     # after the rig: it sets the handlers of the log again
        host = FakeHost(containers=[{"Names": ["/livekit"]}], failed={"containers.control"} if fails else set())
        restart = ServerRestart(rooms=rig.bot.rooms, hostops=async_fake_hostops(host), container="livekit",
                                public_url="wss://livekit.example.org", interval_s=300,
                                resolver=rig.server.resolve, clock=lambda: now)
        rig.server.host_addresses = frozenset({NEW_ADDRESS})
        user_id = rig.user_id(OWNER)

        async def check() -> bool:
            await rig.bot.rooms.join(user_id=user_id)
            started = await restart.start_if_needed(user_id=user_id)
            async with asyncio.timeout(5):
                while restart.running:
                    await asyncio.sleep(0.01)
            return started

        try:
            assert await check()
            now += 299
            assert not await check() and host.calls == [RESTART]
            now += 1
            assert await check() and host.calls == [RESTART, RESTART]
        finally:
            await restart.close()
            await rig.close()

    try:
        asyncio.run(main())
    finally:
        root.removeHandler(caplog.handler)
    failed = [record for record in caplog.records if "the restart of the container livekit failed" in record.message]
    assert [record.levelname for record in failed] == (["ERROR", "ERROR"] if fails else [])


def test_the_restart_can_be_off(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rig.server.host_addresses = frozenset({NEW_ADDRESS})
        assert rig.bot.restart is None
        assert (await login(client, OWNER, USER_PASSWORD))[0] == 200
        assert rig.host.calls == []

    run(tmp_path, store, scenario, changes={"livekit.restart_on_address_change": False})


def test_a_room_that_is_left_has_no_server_addresses(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: BotRig, client: Client) -> None:
        rooms: RoomLink = rig.bot.rooms
        assert await rooms.server_addresses(user_id=rig.user_id(OWNER)) == frozenset()

    run(tmp_path, store, scenario)


def test_the_resolver_gives_the_ipv4_addresses_of_a_name() -> None:
    assert asyncio.run(resolve("localhost")) == {"127.0.0.1"}


@pytest.mark.parametrize(("key", "value"), [("livekit.container", ""), ("livekit.hostops", " "),
                                            ("livekit.restart_interval_s", 0)])
def test_a_wrong_value_of_the_restart_is_refused(key: str, value: JsonValue) -> None:
    with pytest.raises(ConfigError):
        bot_settings.VALIDATORS[key](value)
