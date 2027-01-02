"""CI tests of the user settings: the permitted values, the defaults and the changes."""
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from maya_creds import CredentialStore
from voice_rig import Rig, make_rig, spoken_utterance, wait_listening

from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.outputs import TEXT_MODE
from gustav_voice_code_voice_client.user_settings import SettingKind, SettingRefusedError, UserSetting

OWNER, GUEST = "user-1", "user-2"


def run(tmp_path: Path, store: CredentialStore, scenario: Callable[[Rig], Awaitable[None]],
        changes: dict[str, JsonValue] | None = None) -> None:
    async def main() -> None:
        rig = await make_rig(tmp_path=tmp_path, store=store, changes=changes)
        try:
            await scenario(rig)
        finally:
            await rig.close()

    asyncio.run(main())


def named(settings: list[UserSetting], name: str) -> UserSetting:
    return next(setting for setting in settings if setting.name == name)


def test_the_list_gives_each_setting_with_its_values_and_its_default(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        settings = await app.list_settings()
        assert [s.name for s in settings] == ["voice_pair.en", "voice_pair.pl", "start_language", "guard_phrase",
                                              "agent", "model.claude", "model.opencode"]
        assert all(s.is_default and s.value == s.default for s in settings)
        pair = named(settings, "voice_pair.pl")
        assert (pair.kind, pair.default) == (SettingKind.CHOICE, "pl-1")
        assert [v.value for v in pair.values] == ["pl-1", "pl-2", "pl-3", "pl-4"] and all(v.title for v in pair.values)
        phrase = named(settings, "guard_phrase")
        assert (phrase.kind, phrase.values, phrase.default) == (SettingKind.TEXT, (), "agent")
        assert [v.value for v in named(settings, "agent").values] == ["claude", "opencode"]
        models = await rig.client.link.models(agent="claude")
        assert [v.value for v in named(settings, "model.claude").values] == [m.id for m in models.models]

    run(tmp_path, store, scenario)


def test_a_value_that_is_not_permitted_is_refused(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        for name, value in (("voice_pair.en", "pl-1"), ("voice_pair.de", "en-1"), ("agent", "nothing"),
                            ("model.claude", "nothing"), ("start_language", "de"), ("guard_phrase", "("),
                            ("guard_phrase", "  "), ("guard_phrase", "!"), ("guard_phrase", "hey agent"),
                            ("guard_phrase", "^agent"), ("guard_phrase", "x" * 501), ("other", "x")):
            with pytest.raises(SettingRefusedError):
                await app.change_setting(name=name, value=value)
        assert all(s.is_default for s in await app.list_settings())

    run(tmp_path, store, scenario)


def test_a_setting_applies_to_each_conversation_of_the_user_and_to_no_other_user(tmp_path: Path,
                                                                                store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        discord, _ = await rig.open("discord", OWNER)
        guest, _ = await rig.open("livekit", GUEST)
        changed = await app.change_setting(name="voice_pair.en", value="en-4")
        assert (changed.value, changed.default, changed.is_default) == ("en-4", "en-1", False)
        await app.change_setting(name="start_language", value="pl")
        for conversation in (app, discord, guest):
            await conversation.feedback.say("Hello.", "en")
        assert rig.voices.pairs == ["en-4", "en-4", "en-1"]
        assert (app.language, discord.language, guest.language) == ("pl", "pl", "en")
        back = await app.change_setting(name="voice_pair.en", value=None)
        assert back.is_default and back.value == "en-1"

        await app.change_setting(name="guard_phrase", value=" computer ")
        assert named(await app.list_settings(), "guard_phrase").value == "computer"
        for conversation in (app, guest):
            conversation.set_guard(enabled=True)
            for text in ("computer, one", "Agent, two"):
                assert conversation.utterance("7", spoken_utterance(text))
                await wait_listening(conversation)
        assert [command["text"] for command in rig.broker.commands] == ["one", "two"]

    run(tmp_path, store, scenario)


def test_a_stored_guard_phrase_that_is_not_one_word_gives_the_default(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        for stored in ("^gusta(v|w)(?P<command>.*)", "hey agent"):
            await rig.client.users.set_setting(user_id=app.user_id, name="guard_phrase", value=stored)
            phrase = named(await app.list_settings(), "guard_phrase")
            assert (phrase.value, phrase.is_default) == ("agent", True)
            assert rig.client.user_settings.guard_phrase(user_id=app.user_id) == "agent"
        await rig.client.users.set_setting(user_id=app.user_id, name="guard_phrase", value="computer ")
        assert rig.client.user_settings.guard_phrase(user_id=app.user_id) == "computer"

    run(tmp_path, store, scenario)


def test_the_agent_and_the_model_apply_to_the_next_conversation_and_the_next_chat(tmp_path: Path,
                                                                                 store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        models = [m.id for m in (await rig.client.link.models(agent="opencode")).models]
        await app.change_setting(name="agent", value="opencode")
        await app.change_setting(name="model.opencode", value=models[-1])
        assert app.agent == "claude"                                      # an open conversation keeps its agent
        discord, _ = await rig.open("discord", OWNER)
        assert discord.agent == "opencode"
        chat = discord.agents.chat_id
        assert chat is not None and rig.broker.chats[chat]["model"] == models[-1]

    run(tmp_path, store, scenario)


def test_a_stored_value_that_is_not_permitted_any_more_uses_the_default(tmp_path: Path,
                                                                       store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        account = await rig.account(username=OWNER)
        for name, value in (("voice_pair.en", "removed"), ("start_language", "de"), ("agent", "removed"),
                            ("model.claude", "removed")):
            await rig.client.users.set_setting(user_id=account.user_id, name=name, value=value)
        app, _ = await rig.open("livekit", OWNER)
        assert (app.agent, app.language) == ("claude", "en")
        assert await app.typed("7", "run the tests", TEXT_MODE)
        await wait_listening(app)
        assert set(rig.voices.pairs) == {"en-1"}
        assert all(s.value == s.default and s.is_default for s in await app.list_settings())

    run(tmp_path, store, scenario)


def test_without_the_agent_broker_the_other_settings_can_change(tmp_path: Path, store: CredentialStore) -> None:
    async def scenario(rig: Rig) -> None:
        app, _ = await rig.open("livekit", OWNER)
        await rig.broker.stop()
        settings = await app.list_settings()
        assert not any(s.name.startswith("model.") for s in settings) and named(settings, "agent").values == ()
        with pytest.raises(SettingRefusedError, match="not available now"):
            await app.change_setting(name="agent", value="opencode")
        assert (await app.change_setting(name="voice_pair.pl", value="pl-2")).value == "pl-2"

    run(tmp_path, store, scenario)
