"""Functional tests of the console over HTTP, with the accounts of a database and the fake Agent Broker."""
import asyncio
import logging
import re
from pathlib import Path

import pytest
from console_rig import GUEST, OWNER, ConsoleRig, run
from maya_creds import CredentialStore
from postgres_server import PostgresServer
from voice_rig import USER_PASSWORD, until

from gustav_voice_code_admin_console.console import COOKIE
from gustav_voice_code_voice_client import logs

PAGES = ("/admin/config", "/admin/config/agents", "/admin/commands", "/admin/commands/agents", "/admin/users",
         "/admin/users/deletions")
CHANGES = ("/admin/config/set", "/admin/config/reset", "/admin/config/agent", "/admin/commands/agent",
           "/admin/commands/level", "/admin/commands/restart", "/admin/users/add", "/admin/users/type",
           "/admin/users/password", "/admin/users/discord", "/admin/users/end", "/admin/users/delete",
           "/admin/users/drop", "/admin/logout")


class Collector(logging.Handler):
    """The log lines of the voice client."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(f"{record.levelname} {record.getMessage()}")


# --- login and sessions -----------------------------------------------------------------------------

def test_only_an_administrator_with_the_password_logs_in(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = rig.browser()
        for path in ("/admin", "/admin/", *PAGES):
            answer = await browser.get(path)
            assert answer.status == 200 and "Password" in answer.shown and "Log out" not in answer.shown, path
        wrong = await browser.login(password="wrong")
        unknown = await browser.login(username="nobody")
        assert (wrong.status, unknown.status) == (401, 401) and wrong.shown == unknown.shown
        guest = await browser.login(username=GUEST)
        assert guest.status == 401 and "needs an administrator" in guest.shown and browser.cookie is None
        answer = await browser.request("POST", "/admin/login", form={"username": OWNER, "password": USER_PASSWORD},
                                       follow=False)
        assert (answer.status, answer.headers["Location"]) == (303, "/admin/config")
        cookie = answer.headers["Set-Cookie"]
        assert cookie.startswith(f"{COOKIE}=")
        assert {"HttpOnly", "Secure", "SameSite=Strict", "Path=/"} <= {part.strip() for part in cookie.split(";")}
        assert "Max-Age" not in cookie and "expires" not in cookie.lower()
        assert (await browser.get("/admin/login")).shown.startswith("Service config")
        page = await browser.get("/admin/users")
        assert "Log out" in page.shown
        assert "default-src 'none'" in page.headers["Content-Security-Policy"]
        assert page.headers["Cache-Control"] == "no-store" and page.headers["X-Frame-Options"] == "DENY"
        # Log out: the session is gone, not only the cookie.
        old = browser.cookie
        assert "Password" in (await browser.send("/admin/logout")).shown and browser.cookie is None
        browser.cookie = old
        assert "Log out" not in (await browser.get("/admin/users")).shown

    run(tmp_path, store, scenario)


def test_the_failed_logins_of_the_console_and_of_the_app_have_one_limit(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = rig.browser()
        assert [(await browser.login(password="wrong")).status for _ in range(2)] == [401, 401]
        blocked = await browser.login()
        assert blocked.status == 429 and 0 < int(blocked.headers["Retry-After"]) <= 1800

    run(tmp_path, store, scenario, changes={"login.attempts_max": 2})


def test_a_session_ends_after_its_idle_time_and_after_its_longest_time(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        sessions = rig.console.sessions
        sessions._idle_s, sessions._max_s = 0.4, 1.0
        browser = await rig.logged_in()
        for _ in range(3):                                      # each request starts the idle time again
            await asyncio.sleep(0.2)
            assert "Log out" in (await browser.get("/admin/users")).shown
        await asyncio.sleep(0.6)
        assert "Log out" not in (await browser.get("/admin/users")).shown
        other = await rig.logged_in()
        async with asyncio.timeout(5):
            requests = 0
            while "Log out" in (await other.get("/admin/users")).shown:       # it ends also with requests
                requests += 1
                await asyncio.sleep(0.1)
        assert requests >= 4 and sessions._sessions == {}

    run(tmp_path, store, scenario)


def test_a_user_that_is_no_administrator_any_more_loses_the_session(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        await rig.rig.client.users.set_administrator(user_id=rig.rig.user_id(OWNER), administrator=False)
        token = browser.token
        assert "Password" in (await browser.get("/admin/users")).shown
        browser.token = token
        await browser.send("/admin/commands/restart")
        assert rig.restarts == []

    run(tmp_path, store, scenario)


@pytest.mark.parametrize("path", CHANGES)
def test_a_change_needs_a_session_and_the_token_and_the_origin_of_the_console(tmp_path: Path, store: CredentialStore,
                                                                              path: str) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        guest = rig.rig.user_id(GUEST)
        fields = {"owner": "voice_client", "key": "accounts.password_refuse_username", "value": "false", "component": "", "level": "ERROR", "agent": "claude",
                  "action": "stop", "username": "new", "password": USER_PASSWORD, "administrator": "true",
                  "discord": "true", "user_id": guest, "confirm": GUEST, "deletion_id": "1"}
        stranger, browser = rig.browser(), await rig.logged_in()
        answer = await stranger.request("POST", path, form={**fields, "token": browser.token})
        assert "Password" in answer.shown and "Log out" not in answer.shown
        for sent, headers in (({}, {}), ({"token": "x"}, {}), ({"token": "ż"}, {}),
                              ({"token": browser.token}, {"Origin": "https://example.org"}),
                              ({"token": browser.token}, {"Origin": "null"}),
                              ({"token": browser.token}, {"Sec-Fetch-Site": "cross-site"})):
            answer = await browser.request("POST", path, form={**fields, **sent}, headers=headers)
            assert answer.status == 403, (sent, headers)
        client = rig.rig.client
        assert client.conf.get("accounts.password_refuse_username") is True and rig.restarts == []
        assert [a.username for a in client.users.accounts()] == ["admin", GUEST, OWNER]
        assert not client.users.is_administrator(user_id=guest) and "Log out" in (await browser.get("/admin/users")).shown

    run(tmp_path, store, scenario)


def test_a_form_that_is_not_valid_is_refused(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        too_many = {f"field{number}": "x" for number in range(30)}
        for form in (too_many, {"value": "x" * 300_000}):
            assert (await browser.request("POST", "/admin/config/set", form=form)).status == 400
            assert (await browser.request("POST", "/admin/login", form=form)).status == 400
        assert (await browser.request("POST", "/admin/login", form={"username": OWNER})).status == 400
        assert "The form has no field value." in (await browser.send("/admin/config/set", owner="voice_client", key="accounts.password_refuse_username")).shown
        # A part of a page without a session: the whole page goes to the login.
        part = await rig.browser().request("GET", "/admin/commands/agents", headers={"HX-Request": "true"})
        assert (part.status, part.text, part.headers["HX-Redirect"]) == (200, "", "/admin/login")

    run(tmp_path, store, scenario)


def test_the_static_files_need_no_session(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = rig.browser()
        for name, kind in (("console.css", "text/css"), ("htmx.min.js", "text/javascript")):
            answer = await browser.get(f"/admin/static/{name}")
            assert answer.status == 200 and answer.headers["Content-Type"].startswith(kind) and answer.text
        for name in ("htmx.LICENSE", "..%2Fconsole.py", "other"):
            assert (await browser.get(f"/admin/static/{name}")).status == 404

    run(tmp_path, store, scenario)


# --- service config -------------------------------------------------------------------------------

def test_the_settings_show_their_values_and_take_a_change_and_the_default(tmp_path: Path,
                                                                          store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        conf, browser = rig.rig.client.conf, await rig.logged_in()
        page = await browser.get("/admin/config")
        for config in rig.configs.values():
            for key, _ in config.conf.default_items():
                assert f"<code>{key}</code>" in page.text
        assert "voice_client: segmenter" in page.shown and "process: logging" in page.shown
        assert "web: login web.yaml" in page.shown and "console: console console.yaml" in page.shown
        answer = await browser.send("/admin/config/set", owner="voice_client", key="accounts.password_refuse_username", value="false")
        assert "accounts.password_refuse_username of voice_client is changed. The change applies now." in answer.shown
        assert "accounts.password_refuse_username of voice_client is changed" not in (await browser.get("/admin/config")).shown  # one time
        answer = await browser.send("/admin/config/set", owner="voice_client", key="segmenter.silence_timeout_ms", value="2000")
        assert "The change applies after a restart." in answer.shown and "waits for a restart" in answer.shown
        await browser.send("/admin/config/set", owner="voice_client", key="debug.recording.users", value="owner\r\n guest \r\n\r\n")
        await browser.send("/admin/config/set", owner="voice_client", key="agents.models", value="opencode: provider/model")
        await browser.send("/admin/config/set", owner="process", key="logging.levels.segmenter", value="DEBUG")
        assert conf.get("accounts.password_refuse_username") is False and conf.get("segmenter.silence_timeout_ms") == 2000
        assert conf.get("debug.recording.users") == ["owner", "guest"]
        assert conf.get("agents.models") == {"opencode": "provider/model"}
        assert logs.levels_now(["segmenter"]) == {"segmenter": "DEBUG"}
        answer = await browser.send("/admin/config/reset", owner="voice_client", key="segmenter.silence_timeout_ms")
        assert "Changed settings that wait for a restart: 1." in answer.shown          # agents.models
        assert conf.get("segmenter.silence_timeout_ms") == 1500
        await browser.send("/admin/config/reset", owner="process", key="logging.levels.segmenter")
        assert logs.levels_now(["segmenter"]) == {"segmenter": "INFO"}
        saved = conf.path.read_text(encoding="utf-8")
        assert "provider/model" in saved and "silence_timeout_ms: 1500" in saved
        # Each change goes only into the file of its component.
        assert "segmenter: DEBUG" not in saved and "segmenter" not in (tmp_path / "process.yaml").read_text(
            encoding="utf-8")
        answer = await browser.send("/admin/config/set", owner="web", key="login.attempts_max", value="9")
        assert "login.attempts_max of web is changed. The change applies after a restart." in answer.shown
        assert "attempts_max: 9" in (tmp_path / "web.yaml").read_text(encoding="utf-8")
        assert "attempts_max" not in conf.path.read_text(encoding="utf-8")
        assert "there is no such component" in (await browser.send(
            "/admin/config/set", owner="other", key="login.attempts_max", value="9")).shown
        assert "there is no such setting" in (await browser.send(
            "/admin/config/set", owner="voice_client", key="login.attempts_max", value="9")).shown

    run(tmp_path, store, scenario)


def test_a_wrong_value_and_a_read_only_setting_change_nothing(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        conf, browser = rig.rig.client.conf, await rig.logged_in()
        before, saved = conf.items(), conf.path.read_text(encoding="utf-8")
        for key, value, reason in (
                ("accounts.password_refuse_username", "maybe", "not true or false"),
                ("vad.model", "nothing", "not in the section models"), ("segmenter.vad_threshold", "5", ""),
                ("agents.models", "- a", "give a mapping"), ("no.such.key", "x", "there is no such setting"),
                ("agents", "x", "there is no such setting"),
                *((key, "x", "cannot change this setting") for key in (
                    "database.host", "web.port", "web.trusted_proxies",
                    "credentials.secrets.broker_password.system", "host_models"))):
            owner = "web" if key.startswith("web.") else "voice_client"
            answer = await browser.send("/admin/config/set", owner=owner, key=key, value=value)
            assert 'role="alert"' in answer.text and reason in answer.shown, key
        assert "cannot change" in (await browser.send("/admin/config/reset", owner="voice_client", key="database.host")).shown
        assert conf.items() == before and conf.path.read_text(encoding="utf-8") == saved
        page = await browser.get("/admin/config")
        for key in ("database.host", "web.port", "credentials.secrets.hf_token"):
            assert f'name="key" value="{key}"' not in page.text

    run(tmp_path, store, scenario)


def test_a_value_is_text_in_the_page_and_not_html(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        text = "</textarea><script>alert(1)</script>"
        page = await browser.send("/admin/config/set", owner="voice_client", key="agents.system_prompt", value=f"{text}\nline 2")
        assert rig.rig.client.conf.get("agents.system_prompt") == f"{text}\nline 2"
        assert "<script>alert" not in page.text and "&lt;script&gt;alert(1)" in page.text

    run(tmp_path, store, scenario)


def test_the_settings_of_each_agent(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        broker, browser = rig.rig.broker, await rig.logged_in()
        broker.config["claude"] = {"listen.port": 38443, "logging.levels.api": "INFO", "tools": ["a", "b"]}
        part = await browser.get("/admin/config/agents")
        assert "Agent claude" in part.shown and "Agent opencode" in part.shown and "listen.port 38443" in part.shown
        answer = await browser.send("/admin/config/agent", agent="claude", key="listen.port", value="9000")
        assert "listen.port of the agent claude is changed. The change applies: " in answer.shown
        await browser.send("/admin/config/agent", agent="claude", key="tools", value="c")
        assert broker.config["claude"]["listen.port"] == 9000 and broker.config["claude"]["tools"] == ["c"]
        assert "is not an integer" in (await browser.send(
            "/admin/config/agent", agent="claude", key="listen.port", value="x")).shown
        assert "There is no such setting." in (await browser.send(
            "/admin/config/agent", agent="claude", key="other", value="x")).shown

    run(tmp_path, store, scenario)


# --- service commands -------------------------------------------------------------------------------

def test_the_commands_control_the_agents_the_log_levels_and_the_restart(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        page = await browser.get("/admin/commands")
        assert "uptime: " in page.shown and "git commit: " in page.shown
        assert "claude running" in (await browser.get("/admin/commands/agents")).shown
        assert "Agent claude: container exited." in (await browser.send(
            "/admin/commands/agent", agent="claude", action="stop")).shown
        assert "claude exited" in (await browser.get("/admin/commands/agents")).shown
        assert "Agent claude: container running." in (await browser.send(
            "/admin/commands/agent", agent="claude", action="restart")).shown
        assert "There is no such action." in (await browser.send(
            "/admin/commands/agent", agent="claude", action="delete")).shown
        await browser.send("/admin/commands/level", component="segmenter", level="DEBUG")
        assert logs.levels_now(["segmenter", "feedback"]) == {"segmenter": "DEBUG", "feedback": "INFO"}
        await browser.send("/admin/commands/level", component="", level="WARNING")
        assert set(logs.levels_now(["segmenter", "feedback", "watchdog"]).values()) == {"WARNING"}
        assert rig.configs["process"].conf.get("logging.levels.feedback") == "WARNING"
        assert "feedback: WARNING" in (tmp_path / "process.yaml").read_text(encoding="utf-8")
        for component, level in (("segmenter", "LOUD"), ("other", "INFO")):
            assert 'role="alert"' in (await browser.send("/admin/commands/level", component=component, level=level)).text
        assert rig.restarts == []
        answer = await browser.send("/admin/commands/restart")
        assert "The service restarts." in answer.shown and rig.restarts == ["restart"]

    run(tmp_path, store, scenario)


def test_without_the_agent_broker_each_page_shows_the_reason(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        await rig.rig.broker.stop()
        for path in ("/admin/config/agents", "/admin/commands/agents", "/admin/users/deletions"):
            answer = await browser.get(path)
            assert answer.status == 200 and 'role="alert"' in answer.text, path
        for path in ("/admin/config", "/admin/commands", "/admin/users"):
            assert (await browser.get(path)).status == 200
        answer = await browser.send("/admin/commands/agent", agent="claude", action="stop")
        assert "Agent Broker: " in answer.shown

    run(tmp_path, store, scenario)


# --- users --------------------------------------------------------------------------------------------

def test_the_users_are_added_changed_and_shown_with_their_connections(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        users, browser = rig.rig.client.users, await rig.logged_in()
        answer = await browser.send("/admin/users/add", username="new-one", password=USER_PASSWORD,
                                    administrator="false", discord="false")
        assert "The user new-one is added." in answer.shown and "new-one user off none never" in answer.shown
        for username, password, reason in (("new-one", USER_PASSWORD, "Another account has this username."),
                                           ("Not Valid", USER_PASSWORD, "The username is not valid"),
                                           ("other", "short", "at least 12 characters")):
            assert reason in (await browser.send("/admin/users/add", username=username, password=password,
                                                 administrator="false", discord="false")).shown
        user_id = rig.rig.user_id("new-one")
        assert "new-one administrator" in (await browser.send(
            "/admin/users/type", user_id=user_id, administrator="true")).shown
        assert "new-one user" in (await browser.send("/admin/users/type", user_id=user_id, administrator="false")).shown
        assert "new-one user on" in (await browser.send("/admin/users/discord", user_id=user_id, discord="true")).shown

        app = await users.login(front_end="livekit", username="new-one", password=USER_PASSWORD)
        conversation, _ = await rig.rig.open("discord", "new-one")
        page = await browser.get("/admin/users")
        assert "Discord: connected, app: logged in" in page.shown and "console: logged in" in page.shown
        assert "2 sessions of new-one ended." in (await browser.send("/admin/users/end", user_id=user_id)).shown
        assert app.ended and not conversation.connected

        app = await users.login(front_end="livekit", username="new-one", password=USER_PASSWORD)
        new = "another-long-password"
        assert "The password of new-one is set." in (await browser.send(
            "/admin/users/password", user_id=user_id, password=new)).shown
        assert app.ended and not (await users.login(front_end="livekit", username="new-one", password=new)).ended

    run(tmp_path, store, scenario)


def test_the_fixed_account_and_the_own_session(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        admin, own = rig.rig.user_id("admin"), rig.rig.user_id(OWNER)
        assert "stays an administrator" in (await browser.send(
            "/admin/users/type", user_id=admin, administrator="false")).shown
        assert "cannot be deleted" in (await browser.send("/admin/users/delete", user_id=admin, confirm="admin")).shown
        assert "There is no such user." in (await browser.send("/admin/users/end", user_id="0" * 32)).shown
        other = await rig.logged_in()
        await browser.send("/admin/users/end", user_id=own)              # the session of the request stays
        assert "Log out" in (await browser.get("/admin/users")).shown
        assert "Log out" not in (await other.get("/admin/users")).shown
        answer = await browser.send("/admin/users/password", user_id=own, password="another-long-password")
        assert "Log out" not in answer.shown                             # a new password ends each session

    run(tmp_path, store, scenario)


def test_the_deletion_of_a_user_needs_the_username_and_the_open_deletions_can_be_dropped(
        tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        users, broker, browser = rig.rig.client.users, rig.rig.broker, await rig.logged_in()
        guest = rig.rig.user_id(GUEST)
        assert "None." in (await browser.get("/admin/users/deletions")).shown
        assert "Nothing is deleted" in (await browser.send("/admin/users/delete", user_id=guest, confirm="gues")).shown
        assert users.account(user_id=guest) is not None
        broker.hold_deletions = True
        await browser.send("/admin/users/delete", user_id=guest, confirm=GUEST)
        await until(lambda: users.account(user_id=guest) is None)        # the broker accepted
        part = await browser.get("/admin/users/deletions")
        assert guest in part.shown
        for number in sorted(set(re.findall(r'name="deletion_id" value="(\d+)"', part.text))):
            assert "does not repeat" in (await browser.send("/admin/users/drop", deletion_id=number)).shown
        assert "None." in (await browser.get("/admin/users/deletions")).shown
        assert "not valid" in (await browser.send("/admin/users/drop", deletion_id="-1")).shown

    run(tmp_path, store, scenario)


def test_without_the_database_a_change_of_a_user_is_refused(tmp_path: Path, store: CredentialStore,
                                                            database: PostgresServer) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        browser = await rig.logged_in()
        await asyncio.to_thread(database.stop)
        try:
            answer = await browser.send("/admin/users/discord", user_id=rig.rig.user_id(GUEST), discord="true")
            assert "The database does not answer: nothing changed." in answer.shown and "guest user off" in answer.shown
            assert (await rig.browser().login()).status == 503
        finally:
            await asyncio.to_thread(database.start)

    run(tmp_path, store, scenario)


def test_the_log_has_each_login_and_change_and_no_password(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: ConsoleRig) -> None:
        collector = Collector()
        logging.getLogger(logs.ROOT).addHandler(collector)
        try:
            browser = await rig.logged_in()
            guest = rig.rig.user_id(GUEST)
            await browser.send("/admin/config/set", owner="voice_client", key="agents.system_prompt", value="hunter2")
            await browser.send("/admin/config/reset", owner="voice_client", key="agents.system_prompt")
            await browser.send("/admin/commands/agent", agent="claude", action="restart")
            await browser.send("/admin/commands/level", component="", level="INFO")
            await browser.send("/admin/users/add", username="new", password="hunter2-hunter2", administrator="true",
                               discord="false")
            await browser.send("/admin/users/type", user_id=guest, administrator="true")
            await browser.send("/admin/users/discord", user_id=guest, discord="true")
            await browser.send("/admin/users/password", user_id=guest, password="hunter2-hunter2")
            await browser.send("/admin/users/end", user_id=guest)
            await browser.send("/admin/users/delete", user_id=guest, confirm=GUEST)
            token, cookie = browser.token, browser.cookie
            assert cookie is not None
            await browser.send("/admin/commands/restart")
        finally:
            logging.getLogger(logs.ROOT).removeHandler(collector)
        assert f"INFO Login of {OWNER} at console" in collector.lines
        assert [line.removeprefix(f"INFO Console: {OWNER}: ") for line in collector.lines if "Console: " in line] == [
            "set: agents.system_prompt of voice_client", "set back to the default: agents.system_prompt of voice_client",
            "restart: the agent claude",
            "log level INFO: all components", "add: the user new", "set the type administrator: the user guest",
            "Discord flag on: the user guest", "set the password: the user guest", "end the sessions: the user guest",
            "delete: the user guest", "restart: the service"]
        text = "\n".join(collector.lines)
        assert "hunter2" not in text and USER_PASSWORD not in text and token not in text and cookie not in text

    run(tmp_path, store, scenario)
