"""What a front end gives to the start of the process.

Each front end has one front end start. The process reads its default file, its secret references and its
checks before it makes the voice client. Then the front end start makes the running front end with the
shared API of the voice client.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.credentials import CredentialStore, Credentials, SecretRef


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
        """The front end ID, e.g. ``discord``. The key ``frontends.<name>`` turns the front end on."""
        ...

    @property
    def config_file(self) -> Path:
        """The file of the default values of the front end."""
        ...

    @property
    def needs_web_server(self) -> bool:
        """The front end cannot work without the web server of the process."""
        ...

    @property
    def validators(self) -> Mapping[str, cfg.Validator]:
        """The validators of the keys of the front end."""
        ...

    def applies_at_restart(self, key: str) -> bool | None:
        """True if a key of the front end applies only after a restart. None: not a key of the front end."""
        ...

    def secret_refs(self, conf: cfg.ConfigFile) -> Sequence[SecretRef]:
        """The secrets of the front end. The store preloads them."""
        ...

    def check(self, conf: cfg.ConfigFile) -> None:
        """Raise ConfigError for a configuration with which the front end cannot start."""
        ...

    def open(self, client: VoiceClient, creds: Credentials, store: CredentialStore) -> RunningFrontEnd:
        """Make the front end. It opens its conversations with ``client`` only when it runs: the process loads
        the models first."""
        ...


__all__ = ["FrontEndStart", "RunningFrontEnd"]
