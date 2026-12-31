"""A web server for the tests of the parts that add their pages to it: the configuration of web with the values of
a test, and the login path for the users of a voice client of the test."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from gustav_voice_code_voice_client.config import ComponentConfig
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.users import Users
from gustav_voice_code_web import settings as web_settings
from gustav_voice_code_web.settings import Web, open_web


def web_config(tmp_path: Path, changes: Mapping[str, JsonValue] | None = None) -> ComponentConfig:
    """The configuration of web with the values of web.yaml of the test. The server listens only on the loopback
    address of the test machine."""
    local = tmp_path / "web.yaml"
    conf = web_settings.config(local_path=local).conf
    values: dict[str, JsonValue] = {"web.listen": ["127.0.0.1"], **(changes or {})}
    for key, value in values.items():
        conf.set(key, value)
    return web_settings.config(local_path=local)


def make_web(tmp_path: Path, users: Users, changes: Mapping[str, JsonValue] | None = None) -> Web:
    """The web server and the login path of the test for ``users``."""
    return open_web(values=web_config(tmp_path=tmp_path, changes=changes).values, users=users)


__all__ = ["make_web", "web_config"]
