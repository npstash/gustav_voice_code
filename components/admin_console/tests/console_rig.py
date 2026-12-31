"""A console for the tests: a voice client with fakes, and a small browser that keeps the cookie and the token."""
from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from maya_creds import CredentialStore
from voice_rig import USER_PASSWORD, Rig, make_rig

from gustav_voice_code_admin_console import settings as console_settings
from gustav_voice_code_admin_console.console import COOKIE, AdminConsole
from gustav_voice_code_voice_client import settings as voice_settings
from gustav_voice_code_voice_client.config import ComponentConfig, ConfigFile, log_level
from gustav_voice_code_web.settings import open_web
from web_rig import web_config
from gustav_voice_code_voice_client.jsontypes import JsonValue

type Client = TestClient[web.Request, web.Application]

OWNER = "owner"            # an administrator
GUEST = "guest"


@dataclass(frozen=True)
class Answer:
    status: int
    text: str
    headers: Mapping[str, str]

    @property
    def shown(self) -> str:
        """The text of the page as a person sees it: no tags, and one space between the words."""
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", self.text)).split())


class Browser:
    """The cookie has the attribute Secure, and the test server has no HTTPS: the browser of the test sends the
    cookie itself. ``token``: the token of the forms of the last page."""

    def __init__(self, client: Client):
        self._client = client
        self.cookie: str | None = None
        self.token = ""

    async def request(self, method: str, path: str, *, form: Mapping[str, str] | None = None,
                      headers: Mapping[str, str] | None = None, follow: bool = True) -> Answer:
        sent = {**({"Cookie": f"{COOKIE}={self.cookie}"} if self.cookie is not None else {}), **(headers or {})}
        async with self._client.request(method, path, data=form, headers=sent, allow_redirects=False) as response:
            answer = Answer(status=response.status, text=await response.text(), headers=dict(response.headers))
            if COOKIE in response.cookies:
                self.cookie = response.cookies[COOKIE].value or None
        found = re.search(r'name="token" value="([^"]+)"', answer.text)
        self.token = found.group(1) if found is not None else self.token
        if follow and answer.status == 303:
            return await self.request("GET", answer.headers["Location"])
        return answer

    async def get(self, path: str) -> Answer:
        return await self.request("GET", path)

    async def send(self, path: str, **fields: str) -> Answer:
        """Send a form with the token of the last page, and follow the way back to the page."""
        return await self.request("POST", path, form={"token": self.token, **fields})

    async def login(self, username: str = OWNER, password: str = USER_PASSWORD) -> Answer:
        return await self.request("POST", "/admin/login", form={"username": username, "password": password})


@dataclass
class ConsoleRig:
    rig: Rig
    console: AdminConsole
    client: Client
    restarts: list[str]
    configs: dict[str, ComponentConfig]

    def browser(self) -> Browser:
        return Browser(client=self.client)

    async def logged_in(self) -> Browser:
        browser = self.browser()
        assert (await browser.login()).status == 200
        return browser


def levels_config(tmp_path: Path) -> ComponentConfig:
    """A configuration with the log levels, as the one of the process owns them."""
    path = tmp_path / "process-config.yaml"
    path.write_text("logging:\n  levels:\n" + "".join(f"    {name}: INFO\n" for name in voice_settings.COMPONENTS),
                    encoding="utf-8")
    return ComponentConfig(name="process", at_restart=lambda key: not key.startswith("logging.levels."),
                           conf=ConfigFile(path, {f"logging.levels.{name}": log_level
                                                  for name in voice_settings.COMPONENTS},
                                           local_path=tmp_path / "process.yaml"))


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[ConsoleRig], Awaitable[None]],
        changes: Mapping[str, JsonValue] | None = None) -> None:
    """``changes``: the values of voice_client, and of web for the keys of web and of the login limit."""
    async def main() -> None:
        service = {key: value for key, value in (changes or {}).items() if not key.startswith(("web.", "login."))}
        rig = await make_rig(tmp_path=tmp_path, store=store, changes=service)
        await rig.account(username=OWNER, administrator=True)
        await rig.account(username=GUEST)
        restarts: list[str] = []
        web = web_config(tmp_path=tmp_path, changes={key: value for key, value in (changes or {}).items()
                                                     if key.startswith(("web.", "login."))})
        configs = {
            "process": levels_config(tmp_path=tmp_path),
            "voice_client": ComponentConfig(name="voice_client", conf=rig.client.conf,
                                            at_restart=voice_settings.applies_at_restart,
                                            check=voice_settings.check_models),
            "web": web,
            "console": console_settings.config(local_path=tmp_path / "console.yaml")}
        server = open_web(values=web.values, users=rig.client.users)
        console = AdminConsole(client=rig.client, web_server=server, configs=list(configs.values()),
                               levels=configs["process"], own=configs["console"],
                               restart=lambda: restarts.append("restart"))
        client = TestClient(TestServer(server.server.app))
        await client.start_server()
        try:
            await scenario(ConsoleRig(rig=rig, console=console, client=client, restarts=restarts, configs=configs))
        finally:
            await client.close()
            await server.close()
            await rig.close()

    asyncio.run(main())
