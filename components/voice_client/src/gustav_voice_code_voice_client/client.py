"""The API of voice_client: the shared part of the process and its conversations.

A process makes one ``VoiceClient``. A front end logs in a user, and opens a conversation with the session ID and a
``FrontEnd``. The same front end and the same user always get the same conversation. This API has no
dependency on a front end.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable, Sequence

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import downloader, history, logs, recording, settings
from gustav_voice_code_voice_client.agent_client import AgentClientError
from gustav_voice_code_voice_client.conversation import (LISTENING, RECORDING_STATES, SPEAKING, TRANSCRIBING, WORKING,
                                                         Conversation, FrontEnd, SpeechOff, UnknownEntry)
from gustav_voice_code_voice_client.credentials import (CredentialStore, CredentialStoreError, Credentials, SecretRef,
                                                        from_config, open_store)
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.plan import ModelPlan
from gustav_voice_code_voice_client.shared import SharedPart
from gustav_voice_code_voice_client.speech import Engines
from gustav_voice_code_voice_client.state import conversation_key
from gustav_voice_code_voice_client.users import DeletionWaitsError

log_watchdog = logs.get("watchdog")


class VoiceClient(SharedPart):
    """The voice client of the process: the shared part, and the conversations by their keys."""

    def __init__(self, conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore,
                 at_restart: Callable[[str], bool] = settings.applies_at_restart, *,
                 check: Callable[[cfg.ConfigFile], None] = settings.check_models,
                 engines: Engines | None = None):
        super().__init__(conf, creds, store, at_restart, release=self._release_user, check=check, engines=engines)
        self._conversations: dict[str, Conversation] = {}
        self._tasks: list[asyncio.Task[None]] = []

    # --- lifecycle -----------------------------------------------------------------------

    async def start(self) -> None:
        """Wait for the database, start the broker stream and the cleanup of the recordings and of the history."""
        await self.open_stores()
        self.link.start()
        loop = asyncio.get_running_loop()
        self._tasks.append(loop.create_task(self._cleanup_recordings()))
        self._tasks.append(loop.create_task(self._cleanup_history()))

    async def close(self) -> None:
        """Stop the cleanup and each conversation. Close the shared part."""
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        for conversation in self._conversations.values():
            await conversation.close()
        await self.close_shared()

    async def _cleanup_recordings(self) -> None:
        """Delete old recordings at the start and every RECORDING_CLEANUP_INTERVAL."""
        while True:
            try:
                await asyncio.to_thread(self.cleanup_recordings)
            except OSError as exc:
                log_watchdog.warning("Recording: cleanup failed: %s", exc)
            await asyncio.sleep(recording.CLEANUP_INTERVAL_S)

    def cleanup_recordings(self) -> list[str]:
        """Delete the old recordings of all conversations, never a current recording. Return their names."""
        current = {c.recorder.current for c in self._conversations.values() if c.recorder.current is not None}
        return recording.cleanup(
            root=settings.RECORDINGS_DIR, legacy_root=settings.LEGACY_RECORDINGS_DIR, current=current,
            retention_days=self.values.get_float("debug.recording.retention_days"),
            storage_max_mb=self.values.get_float("debug.recording.storage_max_mb"))

    async def _cleanup_history(self) -> None:
        """Delete old history entries at the start and every HISTORY_CLEANUP_INTERVAL."""
        while True:
            try:
                deleted = await self.history.delete_older(
                    retention_days=self.values.get_float("history.retention_days"))
                if deleted:
                    log_watchdog.info("History: deleted %d old entries", deleted)
            except DatabaseUnavailableError as exc:
                log_watchdog.warning("History: cleanup failed: %s", exc)
            await asyncio.sleep(history.CLEANUP_INTERVAL_S)

    # --- conversations -------------------------------------------------------------------

    def open_conversation(self, *, session_id: str, front_end: str, front: FrontEnd, history: bool = False,
                          settings_command: bool = False) -> Conversation:
        """The conversation of a front end and the user of a session: the open one, or a new one.

        Raise SessionEndedError for a session ID that is not valid at this front end. An open conversation keeps its
        ``FrontEnd`` and its options, and takes the session. Call ``start`` of a new conversation before its first
        use. ``history``: the history store is on. ``settings_command``: the commands have the command Settings.
        """
        session = self.users.session(session_id=session_id, front_end=front_end)
        key = conversation_key(front_end=front_end, user_id=session.user_id)
        found = self._conversations.get(key)
        if found is None:
            found = Conversation(self, front_end=front_end, user_id=session.user_id, front=front, history=history,
                                 settings_command=settings_command)
            self._conversations[key] = found
            log_watchdog.info("Conversation %s opened", key)
        found.take_session(session=session)
        return found

    async def _release_user(self, user_id: str) -> None:
        """Close the conversations of a deleted user. Delete its recordings and its data at the agents."""
        for key, conversation in list(self._conversations.items()):
            if conversation.user_id == user_id:
                del self._conversations[key]
                await conversation.close()
        try:
            await asyncio.to_thread(recording.delete_user, settings.RECORDINGS_DIR, user_id)
            await self.link.delete_user(user_id=user_id)
        except (OSError, AgentClientError) as exc:
            raise DeletionWaitsError(str(exc)) from exc

    def conversations(self) -> list[Conversation]:
        """The open conversations."""
        return list(self._conversations.values())


# --- start of a process ----------------------------------------------------------------------

def fetch_models(conf: cfg.ConfigFile, creds: Credentials, store: CredentialStore) -> int:
    """Download or copy the missing model files. Return 0, or 1 if a file is not available."""
    plan = ModelPlan(conf_get=conf.get, models_dir=settings.MODELS_DIR, languages=settings.load_languages())
    try:
        asyncio.run(downloader.fetch_all(plan.models, plan.names(), settings.MODELS_DIR,
                                         token=store.get_secret(vault=creds.vault, system=creds.hf_token.system,
                                                                key=creds.hf_token.key)))
    except (downloader.DownloadError, OSError) as exc:
        log_watchdog.error("Models not available: %s", exc)
        return 1
    return 0


def download_main(load: Callable[[], cfg.ConfigFile] = settings.load) -> int:
    """Only the model download. ``load`` loads the configuration of the process."""
    try:
        conf = load()
    except cfg.ConfigError as exc:
        print(f"error {exc}", file=sys.stderr)
        return 1
    logs.setup(conf.get_str_map("logging.levels"), settings.LOG_FILE, settings.COMPONENTS)
    logs.add_handler(logging.StreamHandler(sys.stdout))
    try:
        creds = from_config(conf)
        store = open_store(creds)
    except CredentialStoreError as exc:
        log_watchdog.error("Start failed: %s", exc)
        return 1
    return fetch_models(conf, creds, store)


def prepare(load: Callable[[], cfg.ConfigFile] = settings.load,
            front_refs: Callable[[cfg.ConfigFile], Sequence[SecretRef]] | None = None,
            ) -> tuple[cfg.ConfigFile, Credentials, CredentialStore] | None:
    """Load the configuration and the secrets, set up the logs and fetch the models. None: the start failed.

    ``load`` loads the configuration of the process. ``front_refs`` gives the secret references of a
    front end from the configuration. The store preloads them too.
    """
    try:
        conf = load()
    except cfg.ConfigError as exc:
        logs.setup({}, settings.LOG_FILE, settings.COMPONENTS)
        logs.get("watchdog").error("Configuration: %s", exc)
        return None
    logs.setup(conf.get_str_map("logging.levels"), settings.LOG_FILE, settings.COMPONENTS)
    try:
        creds = from_config(conf)
        store = open_store(creds, front_refs(conf) if front_refs is not None else ())
    except CredentialStoreError as exc:
        log_watchdog.error("Start failed: %s", exc)
        return None
    if fetch_models(conf, creds, store) != 0:
        return None
    return conf, creds, store


__all__ = ["Conversation", "FrontEnd", "LISTENING", "RECORDING_STATES", "SPEAKING", "SpeechOff", "TRANSCRIBING",
           "UnknownEntry", "VoiceClient", "WORKING",
           "download_main", "fetch_models", "prepare"]
