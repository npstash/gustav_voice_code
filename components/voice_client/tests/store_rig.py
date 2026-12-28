"""The database of the tests with the schema of the voice client."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import postgres_server
from postgres_server import PostgresServer

from gustav_voice_code_voice_client.database import Database, DatabaseLogin
from gustav_voice_code_voice_client.schema import SCHEMA_UPDATES


def database_login(server: PostgresServer, password: str = postgres_server.PASSWORD) -> DatabaseLogin:
    return DatabaseLogin(host="127.0.0.1", port=server.port, name=postgres_server.DATABASE,
                         role=postgres_server.ROLE, password=password)


@asynccontextmanager
async def open_database(server: PostgresServer) -> AsyncIterator[Database]:
    opened = Database(login=database_login(server=server), updates=SCHEMA_UPDATES, retry_interval=0.05)
    await opened.open()
    try:
        yield opened
    finally:
        await opened.close()


__all__ = ["database_login", "open_database"]
