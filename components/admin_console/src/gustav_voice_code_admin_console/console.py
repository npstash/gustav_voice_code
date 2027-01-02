"""The administration console: the web pages under ``/admin`` of the web server of the process.

A user logs in with the password. An administrator can use each page; each other user can use only the page with the
own user settings. Each page is complete HTML, made on the server. A change is a
form: the console does it and leads back to the page, which shows the result. Each form carries the token of the
session, and the console refuses a form of another origin. The log gets each change with the administrator, the
action and the target, and never a password or the new value.
"""
from __future__ import annotations

import asyncio
import enum
import functools
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from aiohttp import web
from gustav_agent_broker_client import AgentInfo, Deletion
from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client import logs
from gustav_voice_code_voice_client.accounts import USERNAME_HINT, Account, UsernameTakenError
from gustav_voice_code_voice_client.agent_client import AgentClientError
from gustav_voice_code_voice_client.client import VoiceClient
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.database import DatabaseUnavailableError
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.passwords import PasswordRefusedError
from gustav_voice_code_voice_client.user_settings import TEXT_MAX, SettingRefusedError, UserSetting
from gustav_voice_code_voice_client.users import (AccountChangeRefusedError, LoginBlockedError, LoginRefusedError,
                                                  LoginUnavailableError, SessionEndedError)
from gustav_voice_code_web.server import BodyRefusedError, read_body
from gustav_voice_code_web.settings import Web
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from . import settings as console_settings
from .loglines import DEFAULT_LEVEL, LINES_MAX, LogView, last_lines
from .sessions import FRONT_END, ConsoleSession, ConsoleSessions, Notice
from .values import FieldKind, ServiceSettings, agent_key_is_read_only, kind_of, shown, text_of, value_of

log = logs.get("watchdog")

FOLDER = Path(__file__).resolve().parent
ROOT = "/admin"
LOGIN, CONFIG, COMMANDS, USERS = f"{ROOT}/login", f"{ROOT}/config", f"{ROOT}/commands", f"{ROOT}/users"
SETTINGS, LOGS = f"{ROOT}/settings", f"{ROOT}/logs"
SETTINGS_TAB = ("settings", "User settings")
ADMINISTRATOR_TABS = (("config", "Service config"), ("commands", "Service commands"), ("users", "Users"), SETTINGS_TAB,
                      ("logs", "Logs"))
COOKIE = "__Host-voice_code_console"      # a browser accepts this name only with Secure, with Path=/ and with no Domain
FIELDS_MAX = 20                           # the most fields of a form
SESSION_TEXT_MAX = 200                    # the most characters of the cookie that the console looks at
STATIC_FILES = {"console.css": "text/css", "htmx.min.js": "text/javascript"}
FRONT_END_TITLES = {"livekit": "app", "discord": "Discord", FRONT_END: "console"}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",     # with no-referrer, a browser sends no origin with a form
    "Cache-Control": "no-store",
}

type Form = Mapping[str, str]
type Page = Callable[[web.Request, ConsoleSession], Awaitable[web.Response]]
type Change = Callable[[ConsoleSession, Form], Awaitable[str]]


class AgentAction(enum.StrEnum):
    """What the console can do with an agent."""
    START = "start"
    STOP = "stop"
    RESTART = "restart"


class FormError(Exception):
    """A form without a field, or with a field that is not valid."""


@dataclass(frozen=True)
class AgentValue:
    """A setting of an agent."""
    key: str
    kind: FieldKind
    text: str
    shown: str
    read_only: bool


@dataclass(frozen=True)
class AgentSection:
    """The settings of one agent. ``error``: the agent did not give them."""
    agent: str
    settings: list[AgentValue]
    error: str | None = None


@dataclass(frozen=True)
class SettingRow:
    """A user setting, with the titles of its value and of its default."""
    setting: UserSetting
    value: str
    default: str


@dataclass(frozen=True)
class UserRow:
    """An account in the list. ``connections``: its sessions, e.g. ``app: connected``."""
    account: Account
    connections: list[str]


def _field(form: Form, name: str) -> str:
    if name not in form:
        raise FormError(f"The form has no field {name}.")
    return form[name]


def _setting_row(setting: UserSetting) -> SettingRow:
    titles = {item.value: item.title for item in setting.values}
    return SettingRow(setting=setting, value=titles.get(setting.value, setting.value),
                      default=titles.get(setting.default, setting.default))


