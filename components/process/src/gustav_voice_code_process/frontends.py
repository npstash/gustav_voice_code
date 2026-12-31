"""What a front end gives to the start of the process.

Each front end has one front end start. The process reads the configuration of the front end, its secret references
and its checks before it makes the voice client. Then the front end start makes the running front end with the
shared API of the voice client, the configuration of the front end and the web server.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.credentials import CredentialStore, SecretRef
from gustav_voice_code_web.settings import Web


class RunningFrontEnd(Protocol):
    """A front end of the process."""

    async def run(self) -> int:
        """Run until the front end ends. Return its exit code: 0, or 1 for an error."""
        ...

    async def stop(self) -> None:
        """End the front end. ``run`` returns."""
        ...


class FrontEndStart(Protocol):
    """The entry of a front end for the start of the process."""

    @property
    def name(self) -> str:
        """The front end ID, e.g. ``discord``. The key ``frontends.<name>`` turns the front end on. The local file of
        the front end is ``<name>.yaml``."""
        ...

    @property
    def needs_web_server(self) -> bool:
        """The front end cannot work without the web server of the process."""
        ...

    def config(self, local_path: Path | None) -> cfg.ComponentConfig:
        """The configuration of the front end: its default file and its local file ``local_path``."""
        ...

    def secret_refs(self, conf: cfg.ConfigFile) -> Sequence[SecretRef]:
        """The secrets of the front end. The store preloads them."""
        ...

    def check(self, conf: cfg.ConfigFile) -> None:
        """Raise ConfigError for a configuration of the front end with which it cannot start."""
        ...

    def open(self, client: VoiceClient, config: cfg.ComponentConfig, web: Web, store: CredentialStore,
             vault: str) -> RunningFrontEnd:
        """Make the front end. It opens its conversations with ``client`` only when it runs: the process loads
        the models first. ``store`` and ``vault`` give its secrets."""
        ...


__all__ = ["FrontEndStart", "RunningFrontEnd"]
