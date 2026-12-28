"""Unit tests of the values of the forms."""
import pytest

from gustav_voice_code_admin_console.values import FieldKind, kind_of, shown, text_of, value_of
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.jsontypes import JsonValue


@pytest.mark.parametrize(("value", "kind"), [
    (True, FieldKind.FLAG), (5, FieldKind.LINE), (0.5, FieldKind.LINE), ("a text", FieldKind.LINE), ("", FieldKind.LINE),
    ("two\nlines\n", FieldKind.TEXT), (["a, b", "c"], FieldKind.LIST), ([1, 2], FieldKind.LIST), ([], FieldKind.LIST),
    ({"opencode": "provider/model", "x": "1"}, FieldKind.MAPPING), ({}, FieldKind.MAPPING)])
def test_the_text_of_a_value_gives_the_same_value(value: JsonValue, kind: FieldKind) -> None:
    text = text_of(value=value)
    assert kind_of(value=value) is kind
    assert value_of(text=text, current=value) == value
    assert value_of(text=text.replace("\n", "\r\n"), current=value) == value      # as a browser sends a text


def test_an_empty_list_takes_the_type_of_its_default_items() -> None:
    assert value_of(text="7\n\n 8 ", current=[], default=[1]) == [7, 8]
    assert value_of(text="7", current=[], default=[]) == ["7"]


@pytest.mark.parametrize(("text", "current"), [
    ("x", 5), ("maybe", True), ("1,5", 0.5), ("- a", {}), ("a: [", {}), ("text", {"a": "b"}), ("a: 2026-01-01", {}),
    ("[" * 5000, {}), ("a: !!python/object:os.system {}", {})])
def test_a_text_that_is_no_value_of_the_type_is_refused(text: str, current: JsonValue) -> None:
    with pytest.raises(ConfigError):
        value_of(text=text, current=current)


def test_a_long_value_is_cut_in_the_list() -> None:
    assert shown(value="x" * 500) == "x" * 120 + "…"
    assert shown(value=["a", "b"]) == "a, b" and shown(value="") == shown(value=[]) == shown(value={}) == "(empty)"