def _flag(form: Form, name: str) -> bool:
    value = _field(form=form, name=name)
    if value not in ("true", "false"):
        raise FormError(f"The field {name} must be true or false.")
    return value == "true"


async def _form(request: web.Request) -> dict[str, str]:
    """The fields of a form. Raise FormError or BodyRefusedError."""
    raw = await read_body(request)
    try:
        pairs = parse_qsl(raw.decode(), keep_blank_values=True, max_num_fields=FIELDS_MAX, encoding="utf-8",
                          errors="strict")
    except ValueError:
        raise FormError("The form is not valid.") from None
    return dict(pairs)


def _same_origin(request: web.Request) -> bool:
    """The browser sent the form from a page of this host. A request without an Origin header has no browser that
    can prove it: the token of the form decides."""
    origin = request.headers.get("Origin")
    if origin is not None and urlsplit(origin).netloc.lower() != request.host.lower():
        return False
    return request.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")


def _see_other(path: str) -> web.Response:
    return web.Response(status=303, headers={"Location": path, **SECURITY_HEADERS})


class AdminConsole:
    """The console. ``web_server``: the web server and its login path. ``configs``: the configuration of each component of
    the process; ``own``: the one of the console. ``log_file``: the log file of the
    process. ``restart()`` ends the process with the exit code that asks for a restart."""

    def __init__(self, client: VoiceClient, web_server: Web, configs: Sequence[cfg.ComponentConfig],
                 own: cfg.ComponentConfig, log_file: Path, restart: Callable[[], None]):
        self._client = client
        self._users = client.users
        self._restart = restart
        self._log_file = log_file
        self._log_reads = asyncio.Lock()            # one read of the log files at a time
        self._service = ServiceSettings(configs=configs)
        self.sessions = ConsoleSessions(
            users=client.users, logins=web_server.logins, idle_s=own.values.get_float(console_settings.IDLE_KEY) * 60,
            max_s=own.values.get_float(console_settings.SESSION_MAX_KEY) * 3600)
        self._templates = Environment(loader=FileSystemLoader(FOLDER / "templates"), autoescape=True,
                                      undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
        web_server.server.add_routes([
            web.get(ROOT, self._root), web.get(f"{ROOT}/", self._root),
            web.get(f"{ROOT}/static/{{name}}", self._static),
            web.get(LOGIN, self._login_page), web.post(LOGIN, self._login),
            web.post(f"{ROOT}/logout", self._logout),
            self._page(CONFIG, self._config_page), self._page(f"{CONFIG}/agents", self._agent_settings),
            self._change(f"{CONFIG}/set", CONFIG, self._set), self._change(f"{CONFIG}/reset", CONFIG, self._reset),
            self._change(f"{CONFIG}/agent", CONFIG, self._set_agent),
            self._page(COMMANDS, self._commands_page), self._page(f"{COMMANDS}/agents", self._agents),
            self._change(f"{COMMANDS}/agent", COMMANDS, self._control),
            web.post(f"{COMMANDS}/restart", self._restart_service),
            self._page(USERS, self._users_page), self._page(f"{USERS}/deletions", self._deletions),
            self._change(f"{USERS}/add", USERS, self._add), self._change(f"{USERS}/type", USERS, self._type),
            self._change(f"{USERS}/password", USERS, self._password),
            self._change(f"{USERS}/discord", USERS, self._discord), self._change(f"{USERS}/end", USERS, self._end),
            self._change(f"{USERS}/delete", USERS, self._delete), self._change(f"{USERS}/drop", USERS, self._drop),
            self._page(LOGS, self._logs_page),
            self._page(SETTINGS, self._settings_page, everyone=True),
            self._change(f"{SETTINGS}/set", self._settings_of, self._set_user_setting, everyone=True),
            self._change(f"{SETTINGS}/reset", self._settings_of, self._reset_user_setting, everyone=True),
            self._change(f"{SETTINGS}/password", SETTINGS, self._own_password, everyone=True),
        ])

    # --- requests ----------------------------------------------------------------------------

    def _session(self, request: web.Request) -> ConsoleSession | None:
        value = request.cookies.get(COOKIE, "")
        return self.sessions.find(session_id=value) if 0 < len(value) <= SESSION_TEXT_MAX else None

    def _render(self, template: str, status: int = 200, /, **values: object) -> web.Response:
        text = self._templates.get_template(template).render(**values)
        return web.Response(status=status, text=text, content_type="text/html", headers=SECURITY_HEADERS)

    def _shown_page(self, template: str, session: ConsoleSession, tab: str, **values: object) -> web.Response:
        page = {"tab": tab, "token": session.token, "notices": session.take_notices(), "me": self._name(session=session),
                "tabs": ADMINISTRATOR_TABS if session.administrator else (SETTINGS_TAB,)}
        return self._render(template, 200, **page, **values)

    def _to_login(self, request: web.Request) -> web.Response:
        if "HX-Request" in request.headers:            # a part of a page: the whole page must change
            return web.Response(headers={"HX-Redirect": LOGIN, **SECURITY_HEADERS})
        return _see_other(LOGIN)

    @staticmethod
    def _start_page(session: ConsoleSession) -> str:
        return CONFIG if session.administrator else SETTINGS

    def _page(self, path: str, page: Page, *, everyone: bool = False) -> web.RouteDef:
        """The route of a page or of a part of a page. It needs a session of an administrator; ``everyone``: a session
        of a user."""
        @functools.wraps(page)
        async def handle(request: web.Request) -> web.Response:
            session = self._session(request=request)
            if session is None:
                return self._to_login(request=request)
            if not everyone and not session.administrator:
                return self._error(status=403, text="This page needs an administrator.")
            return await page(request, session)
        return web.get(path, handle)

    async def _checked_form(self, request: web.Request, *,
                            everyone: bool = False) -> tuple[ConsoleSession, Form] | web.Response:
        """The session and the fields of a form; else the answer for a form that is refused. The form needs a session of
        an administrator; ``everyone``: a session of a user."""
        try:
            form = await _form(request)
        except (FormError, BodyRefusedError) as exc:
            answer = self._error(status=400, text=f"The form is refused: {exc}")
            answer.force_close()
            return answer
        session = self._session(request=request)
        if session is None:
            return self._to_login(request=request)
        if not _same_origin(request=request) or not session.is_token(form.get("token", "")):
            log.warning("Console: a form of %s without its token or from another origin is refused",
                        self._name(session=session))
            return self._error(status=403, text="The form is refused: it does not come from this console.")
        if not everyone and not session.administrator:
            log.warning("Console: a form of %s is refused: it needs an administrator", self._name(session=session))
            return self._error(status=403, text="This change needs an administrator.")
        return session, form

    def _change(self, path: str, back: str | Callable[[Form], str], change: Change, *,
                everyone: bool = False) -> web.RouteDef:
        """The route of a change. ``change`` gives the text of its result. The browser goes back to the page ``back``.
        ``everyone``: as for ``_checked_form``."""
        @functools.wraps(change)
        async def handle(request: web.Request) -> web.Response:
            checked = await self._checked_form(request=request, everyone=everyone)
            if isinstance(checked, web.Response):
                return checked
            session, form = checked
            try:
                notice = Notice(text=await change(session, form))
            except (FormError, ConfigError, AccountChangeRefusedError, PasswordRefusedError, SettingRefusedError,
                    LoginRefusedError, LoginBlockedError) as exc:
                notice = Notice(text=str(exc), error=True)
            except SessionEndedError:
                return self._to_login(request=request)
            except UsernameTakenError:
                notice = Notice(text="Another account has this username.", error=True)
            except DatabaseUnavailableError:
                notice = Notice(text="The database does not answer: nothing changed. Try again later.", error=True)
            except AgentClientError as exc:
                notice = Notice(text=f"Agent Broker: {exc}", error=True)
            session.notices.append(notice)
            return _see_other(back if isinstance(back, str) else back(form))
        return web.post(path, handle)

    def _error(self, status: int, text: str) -> web.Response:
        return self._render("message.html", status, title="Error", text=text, wait_s=None)

    def _name(self, session: ConsoleSession) -> str:
        return self._users.username(user_id=session.user.user_id)

    def _log(self, session: ConsoleSession, action: str, target: str) -> None:
        log.info("Console: %s: %s: %s", self._name(session=session), action, target)

    async def _root(self, request: web.Request) -> web.Response:
        session = self._session(request=request)
        return self._to_login(request=request) if session is None else _see_other(self._start_page(session=session))

    async def _static(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if name not in STATIC_FILES:
            raise web.HTTPNotFound(headers=SECURITY_HEADERS)
        return web.FileResponse(FOLDER / "static" / name, headers={
            **SECURITY_HEADERS, "Content-Type": f"{STATIC_FILES[name]}; charset=utf-8", "Cache-Control": "no-cache"})

    # --- login ---------------------------------------------------------------------------------

    def _login_form(self, status: int = 200, error: str | None = None) -> web.Response:
        return self._render("login.html", status, error=error)

    async def _login_page(self, request: web.Request) -> web.Response:
        session = self._session(request=request)
        return self._login_form() if session is None else _see_other(self._start_page(session=session))

    async def _login(self, request: web.Request) -> web.Response:
        if not _same_origin(request=request):
            return self._error(status=403, text="The form is refused: it does not come from this console.")
        try:
            form = await _form(request)
            username, password = _field(form=form, name="username"), _field(form=form, name="password")
        except (FormError, BodyRefusedError) as exc:
            answer = self._login_form(status=400, error=f"The form is refused: {exc}")
            answer.force_close()
            return answer
        try:
            session = await self.sessions.login(request=request, username=username, password=password)
        except LoginBlockedError as exc:
            answer = self._login_form(status=429, error=str(exc))
            answer.headers["Retry-After"] = str(exc.retry_after_s)
            return answer
        except LoginRefusedError as exc:
            return self._login_form(status=401, error=str(exc))
        except LoginUnavailableError as exc:
            return self._login_form(status=503, error=str(exc))
        earlier = self._session(request=request)
        if earlier is not None:
            self.sessions.logout(session=earlier)
        answer = _see_other(self._start_page(session=session))
        answer.set_cookie(COOKIE, session.user.id, path="/", secure=True, httponly=True, samesite="Strict")
        return answer

    async def _logout(self, request: web.Request) -> web.Response:
        checked = await self._checked_form(request=request, everyone=True)
        if isinstance(checked, web.Response):
            return checked
        self.sessions.logout(session=checked[0])
        answer = _see_other(LOGIN)
        answer.del_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="Strict")
        return answer

    # --- service config --------------------------------------------------------------------------

    async def _config_page(self, request: web.Request, session: ConsoleSession) -> web.Response:
        sections = self._service.sections()
        return self._shown_page(template="config.html", session=session, tab="config", sections=sections,
                                waiting=sum(item.waits for section in sections for item in section.settings))

    async def _set(self, session: ConsoleSession, form: Form) -> str:
        component, key = _field(form=form, name="owner"), _field(form=form, name="key")
        self._service.change(component=component, key=key, text=_field(form=form, name="value"))
        self._log(session=session, action="set", target=f"{key} of {component}")
        return self._applies(component=component, key=key)

    async def _reset(self, session: ConsoleSession, form: Form) -> str:
        component, key = _field(form=form, name="owner"), _field(form=form, name="key")
        self._service.reset(component=component, key=key)
        self._log(session=session, action="set back to the default", target=f"{key} of {component}")
        return self._applies(component=component, key=key)

    def _applies(self, component: str, key: str) -> str:
        when = "after a restart" if self._service.at_restart(component=component, key=key) else "now"
        return f"{key} of {component} is changed. The change applies {when}."

    async def _agent_settings(self, request: web.Request, session: ConsoleSession) -> web.Response:
        found: list[AgentSection] = []
        error: str | None = None
        try:
            for agent in await self._client.link.agents():
                found.append(await self._agent_section(agent=agent.name))
        except AgentClientError as exc:
            error = str(exc)
        return self._render("agent_settings.html", token=session.token, agents=found, error=error)

    async def _agent_section(self, agent: str) -> AgentSection:
        try:
            values = await self._client.link.config(agent=agent)
        except AgentClientError as exc:
            return AgentSection(agent=agent, settings=[], error=str(exc))
        return AgentSection(agent=agent, settings=[
            AgentValue(key=item.key, kind=kind_of(value=item.value), text=text_of(value=item.value),
                       shown=shown(value=item.value), read_only=agent_key_is_read_only(key=item.key))
            for item in values])

    async def _set_agent(self, session: ConsoleSession, form: Form) -> str:
        agent, key = _field(form=form, name="agent"), _field(form=form, name="key")
        values: dict[str, JsonValue] = {item.key: item.value for item in await self._client.link.config(agent=agent)}
        if key not in values:
            raise FormError("There is no such setting.")
        if agent_key_is_read_only(key=key):
            raise FormError("The console cannot change this setting.")
        result = await self._client.link.set_config(
            agent=agent, key=key, value=value_of(text=_field(form=form, name="value"), current=values[key]))
        self._log(session=session, action="set", target=f"{key} of the agent {agent}")
        return f"{key} of the agent {agent} is changed. The change applies: {result.applied}."

    # --- service commands --------------------------------------------------------------------------

    async def _commands_page(self, request: web.Request, session: ConsoleSession) -> web.Response:
        return self._shown_page(template="commands.html", session=session, tab="commands",
                                status=self._client.status_lines())

    async def _agents(self, request: web.Request, session: ConsoleSession) -> web.Response:
        found: list[AgentInfo] = []
        error: str | None = None
        try:
            found = await self._client.link.agents()
        except AgentClientError as exc:
            error = str(exc)
        return self._render("agents.html", token=session.token, agents=found, error=error,
                            actions=list(AgentAction))

    async def _control(self, session: ConsoleSession, form: Form) -> str:
        agent, wanted = _field(form=form, name="agent"), _field(form=form, name="action")
        if wanted not in list(AgentAction):
            raise FormError("There is no such action.")
        self._log(session=session, action=wanted, target=f"the agent {agent}")
        result = await self._client.link.control(agent=agent, action=wanted)
        return f"Agent {result.agent}: container {result.container_state}."

    async def _restart_service(self, request: web.Request) -> web.Response:
        checked = await self._checked_form(request=request)
        if isinstance(checked, web.Response):
            return checked
        self._log(session=checked[0], action="restart", target="the service")
        self._restart()
        return self._render("message.html", title="Restart", wait_s=30,
                            text="The service restarts. The login page opens in 30 seconds.")

    # --- users ---------------------------------------------------------------------------------------

    def _connections(self, user_id: str) -> list[str]:
        connected = {c.front_end for c in self._client.conversations() if c.user_id == user_id and c.connected}
        front_ends = sorted({session.front_end for session in self._users.sessions(user_id=user_id)})
        return [f"{FRONT_END_TITLES.get(name, name)}: {'connected' if name in connected else 'logged in'}"
                for name in front_ends]

    async def _users_page(self, request: web.Request, session: ConsoleSession) -> web.Response:
        rows = [UserRow(account=account, connections=self._connections(user_id=account.user_id))
                for account in self._users.accounts()]
        return self._shown_page(template="users.html", session=session, tab="users", rows=rows,
                                username_hint=USERNAME_HINT)

    async def _deletions(self, request: web.Request, session: ConsoleSession) -> web.Response:
        found: list[Deletion] = []
        error: str | None = None
        try:
            found = await self._client.link.deletions()
        except AgentClientError as exc:
            error = str(exc)
        return self._render("deletions.html", token=session.token, deletions=found, error=error)

    def _account(self, form: Form) -> Account:
        found = self._users.account(user_id=_field(form=form, name="user_id"))
        if found is None:
            raise FormError("There is no such user.")
        return found

    async def _add(self, session: ConsoleSession, form: Form) -> str:
        username = _field(form=form, name="username")
        await self._users.add(username=username, password=_field(form=form, name="password"),
                              administrator=_flag(form=form, name="administrator"),
                              discord=_flag(form=form, name="discord"))
        self._log(session=session, action="add", target=f"the user {username}")
        return f"The user {username} is added."

    async def _type(self, session: ConsoleSession, form: Form) -> str:
        account, administrator = self._account(form=form), _flag(form=form, name="administrator")
        await self._users.set_administrator(user_id=account.user_id, administrator=administrator)
        title = "administrator" if administrator else "user"
        self._log(session=session, action=f"set the type {title}", target=f"the user {account.username}")
        return f"{account.username} has the type {title}."

    async def _password(self, session: ConsoleSession, form: Form) -> str:
        account = self._account(form=form)
        name = self._name(session=session)
        await self._users.set_password(user_id=account.user_id, password=_field(form=form, name="password"))
        log.info("Console: %s: set the password: the user %s", name, account.username)
        return f"The password of {account.username} is set. Each session of this user ended."

    async def _discord(self, session: ConsoleSession, form: Form) -> str:
        account, discord = self._account(form=form), _flag(form=form, name="discord")
        await self._users.set_discord(user_id=account.user_id, discord=discord)
        state = "on" if discord else "off"
        self._log(session=session, action=f"Discord flag {state}", target=f"the user {account.username}")
        return f"The Discord flag of {account.username} is {state}."

    async def _end(self, session: ConsoleSession, form: Form) -> str:
        account = self._account(form=form)
        count = self._users.end_sessions(user_id=account.user_id, reason="an administrator ended it",
                                         keep=session.user)
        self._log(session=session, action="end the sessions", target=f"the user {account.username}")
        return f"{count} sessions of {account.username} ended."

    async def _delete(self, session: ConsoleSession, form: Form) -> str:
        account = self._account(form=form)
        if _field(form=form, name="confirm") != account.username:
            raise FormError(f"Nothing is deleted: type the username {account.username} to confirm.")
        await self._users.delete(user_id=account.user_id)
        self._log(session=session, action="delete", target=f"the user {account.username}")
        return f"The user {account.username} is locked. The deletion of the data started."

    async def _drop(self, session: ConsoleSession, form: Form) -> str:
        number = _field(form=form, name="deletion_id")
        if not number.isascii() or not number.isdigit():
            raise FormError("The deletion is not valid.")
        await self._client.link.drop_deletion(deletion_id=int(number))
        self._log(session=session, action="drop", target=f"the open deletion {number}")
        return f"The Agent Broker does not repeat the deletion {number} any more."

    # --- user settings -----------------------------------------------------------------------------

    def _settings_account(self, session: ConsoleSession, user_id: str) -> Account:
        """The account whose settings the session can use: each one for an administrator, else only the own one."""
        found = self._users.account(user_id=user_id)
        if found is None or found.deleting or not (session.administrator or user_id == session.user.user_id):
            raise FormError("There is no such user.")
        return found

    @staticmethod
    def _settings_of(form: Form) -> str:
        return f"{SETTINGS}?{urlencode({'user_id': form.get('user_id', '')})}"

    async def _settings_page(self, request: web.Request, session: ConsoleSession) -> web.Response:
        own = session.user.user_id
        try:
            account = self._settings_account(session=session, user_id=request.query.get("user_id", own))
        except FormError:
            account = self._settings_account(session=session, user_id=own)
        found = await self._client.user_settings.list_settings(user_id=account.user_id)
        others = [other for other in self._users.accounts() if not other.deleting] if session.administrator else []
        return self._shown_page(template="settings.html", session=session, tab="settings", account=account,
                                own=account.user_id == own, administrator=session.administrator, accounts=others,
                                rows=[_setting_row(setting=item) for item in found], text_max=TEXT_MAX)

    async def _change_user_setting(self, session: ConsoleSession, form: Form, value: str | None, action: str) -> str:
        account = self._settings_account(session=session, user_id=_field(form=form, name="user_id"))
        changed = await self._client.user_settings.change(
            user_id=account.user_id, name=_field(form=form, name="name"), value=value)
        self._log(session=session, action=action, target=f"{changed.name} of the user {account.username}")
        return f"{changed.title} of {account.username} is changed."

    async def _set_user_setting(self, session: ConsoleSession, form: Form) -> str:
        return await self._change_user_setting(session=session, form=form, value=_field(form=form, name="value"),
                                               action="set")

    async def _reset_user_setting(self, session: ConsoleSession, form: Form) -> str:
        return await self._change_user_setting(session=session, form=form, value=None, action="set back to the default")

    async def _own_password(self, session: ConsoleSession, form: Form) -> str:
        await self._users.change_password(session=session.user, current=_field(form=form, name="current"),
                                          new=_field(form=form, name="password"))
        return "The password is changed. Each other session of this user ended."

    # --- logs ------------------------------------------------------------------------------------------

    async def _logs_page(self, request: web.Request, session: ConsoleSession) -> web.Response:
        level, component = request.query.get("level", DEFAULT_LEVEL), request.query.get("component", "")
        level = level if level in logs.LEVELS else DEFAULT_LEVEL
        view, error = LogView(lines=[], components=[]), None
        try:
            async with self._log_reads:
                view = await asyncio.to_thread(last_lines, log_file=self._log_file, level=level, component=component)
        except OSError as exc:
            error = f"The log file cannot be read: {exc.strerror}."
        components = sorted({*view.components, component} - {""})
        return self._shown_page(template="logs.html", session=session, tab="logs", levels=logs.LEVELS, level=level,
                                components=components, component=component, lines=view.lines, lines_max=LINES_MAX,
                                error=error)


__all__ = ["AdminConsole", "COOKIE"]
