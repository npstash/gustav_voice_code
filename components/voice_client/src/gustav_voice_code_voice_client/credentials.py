"""The secrets of the process: the credential store of maya-creds.

The configuration has this section::

    credentials:
      vault: ""      # the vault
      socket: ""     # the socket of the credential daemon; empty: no daemon
      secrets:
        broker_username: {system: "<system>", key: "<secret key>", env: "<VARIABLE>"}
        broker_password: ...
        database_password: ...
        admin_password: ...     # the password of the account "admin"
        hf_token: ...

The local file of the host gives the vault and the system of each secret. A process makes one
store and preloads each configured secret one time, at the start. A missing secret raises
SecretNotFoundError.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from maya_creds import CredentialStore, CredentialStoreError, CredentialStoreFactory

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client.jsontypes import JsonValue


@dataclass(frozen=True)
class SecretRef:
    """One secret of ``credentials.secrets``: the system and the key in the vault, and the environment variable."""
    system: str
    key: str
    env: str = ""


@dataclass(frozen=True)
class Credentials:
    """The ``credentials`` section. An empty ``socket``: no credential daemon, or CREDS_TRANSPORT_SOCKET."""
    vault: str
    socket: str
    broker_username: SecretRef
    broker_password: SecretRef
    database_password: SecretRef
    admin_password: SecretRef
    hf_token: SecretRef

    def refs(self) -> tuple[SecretRef, ...]:
        """Each secret reference of the section."""
        return (self.broker_username, self.broker_password, self.database_password, self.admin_password, self.hf_token)


def secret_ref(value: JsonValue) -> SecretRef:
    """The secret reference of a checked configuration value."""
    fields = cfg.as_str_map("secret", value)
    return SecretRef(system=fields["system"], key=fields["key"], env=fields.get("env", ""))


def from_config(conf: cfg.ConfigFile) -> Credentials:
    """The ``credentials`` section of the configuration."""
    return Credentials(vault=conf.get_str("credentials.vault"), socket=conf.get_str("credentials.socket"),
                       broker_username=secret_ref(conf.get("credentials.secrets.broker_username")),
                       broker_password=secret_ref(conf.get("credentials.secrets.broker_password")),
                       database_password=secret_ref(conf.get("credentials.secrets.database_password")),
                       admin_password=secret_ref(conf.get("credentials.secrets.admin_password")),
                       hf_token=secret_ref(conf.get("credentials.secrets.hf_token")))


def preload(store: CredentialStore, vault: str, refs: Sequence[SecretRef]) -> None:
    """Preload each secret of ``refs`` in ``vault`` into ``store``. A missing secret raises SecretNotFoundError."""
    with store.preload() as block:
        for ref in refs:
            block.read(vault=vault, system=ref.system, key=ref.key, env=ref.env or None)


def open_store(creds: Credentials, extra_refs: Sequence[SecretRef] = ()) -> CredentialStore:
    """Make the one credential store of the process. Preload each secret of ``creds`` and ``extra_refs``."""
    store = CredentialStoreFactory.default(socket=creds.socket)
    preload(store, creds.vault, [*creds.refs(), *extra_refs])
    return store


__all__ = ["CredentialStore", "CredentialStoreError", "Credentials", "SecretRef", "from_config", "open_store", "preload",
           "secret_ref"]
