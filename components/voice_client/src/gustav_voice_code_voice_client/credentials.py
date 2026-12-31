"""The secrets: the credential store of maya-creds, and the secret references of voice_client.

The process owns the vault and the socket of the credential daemon. It makes the one store of the process and preloads
the secrets of each component one time, at the start. A missing secret raises SecretNotFoundError.

The configuration of voice_client has this section::

    credentials:
      secrets:
        broker_username: {system: "<system>", key: "<secret key>", env: "<VARIABLE>"}
        broker_password: ...
        database_password: ...
        admin_password: ...     # the password of the account "admin"
        hf_token: ...

The local file of the host gives the system of each secret.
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
    """The secret references of voice_client, in the vault of the process."""
    vault: str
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


def from_config(conf: cfg.ConfigFile, vault: str) -> Credentials:
    """The secret references of the configuration of voice_client, in ``vault``."""
    return Credentials(vault=vault,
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


def open_store(socket: str, vault: str, refs: Sequence[SecretRef]) -> CredentialStore:
    """Make the one credential store of the process. Preload each secret of ``refs`` in ``vault``. An empty
    ``socket``: no credential daemon, or CREDS_TRANSPORT_SOCKET."""
    store = CredentialStoreFactory.default(socket=socket)
    preload(store, vault, refs)
    return store


__all__ = ["CredentialStore", "CredentialStoreError", "Credentials", "SecretRef", "from_config", "open_store", "preload",
           "secret_ref"]
