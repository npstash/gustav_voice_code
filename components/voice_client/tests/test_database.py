"""CI tests of the connection to the database and of the schema updates."""
import asyncio

import pytest
from postgres_server import PostgresServer
from store_rig import database_login, open_database

from gustav_voice_code_voice_client.accounts import AccountStore
from gustav_voice_code_voice_client.database import Database, DatabaseUnavailableError, SchemaTooNewError
from gustav_voice_code_voice_client.schema import SCHEMA_UPDATES


def test_the_start_waits_for_the_database(database: PostgresServer, caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> None:
        await asyncio.to_thread(database.stop)
        opened = Database(login=database_login(server=database), updates=SCHEMA_UPDATES, retry_interval=0.05)
        opening = asyncio.ensure_future(opened.open())
        await asyncio.sleep(0.4)
        assert not opening.done()
        await asyncio.to_thread(database.start)
        await asyncio.wait_for(opening, 10)
        assert await AccountStore(database=opened).accounts() == []
        await opened.close()

    asyncio.run(scenario())
    waits = [record.getMessage() for record in caplog.records if "waits for the database" in record.getMessage()]
    assert 1 <= len(waits) <= 3                       # one line for each reason, not one for each try


def test_a_call_fails_while_the_database_is_down_and_works_after_it(database: PostgresServer) -> None:
    async def scenario() -> None:
        async with open_database(server=database) as opened:
            store = AccountStore(database=opened)
            await store.add(username="owner", administrator=False, password_hash="x")
            await asyncio.to_thread(database.stop)
            for _ in range(2):
                with pytest.raises(DatabaseUnavailableError):
                    await store.accounts()
            await asyncio.to_thread(database.start)
            assert [account.username for account in await store.accounts()] == ["owner"]

    asyncio.run(scenario())


def test_each_schema_update_runs_one_time(database: PostgresServer) -> None:
    async def scenario() -> None:
        updates = ("CREATE TABLE one (n integer)", "INSERT INTO one VALUES (1)")
        for count in (1, 2, 2):
            opened = Database(login=database_login(server=database), updates=updates[:count], retry_interval=0.05)
            await opened.open()
            async with opened.transaction() as connection:
                rows = await (await connection.execute("SELECT n FROM one")).fetchall()
            assert rows == [(1,)] * (count - 1)
            await opened.close()
        older = Database(login=database_login(server=database), updates=updates[:1], retry_interval=0.05)
        with pytest.raises(SchemaTooNewError):         # an older version must not write into a newer schema
            await older.open()
        await older.close()

    asyncio.run(scenario())


def test_the_password_is_in_no_text_of_the_login_and_of_an_error(database: PostgresServer,
                                                                 caplog: pytest.LogCaptureFixture) -> None:
    login = database_login(server=database, password="a-wrong-password")
    assert "a-wrong-password" not in repr(login)

    async def scenario() -> None:
        opened = Database(login=login, updates=SCHEMA_UPDATES, retry_interval=0.05)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(opened.open(), 0.5)
        await opened.close()

    asyncio.run(scenario())
    assert "waits for the database" in caplog.text and "a-wrong-password" not in caplog.text
