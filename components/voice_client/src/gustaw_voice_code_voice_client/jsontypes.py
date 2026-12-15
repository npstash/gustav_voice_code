"""The type of a JSON or YAML value. Code that has no more exact type uses these."""
from __future__ import annotations

type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]


def text_of(body: JsonObject, key: str, default: str = "") -> str:
    """The text in ``body[key]``. ``default`` if the key is missing or the value is no text."""
    value = body.get(key, default)
    return value if isinstance(value, str) else default


def clean_text(text: str) -> str:
    """A text that UTF-8 can hold. JSON can give a half of a surrogate pair, e.g. of an emoji that was cut:
    it becomes the replacement character. The two halves of a pair become their character."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
