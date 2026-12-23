"""The messages of the login endpoint and of the room protocol. They do not depend on LiveKit.

Each message is a JSON object. A message with an unknown field is valid: the receiver ignores the field.
A message with a missing required field or a wrong type is refused with MessageError.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from gustav_agent_broker_client import Chat
from gustav_voice_code_voice_client.commands import Choice, Command, CommandOutput
from gustav_voice_code_voice_client.history import HistoryEntry
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue, clean_text
from gustav_voice_code_voice_client.timing import SpokenWord

PROTOCOL = 1
CONTENT_TOPIC = "voice_code.content"
HELLO, TYPED, RUN = "voice_code.hello", "voice_code.typed", "voice_code.run"
REPLAY = "voice_code.replay"
METHODS = (HELLO, TYPED, RUN, REPLAY)
# The participant attributes of the app.
HOLD_ATTRIBUTE = "voice_code.hold"
GUARD_ENABLED_ATTRIBUTE = "voice_code.guard_enabled"
GUARD_PHRASE_ATTRIBUTE = "voice_code.guard_phrase"
REQUEST_MAX = 64                       # the most characters of a request ID
ENTRY_ID_MAX = 2 ** 63 - 1             # the largest ID that the history store can hold
ITEM_MAX = 1024 * 1024                 # the most bytes of one text stream
ENTRY_TEXT_MAX = 256 * 1024            # ENTRY_TEXT_MAX: a longer text of an entry is cut
CUT_MARK = " (cut)"

# The codes of the RPC errors.
BAD_REQUEST, NO_HELLO, UNSUPPORTED_PROTOCOL, NOT_ALLOWED, UNKNOWN_COMMAND = 2001, 2002, 2003, 2004, 2005
UNKNOWN_ENTRY, SPEECH_OFF = 2006, 2007


class MessageError(ValueError):
    """A message does not agree with its schema."""


class RpcRefused(Exception):
    """livekit_bot refuses an RPC call. ``code`` is a code of the room protocol."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def parse(text: str) -> JsonObject:
    """The JSON object of a message."""
    try:
        data: JsonValue = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MessageError(f"the message is no JSON: {exc.msg}") from None
    if not isinstance(data, dict):
        raise MessageError("the message is no JSON object")
    return data


