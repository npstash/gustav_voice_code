"""The stored state of the conversations: the current agent and the agent session ID of each agent."""
from __future__ import annotations

from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.database import Database, DatabaseUnavailableError

log = logs.get("server_client")


def conversation_key(front_end: str, user_id: str) -> str:
    """The key of the conversation of a front end and a user."""
    return f"{front_end}/{user_id}"


class ConversationState:
    """The entry of one conversation: its current agent and its agent session ID of each agent.

    The conversation works with the values in memory. A failed write gives a WARNING: the next write has all values.
    """

    def __init__(self, database: Database, front_end: str, user_id: str):
        self._database = database
        self.front_end = front_end
        self.user_id = user_id
        self.agent: str | None = None
        self.sessions: dict[str, str] = {}

    async def load(self) -> None:
        """Read the entry. A missing entry is empty. Raise DatabaseUnavailableError."""
        key = (self.user_id, self.front_end)
        async with self._database.transaction() as connection:
            rows = await connection.execute("SELECT agent FROM conversation WHERE user_id = %s AND front_end = %s", key)
            row = await rows.fetchone()
            rows = await connection.execute("SELECT agent, session_id FROM agent_session "
                                            "WHERE user_id = %s AND front_end = %s", key)
            sessions = await rows.fetchall()
        self.agent = str(row[0]) if row is not None and row[0] is not None else None
        self.sessions = {str(agent): str(session_id) for agent, session_id in sessions}

    async def save(self) -> None:
        """Write the entry: the current agent and all agent session IDs."""
        key = (self.user_id, self.front_end)
        try:
            async with self._database.transaction() as connection:
                # No row for a user that is deleted: the select gives none.
                rows = await connection.execute(
                    "INSERT INTO conversation (user_id, front_end, agent) "
                    "SELECT user_id, %s, %s FROM account WHERE user_id = %s AND NOT deleting "
                    "ON CONFLICT (user_id, front_end) DO UPDATE SET agent = excluded.agent",
                    (self.front_end, self.agent, self.user_id))
                if rows.rowcount == 0:
                    return
                await connection.execute("DELETE FROM agent_session WHERE user_id = %s AND front_end = %s", key)
                for agent, session_id in self.sessions.items():
                    await connection.execute(
                        "INSERT INTO agent_session (user_id, front_end, agent, session_id) VALUES (%s, %s, %s, %s)",
                        (*key, agent, session_id))
        except DatabaseUnavailableError as exc:
            log.warning("The agent sessions of %s are not stored: %s",
                        conversation_key(front_end=self.front_end, user_id=self.user_id), exc)


__all__ = ["ConversationState", "conversation_key"]
