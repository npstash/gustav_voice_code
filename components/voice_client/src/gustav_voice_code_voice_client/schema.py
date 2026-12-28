"""The tables of the voice client in PostgreSQL, as numbered schema updates.

A released update does not change: a change of the schema is a new update at the end.
"""
from __future__ import annotations

from typing import LiteralString

SCHEMA_UPDATES: tuple[LiteralString, ...] = (
    """
    CREATE TABLE account (
        user_id text PRIMARY KEY,
        username text NOT NULL UNIQUE,
        administrator boolean NOT NULL,
        password_hash text NOT NULL,
        discord boolean NOT NULL DEFAULT false,
        deleting boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now(),
        last_login timestamptz
    );
    CREATE TABLE deployed_password (
        username text PRIMARY KEY REFERENCES account (username) ON DELETE CASCADE,
        password_hash text NOT NULL
    );
    CREATE TABLE user_setting (
        user_id text NOT NULL REFERENCES account ON DELETE CASCADE,
        name text NOT NULL,
        value text NOT NULL,
        PRIMARY KEY (user_id, name)
    );
    CREATE TABLE conversation (
        user_id text NOT NULL REFERENCES account ON DELETE CASCADE,
        front_end text NOT NULL,
        agent text,
        PRIMARY KEY (user_id, front_end)
    );
    CREATE TABLE agent_session (
        user_id text NOT NULL,
        front_end text NOT NULL,
        agent text NOT NULL,
        session_id text NOT NULL,
        PRIMARY KEY (user_id, front_end, agent),
        FOREIGN KEY (user_id, front_end) REFERENCES conversation ON DELETE CASCADE
    );
    CREATE TABLE history_entry (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        user_id text NOT NULL REFERENCES account ON DELETE CASCADE,
        front_end text NOT NULL,
        time timestamptz NOT NULL,
        kind text NOT NULL,
        text text NOT NULL,
        original text,
        language text,
        notice_kind text,
        agent text NOT NULL,
        agent_session text,
        agent_chat text,
        command_id text,
        spoken_text text,
        spoken_words text
    );
    CREATE INDEX history_entry_conversation ON history_entry (user_id, front_end, id);
    CREATE INDEX history_entry_time ON history_entry (time);
    """,
)

__all__ = ["SCHEMA_UPDATES"]