def _text(body: JsonObject, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise MessageError(f"the field {key} must be a text")
    return clean_text(text=value)


def _optional_text(body: JsonObject, key: str) -> str | None:
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        raise MessageError(f"the field {key} must be a text")
    return clean_text(text=value) if value is not None else None


def _flag(body: JsonObject, key: str) -> bool:
    value = body.get(key)
    if not isinstance(value, bool):
        raise MessageError(f"the field {key} must be true or false")
    return value


def _integer(body: JsonObject, key: str) -> int:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise MessageError(f"the field {key} must be an integer")
    return value


def _optional_integer(body: JsonObject, key: str) -> int | None:
    return None if body.get(key) is None else _integer(body=body, key=key)


def _request(body: JsonObject) -> str:
    request = _text(body=body, key="request")
    if not 1 <= len(request) <= REQUEST_MAX:
        raise MessageError(f"the field request must have 1 to {REQUEST_MAX} characters")
    return request


@dataclass(frozen=True)
class LoginRequest:
    user: str
    password: str

    @classmethod
    def of(cls, body: JsonObject) -> LoginRequest:
        return cls(user=_text(body=body, key="user"), password=_text(body=body, key="password"))


@dataclass(frozen=True)
class Hello:
    protocol: int
    app_version: str | None

    @classmethod
    def of(cls, body: JsonObject) -> Hello:
        return cls(protocol=_integer(body=body, key="protocol"),
                   app_version=_optional_text(body=body, key="app_version"))


@dataclass(frozen=True)
class TypedCommand:
    request: str
    text: str

    @classmethod
    def of(cls, body: JsonObject) -> TypedCommand:
        return cls(request=_request(body=body), text=_text(body=body, key="text"))


@dataclass(frozen=True)
class CommandRun:
    request: str
    command: str
    choice: int | None
    value: str | None

    @classmethod
    def of(cls, body: JsonObject) -> CommandRun:
        return cls(request=_request(body=body), command=_text(body=body, key="command"),
                   choice=_optional_integer(body=body, key="choice"), value=_optional_text(body=body, key="value"))


@dataclass(frozen=True)
class AppAttributes:
    """The participant attributes of the app. ``hold``: a hold of the speech. ``guard_enabled`` and
    ``guard_phrase``: the guard values of the connection; None: the configuration of the service.

    A missing or empty attribute has no value. A flag that is not "true" or "false" has no value.
    """
    hold: bool
    guard_enabled: bool | None
    guard_phrase: str | None

    @classmethod
    def of(cls, attributes: Mapping[str, str]) -> AppAttributes:
        phrase = attributes.get(GUARD_PHRASE_ATTRIBUTE, "")
        return cls(hold=_attribute_flag(value=attributes.get(HOLD_ATTRIBUTE, "")) is True,
                   guard_enabled=_attribute_flag(value=attributes.get(GUARD_ENABLED_ATTRIBUTE, "")),
                   guard_phrase=phrase or None)


def _attribute_flag(value: str) -> bool | None:
    return {"true": True, "false": False}.get(value)


@dataclass(frozen=True)
class Replay:
    """``entry``: the ID of a history entry. ``active``: True speaks it again, False stops that."""
    entry: int
    active: bool

    @classmethod
    def of(cls, body: JsonObject) -> Replay:
        entry = _integer(body=body, key="entry")
        if not 1 <= entry <= ENTRY_ID_MAX:
            raise MessageError(f"the field entry must be from 1 to {ENTRY_ID_MAX}")
        return cls(entry=entry, active=_flag(body=body, key="active"))


# --- answers and items: JSON objects for the app ----------------------------------------------------

def login_result(url: str, room: str, identity: str, token: str, expires_in_s: int) -> JsonObject:
    return {"url": url, "room": room, "identity": identity, "token": token, "expires_in_s": expires_in_s}


def login_error(error: str, message: str, retry_after_s: int | None = None) -> JsonObject:
    body: JsonObject = {"error": error, "message": message}
    if retry_after_s is not None:
        body["retry_after_s"] = retry_after_s
    return body


def welcome(conversation: str, user: str, administrator: bool, load: int) -> JsonObject:
    """``load``: the number of this Hello. Each item of the connection that it starts carries it."""
    return {"protocol": PROTOCOL, "conversation": conversation, "user": user, "administrator": administrator,
            "load": load}


def accepted(request: str | None) -> JsonObject:
    return {"request": request}


def chat_item(chat: Chat | None) -> JsonValue:
    if chat is None:
        return None
    return {"id": chat.id, "title": chat.title, "workspace": chat.workspace}


def state_item(state: str, muted: bool, hold: bool, replay: int | None, agent: str, agent_state: str | None,
               chat: Chat | None, status: tuple[str, str | None] | None) -> JsonObject:
    return {"type": "state", "state": state, "muted": muted, "hold": hold, "replay": replay, "agent": agent,
            "agent_state": agent_state, "chat": chat_item(chat=chat), "status": status[0] if status else None,
            "status_language": status[1] if status else None}


def cut(text: str) -> str:
    """A text of at most ENTRY_TEXT_MAX bytes: a longer text is cut and gets a mark."""
    data = text.encode()
    if len(data) <= ENTRY_TEXT_MAX:
        return text
    return data[:ENTRY_TEXT_MAX].decode(errors="ignore") + CUT_MARK


def words_item(words: Sequence[SpokenWord]) -> list[JsonValue]:
    return [word.to_json() for word in words]


def entry_item(entry: HistoryEntry, entry_id: int | None, history: bool) -> JsonObject:
    """``spoken_text``: the text that the speech filters made for the speech; ``spoken_words``: the words that were
    spoken with their times, known only for an entry of the history whose speech ended."""
    return {"type": "entry", "id": entry_id, "kind": entry.kind, "text": cut(text=entry.text),
            "original": entry.original, "language": entry.language, "notice_kind": entry.notice_kind,
            "agent": entry.agent, "history": history,
            "spoken_text": cut(text=entry.spoken_text) if entry.spoken_text is not None else None,
            "spoken_words": words_item(words=entry.spoken_words) if entry.spoken_words is not None else None}


def speech_timing_item(entry: int, words: Sequence[SpokenWord]) -> JsonObject:
    """The times of the words of one sentence of the speech of an entry, before the sentence plays."""
    return {"type": "speech_timing", "entry": entry, "words": words_item(words=words)}


def history_end_item(count: int) -> JsonObject:
    return {"type": "history_end", "count": count}


def delivery_item(request: str, result: str, reason: str | None = None) -> JsonObject:
    return {"type": "delivery", "request": request, "result": result, "reason": reason}


def catalog_item(commands: Sequence[Command]) -> JsonObject:
    return {"type": "catalog", "commands": [
        {"id": c.id, "number": c.number, "title": c.title, "global": c.is_global} for c in commands]}


def choice_item(choice: Choice) -> JsonObject:
    return {"number": choice.number, "label": choice.label, "current": choice.current, "note": choice.note,
            "input": choice.input}


def command_output_item(request: str, output: CommandOutput) -> JsonObject:
    return {"type": "command_output", "request": request, "command": output.command, "lines": list(output.lines),
            "choices": [choice_item(choice=choice) for choice in output.choices]}


def encode(item: JsonObject) -> str:
    """The text of a message. Each text in it is one that UTF-8 can hold."""
    return clean_text(text=json.dumps(item, ensure_ascii=False, separators=(",", ":")))
