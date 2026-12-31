"""The configuration of the component web: its default file and its own local file web.yaml."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.users import Users
from gustav_voice_code_web.addresses import TRUSTED_PROXIES_KEY, Network, networks
from gustav_voice_code_web.login_limit import LoginLimit, RefusedLoginLog
from gustav_voice_code_web.logins import Logins
from gustav_voice_code_web.server import WebServer

COMPONENT = Path(__file__).resolve().parents[2]
CONFIG_FILE = COMPONENT / "config" / "config.yaml"
NAME = "web"
LOCAL_FILE = f"{NAME}.yaml"
LISTEN_KEY = "web.listen"
PORT_KEY = "web.port"


def _addresses(value: JsonValue) -> None:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
        raise cfg.ConfigError("give a list of addresses, e.g. 127.0.0.1")


def _networks(value: JsonValue) -> None:
    try:
        if not isinstance(value, list) or not all(isinstance(text, str) for text in value):
            raise ValueError
        networks(values=[str(text) for text in value])
    except ValueError:
        raise cfg.ConfigError("give a list of addresses or networks, e.g. 172.18.0.0/16; the list can be empty; "
                              "a prefix length of 0 is not allowed") from None


VALIDATORS: dict[str, cfg.Validator] = {
    LISTEN_KEY: _addresses,
    PORT_KEY: cfg.integer_range(low=1, high=65535),
    TRUSTED_PROXIES_KEY: _networks,
    "login.attempts_max": cfg.integer_range(low=1),
    "login.block_min": cfg.number_range(0.1),
    "login.user_attempts_max": cfg.integer_range(low=1),
}


def applies_at_restart(key: str) -> bool:
    """Each key of web applies only after a restart."""
    return True


def config(local_path: Path | None, path: Path = CONFIG_FILE) -> cfg.ComponentConfig:
    """The configuration of web, with its rule for a restart."""
    return cfg.ComponentConfig(name=NAME, conf=cfg.ConfigFile(path=path, validators=VALIDATORS, local_path=local_path),
                               at_restart=applies_at_restart)


def trusted_proxies(values: cfg.StartValues) -> list[Network]:
    """WEB_TRUSTED_PROXIES: the networks of the proxies whose X-Forwarded-For gives the address of a login."""
    return networks(values=[str(value) for value in values.get_list(TRUSTED_PROXIES_KEY)])


@dataclass
class Web:
    """The web server and its login path. Each part of the process adds its routes to ``server`` before the start."""
    server: WebServer
    logins: Logins
    refused: RefusedLoginLog

    async def start(self, values: cfg.StartValues, *, needed: bool) -> None:
        """Listen on WEB_LISTEN at WEB_PORT. ``needed``: no front end can work without the web server."""
        await self.server.start(addresses=cfg.as_str_list(LISTEN_KEY, values.get(LISTEN_KEY)),
                                port=values.get_int(PORT_KEY), needed=needed)

    async def close(self) -> None:
        await self.server.stop()
        self.refused.close()


def open_web(values: cfg.StartValues, users: Users) -> Web:
    """The web server and the login path of the configuration of web. The limit of the failed logins applies also to
    the check of the current password of ``users``."""
    refused = RefusedLoginLog()
    server = WebServer(trusted_proxies=trusted_proxies(values=values), refused=refused)
    limit = LoginLimit(attempts_max=values.get_int("login.attempts_max"),
                       block_s=values.get_float("login.block_min") * 60,
                       user_attempts_max=values.get_int("login.user_attempts_max"),
                       known=lambda username: users.known(username=username))
    logins = Logins(server=server, users=users, limit=limit, refused=refused)
    users.limit_logins(failed_logins=logins)
    return Web(server=server, logins=logins, refused=refused)


__all__ = ["CONFIG_FILE", "LOCAL_FILE", "NAME", "VALIDATORS", "Web", "applies_at_restart", "config", "open_web",
           "trusted_proxies"]
