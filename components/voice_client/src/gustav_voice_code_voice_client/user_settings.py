"""The user settings: what a user can select, the permitted values, and the values that apply.

A setting without a stored value, or with a value that is not permitted any more, uses the default of the service.
"""
from __future__ import annotations

import asyncio
import enum
from collections.abc import Callable
from dataclasses import dataclass

from gustav_agent_broker_client import AgentInfo, ModelList

from gustav_voice_code_voice_client import guard
from gustav_voice_code_voice_client.agent_client import DEFAULT_MODEL, AgentClientError, AgentSettings, BrokerLink
from gustav_voice_code_voice_client.languages import LanguageSettings, VoicePair
from gustav_voice_code_voice_client.users import Users

VOICE_PAIR, MODEL = "voice_pair.", "model."      # the names of these settings end with a language or an agent
GUARD_PHRASE, AGENT, START_LANGUAGE = "guard_phrase", "agent", "start_language"
DEFAULT_GUARD_PHRASE = "agent"     # GUARD_PHRASE: the default of the user setting guard_phrase
AGENT_WAIT_S = 5.0             # the longest wait for the agents and the models of the list
TEXT_MAX = 500                 # the most characters of a setting with a free text


class SettingKind(enum.StrEnum):
    """``choice``: only the permitted values. ``text``: a free text."""
    CHOICE = "choice"
    TEXT = "text"


@dataclass(frozen=True)
class PermittedValue:
    """A permitted value, and its name for a person."""
    value: str
    title: str


@dataclass(frozen=True)
class UserSetting:
    """A user setting for a front end. ``values``: the permitted values of a choice; empty while they are not
    known, e.g. when an agent does not answer. ``is_default``: the user has no own value."""
    name: str
    title: str
    kind: SettingKind
    value: str
    default: str
    values: tuple[PermittedValue, ...]
    is_default: bool


class SettingRefusedError(Exception):
    """The setting does not exist, or the value is not permitted."""


class UserSettings:
    """The user settings of all users. ``agents()`` gives the service settings of the agents, ``default_agent()`` the
    service value that is the default agent. The default guard phrase is DEFAULT_GUARD_PHRASE."""

    def __init__(self, users: Users, languages: LanguageSettings, link: BrokerLink, *,
                 agents: Callable[[], AgentSettings], default_agent: Callable[[], str]):
        self._users = users
        self._languages = languages
        self._link = link
        self._agents = agents
        self._default_agent = default_agent

    # --- the values that apply ---------------------------------------------------------------

    def voice_pair(self, user_id: str, language: str) -> VoicePair:
        """The voice pair of the user for the sentences of a language."""
        return self._languages.voice_pairs[language].pair(
            name=self._users.setting(user_id=user_id, name=f"{VOICE_PAIR}{language}"))

    def guard_phrase(self, user_id: str) -> str:
        return self._stored_phrase(user_id=user_id) or DEFAULT_GUARD_PHRASE

    def _stored_phrase(self, user_id: str) -> str | None:
        stored = self._users.setting(user_id=user_id, name=GUARD_PHRASE)
        return stored if stored is not None and guard.is_valid(phrase=stored) else None

    def start_language(self, user_id: str) -> str:
        """The current language of a conversation before its first reply."""
        stored = self._users.setting(user_id=user_id, name=START_LANGUAGE)
        return stored if stored in self._languages.languages else self._languages.default

    def agent(self, user_id: str) -> str:
        """The agent of a new conversation. The caller checks that the Agent Broker has it."""
        return self._users.setting(user_id=user_id, name=AGENT) or self._default_agent()

    def model(self, user_id: str, agent: str, models: ModelList) -> str:
        """The model of a new chat at an agent. ``models``: the models of this agent."""
        stored = self._users.setting(user_id=user_id, name=f"{MODEL}{agent}")
        if stored is not None and stored in {model.id for model in models.models}:
            return stored
        return self._default_model(agent=agent, models=models)

    def _default_model(self, agent: str, models: ModelList) -> str:
        model = self._agents().model_of(agent=agent)
        return models.default if model == DEFAULT_MODEL else model

    # --- the list for a front end ----------------------------------------------------------------

    async def list_settings(self, user_id: str) -> list[UserSetting]:
        """Each setting of the user. Without an answer of the Agent Broker, the models are missing."""
        settings = [self._voice_pair_setting(user_id=user_id, language=language)
                    for language in self._languages.languages]
        settings.append(self._choice(
            user_id=user_id, name=START_LANGUAGE, title="Start language", default=self._languages.default,
            values=tuple(PermittedValue(value=language, title=language) for language in self._languages.languages)))
        settings.append(self._phrase_setting(user_id=user_id))
        return [*settings, *await self._agent_settings(user_id=user_id)]

    def _choice(self, user_id: str, name: str, title: str, default: str,
                values: tuple[PermittedValue, ...]) -> UserSetting:
        stored = self._users.setting(user_id=user_id, name=name)
        permitted = stored is not None and (not values or stored in {item.value for item in values})
        return UserSetting(name=name, title=title, kind=SettingKind.CHOICE, default=default, values=values,
                           value=stored if stored is not None and permitted else default, is_default=not permitted)

    def _voice_pair_setting(self, user_id: str, language: str) -> UserSetting:
        pairs = self._languages.voice_pairs[language]
        return self._choice(user_id=user_id, name=f"{VOICE_PAIR}{language}", title=f"Voices of {language} sentences",
                            default=pairs.default,
                            values=tuple(PermittedValue(value=pair.name, title=pair.title)
                                         for pair in pairs.pairs.values()))

    def _phrase_setting(self, user_id: str) -> UserSetting:
        default = DEFAULT_GUARD_PHRASE
        stored = self._stored_phrase(user_id=user_id)
        return UserSetting(name=GUARD_PHRASE, title="Guard phrase", kind=SettingKind.TEXT, value=stored or default,
                           default=default, values=(), is_default=stored is None)

    async def _agent_settings(self, user_id: str) -> list[UserSetting]:
        try:
            async with asyncio.timeout(AGENT_WAIT_S):
                agents = await self._link.agents()
        except (AgentClientError, TimeoutError):
            agents = []
        settings = [self._choice(user_id=user_id, name=AGENT, title="Agent of a new conversation",
                                 default=self._default_agent(),
                                 values=tuple(PermittedValue(value=info.name, title=info.name) for info in agents))]
        found = await asyncio.gather(*(self._model_setting(user_id=user_id, info=info) for info in agents))
        return [*settings, *found]

    async def _model_setting(self, user_id: str, info: AgentInfo) -> UserSetting:
        name, title = f"{MODEL}{info.name}", f"Model of a new chat of {info.name}"
        try:
            async with asyncio.timeout(AGENT_WAIT_S):
                models = await self._link.models(agent=info.name)
        except (AgentClientError, TimeoutError):
            return self._choice(user_id=user_id, name=name, title=title,
                                default=self._agents().model_of(agent=info.name), values=())
        return self._choice(user_id=user_id, name=name, title=title,
                            default=self._default_model(agent=info.name, models=models),
                            values=tuple(PermittedValue(value=model.id, title=model.name) for model in models.models))

    async def change(self, user_id: str, name: str, value: str | None) -> UserSetting:
        """Change a setting of the user; None: back to the default. Give the setting with its new value.
        A free text is stored without the spaces at its edges.

        Raise SettingRefusedError or DatabaseUnavailableError.
        """
        setting = next((item for item in await self.list_settings(user_id=user_id) if item.name == name), None)
        if setting is None:
            raise SettingRefusedError(f"There is no setting {name}.")
        if value is not None:
            value = value.strip() if setting.kind is SettingKind.TEXT else value
            self._check(setting=setting, value=value)
        await self._users.set_setting(user_id=user_id, name=name, value=value)
        return next((item for item in await self.list_settings(user_id=user_id) if item.name == name), setting)

    @staticmethod
    def _check(setting: UserSetting, value: str) -> None:
        if setting.kind is SettingKind.CHOICE:
            if not setting.values:
                raise SettingRefusedError("The permitted values are not available now. Try again later.")
            if value not in {item.value for item in setting.values}:
                raise SettingRefusedError(f"The value is not permitted for {setting.title}.")
            return
        if not value or len(value) > TEXT_MAX:
            raise SettingRefusedError(f"Give a text of 1 to {TEXT_MAX} characters.")
        if setting.name == GUARD_PHRASE and not guard.is_valid(phrase=value):
            raise SettingRefusedError("Give one word of letters and digits.")


__all__ = ["PermittedValue", "SettingKind", "SettingRefusedError", "UserSetting", "UserSettings"]
