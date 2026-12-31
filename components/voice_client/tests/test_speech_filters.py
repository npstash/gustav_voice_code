"""CI tests of the speech filters: the spoken text of a reply, and its map to the text of the entry."""
import re
from pathlib import Path

import pytest

from gustav_voice_code_voice_client import settings
from gustav_voice_code_voice_client.config import ConfigError
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.speech_filters import (DEFAULT_NAMES, FILTERS, FilterContext, SpeechFilter,
                                                           SpeechFilters, SpokenText, check_names, hashes, markdown,
                                                           parentheses, paths, symbols, urls)

EN = FilterContext(language="en", code_omitted="code omitted")
PL = FilterContext(language="pl", code_omitted="kod pominięty")


def spoken(text: str, context: FilterContext = EN) -> str:
    return SpeechFilters.of(DEFAULT_NAMES).apply(text=text, context=context).text


def one(item: SpeechFilter, text: str, context: FilterContext = EN) -> str:
    """The text after one filter."""
    return item.apply(text=SpokenText.of(text=text), context=context).text


def word_sources(item: SpeechFilter | SpeechFilters, text: str) -> list[tuple[str, str]]:
    """Each word of the result of a filter or of the pipeline, and the original text that it comes from."""
    result = (item.apply(text=text, context=EN) if isinstance(item, SpeechFilters)
              else item.apply(text=SpokenText.of(text=text), context=EN))
    assert len(result.sources) == len(result.text)
    found: list[tuple[str, str]] = []
    for match in re.finditer(r"\w+", result.text):
        start, end = result.source(start=match.start(), end=match.end())
        found.append((match.group(), text[start:end]))
    return found


# --- markdown ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("## Summary\n\nDone.", "Summary\n\nDone."),
    ("# Title #\nText", "Title\nText"),
    ("Title\n=====\nText\n-----\nMore", "Title\n\nText\n\nMore"),
    ("This is **bold**, *italic*, ***both*** and __strong__ with _soft_ words.",
     "This is bold, italic, both and strong with soft words."),
    ("The name snake_case_name and my_var stay.", "The name snake_case_name and my_var stay."),
    ("- first\n- second\n* third\n+ fourth\n  - nested", "first\nsecond\nthird\nfourth\n  nested"),
    ("1. First step\n2. Second step", "1. First step\n2. Second step"),
    ("- [ ] open\n- [x] done", "open\ndone"),
    ("> a quote\n>> nested", "a quote\nnested"),
    ("See [the docs](https://example.com/docs) and ![a picture](img.png) and [ref][1].\n\n[1]: https://x.y",
     "See the docs and a picture and ref."),
    ("Run `pytest tests/` and ``git status`` now.", "Run pytest tests/ and git status now."),
    ("Before\n\n---\n\nAfter\n***\n* * *\nEnd", "Before\n\n\n\nAfter\n\n\nEnd"),
    ("| Name | Value |\n| --- | ---: |\n| speed | 3 ms |\n| size | big |", "Name, Value\n\nspeed, 3 ms\nsize, big"),
    ("Keep <b>this</b> and a <br> break and x < y > z.", "Keep this and a  break and x < y > z."),
    ("A \\*literal\\* star and 2 \\> 1.", "A *literal* star and 2 > 1."),
    ("~~gone~~ stays", "gone stays"),
])
def test_markdown_removes_the_markup_and_keeps_the_text(text: str, expected: str) -> None:
    assert one(markdown.FILTER, text, EN).strip() == expected


def test_a_code_block_becomes_the_phrase_of_the_language() -> None:
    text = "Here is the code:\n\n```python\ndef f():\n    return 1\n```\n\nAnd a tilde block:\n~~~\nraw\n~~~\nDone."
    assert one(markdown.FILTER, text, EN) == (
        "Here is the code:\n\n\ncode omitted\n\n\nAnd a tilde block:\n\ncode omitted\n\nDone.")
    assert one(markdown.FILTER, text, PL).count("kod pominięty") == 2
    assert one(markdown.FILTER, "Start:\n```\nnever closed\nmore", EN) == "Start:\n\ncode omitted\n"
    assert spoken(text) == "Here is the code:\n\ncode omitted\n\nAnd a tilde block:\n\ncode omitted\n\nDone."


def test_a_claude_reply_with_markdown_is_spoken_as_plain_text() -> None:
    reply = ("## What I did\n\n"
             "1. Fixed the **parser** in `src/app/parser.py` (the `parse()` function).\n"
             "2. Added a test: `tests/test_parser.py`.\n\n"
             "```python\n"
             "assert parse('a') == ['a']\n"
             "```\n\n"
             "> Note: run the tests again.\n\n"
             "| Test | Result |\n|---|---|\n| parser | pass |\n\n"
             "See [the pull request](https://github.com/npstash/x/pull/7).\n\n---\n*Done.*")
    assert spoken(reply) == ("What I did\n\n"
                             "1. Fixed the parser in parser.\n"
                             "2. Added a test: test parser.\n\n"
                             "code omitted\n\n"
                             "Note: run the tests again.\n\n"
                             "Test, Result\n\nparser, pass\n\n"
                             "See the pull request.\n\n"
                             "Done.")


# --- urls ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Pushed to https://github.com/npstash/x.", "Pushed to github.com."),
    ("See http://www.example.com/a/b?c=1#d, then https://docs.python.org.", "See example.com, then docs.python.org."),
    ("The server is at https://gustav_agent_broker:38443/v1 now", "The server is at gustav_agent_broker now"),
    ("Open www.example.org/page and ftp://files.example.net/x", "Open example.org and files.example.net"),
    ("The URL in a link (https://example.com) stays a host", "The URL in a link (example.com) stays a host"),
    ("A text with no URL: a.b and c://", "A text with no URL: a.b and c://"),
])
def test_a_url_becomes_its_host_name(text: str, expected: str) -> None:
    assert one(urls.FILTER, text, EN) == expected


# --- paths -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("word, expected", [
    ("src/app/main.py", True), ("/etc/nginx/", True), ("~/.config/gustav/local.yaml", True), ("./run.sh", True),
    ("../other/dir", True), ("components/voice_client", False), ("tests/test_x.py", True), ("a/b.c", True),
    ("C:\\Users\\x\\file.txt", True), ("..\\other\\dir", True), ("\\\\server\\share", True),
    ("and/or", False), ("read/write", False), ("I/O", False), ("tests/", True), ("/", True), ("1/2", False), ("km/h", False),
    ("https://a.b/c", False), ("git@github.com:npstash/x.git", False), ("main.py", False), ("3.14", False),
])
def test_a_word_is_a_path_by_the_rules(word: str, expected: bool) -> None:
    assert paths.is_path(word=word) is expected


@pytest.mark.parametrize("text, expected", [
    ("I changed src/app/main.py and /etc/nginx/ today.", "I changed main and nginx today."),
    ("The file ~/.config/gustav/local.yaml holds the values (see ./run.sh).",
     "The file local holds the values (see run)."),
    ("Read components/voice_client/tests/test_x.py, then components/voice_client.",
     "Read test_x, then components/voice_client."),
    ("Use and/or and read/write; the speed is 3 km/h.", "Use and/or and read/write; the speed is 3 km/h."),
    ("On Windows: C:\\Users\\x\\file.txt and ..\\dir\\archive.tar.gz.", "On Windows: file and archive.tar."),
    ("The hidden file ~/.bashrc and the folder /var/log/", "The hidden file bashrc and the folder log"),
    ("Quoted: \"src/x/y.md\", 'lib/z.so'.", "Quoted: \"y\", 'z'."),
    ("See src/app/engines.py:105 and ./run.sh:12:7, at 12:30.", "See engines and run, at 12:30."),
    ("Run pytest tests/ now, not tests or 3 km/h.", "Run pytest tests now, not tests or 3 km/h."),
])
def test_a_path_becomes_its_file_name_or_its_last_folder(text: str, expected: str) -> None:
    assert one(paths.FILTER, text, EN) == expected


# --- hashes ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Commit a406b82 is on main.", "Commit  is on main."),
    ("Merged 6d2256bbc895 and 20cd4aefb0a1234567890abcdef1234567890abc.", "Merged  and ."),
    ("The decade added a facade; deadbeef too, and 1234567 stays, as does abcdefg and DEADBEEF1.",
     "The decade added a facade; deadbeef too, and 1234567 stays, as does abcdefg and ."),
    ("The key SHA256:AbCdEf+/0123456789= and MD5:0123456789abcdef0123456789abcdef are known.",
     "The key  and  are known."),
    ("The fingerprint ab:cd:ef:12:34:56 of the host; the time 12:30 stays.",
     "The fingerprint  of the host; the time 12:30 stays."),
    ("Version 1.2.3 and the ID 1a2b3c4d5e stay or go: 1a2b3c4d5e goes.", "Version 1.2.3 and the ID  stay or go:  goes."),
    ("A word in a name like release_1a2b3c4d stays.", "A word in a name like release_1a2b3c4d stays."),
])
def test_hashes_and_fingerprints_are_removed(text: str, expected: str) -> None:
    assert one(hashes.FILTER, text, EN) == expected


def test_git_output_with_commit_ids_is_spoken_without_them() -> None:
    reply = ("Pushed:\n```\nTo github.com:npstash/x.git\n   a406b82..6d2256b  main -> main\n```\n"
             "The commit is 6d2256bbc895 (Copy models of the host). HEAD is now at a406b82.")
    assert spoken(reply) == "Pushed:\n\ncode omitted\n\nThe commit is. HEAD is now at."


# --- parentheses -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("I fixed the bug (line 42) in the parser (see above).", "I fixed the bug  in the parser ."),
    ("Nested (a (b) c) text.", "Nested  text."),
    ("An open (bracket on one line\nand a close) on the next.", "An open bracket on one line\nand a close on the next."),
    ("No brackets.", "No brackets."),
])
def test_the_text_in_parentheses_is_removed(text: str, expected: str) -> None:
    assert one(parentheses.FILTER, text, EN) == expected


# --- symbols ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Use x <y> and {a: b} with [1, 2] and a_b | c ^ d \\ e ~ f # g * h `i`.",
     "Use x y and a: b with 1, 2 and a b c d e f g h i."),
    ("Spaces   before , punctuation . and after.", "Spaces before, punctuation. and after."),
    ("Commit . The end , . !", "Commit. The end!"),
    ("Wait . . . then, ; go", "Wait... then, go"),
    (", starts with a comma\n. . .\n\n\n\nmany blank lines", "starts with a comma\n\nmany blank lines"),
    ("Thanks! ... (that is all)", "Thanks. (that is all)"),
])
def test_symbols_are_removed_and_the_white_space_is_cleaned(text: str, expected: str) -> None:
    assert one(symbols.FILTER, text, EN) == expected


# --- the map from the spoken text to the text of the entry -------------------------------------------------------

def test_a_kept_word_comes_from_its_own_characters() -> None:
    text = "## The **parser** and _soft_ words\n- a [link](https://x.y/z) and `code`\n| a | b |"
    assert word_sources(markdown.FILTER, text) == [
        ("The", "The"), ("parser", "parser"), ("and", "and"), ("soft", "soft"), ("words", "words"), ("a", "a"),
        ("link", "link"), ("and", "and"), ("code", "code"), ("a", "a"), ("b", "b")]
    for item, plain in ((urls.FILTER, "No URL here."), (paths.FILTER, "No path here."),
                        (hashes.FILTER, "No hash here."), (parentheses.FILTER, "No brackets here."),
                        (symbols.FILTER, "No   symbols , here.")):
        assert word_sources(item, plain) == [(word, word) for word in re.findall(r"\w+", plain)]


def test_each_word_of_a_replacement_comes_from_the_whole_replaced_text() -> None:
    block = "```python\ndef f():\n    return 1\n```"
    assert word_sources(markdown.FILTER, f"See:\n{block}\nDone.") == [
        ("See", "See"), ("code", block), ("omitted", block), ("Done", "Done")]
    assert word_sources(markdown.FILTER, "Open:\n```\nnever closed") == [
        ("Open", "Open"), ("code", "```\nnever closed"), ("omitted", "```\nnever closed")]
    assert word_sources(urls.FILTER, "Pushed to https://www.github.com/npstash/x.") == [
        ("Pushed", "Pushed"), ("to", "to"), ("github", "https://www.github.com/npstash/x"),
        ("com", "https://www.github.com/npstash/x")]
    assert word_sources(paths.FILTER, "I changed (src/app/main.py:105) today.") == [
        ("I", "I"), ("changed", "changed"), ("main", "src/app/main.py:105"), ("today", "today")]
    assert word_sources(markdown.FILTER, "A \\*star\\* stays") == [("A", "A"), ("star", "star"), ("stays", "stays")]


def test_a_removed_text_has_no_word() -> None:
    assert word_sources(hashes.FILTER, "Commit a406b82 is on main.") == [
        ("Commit", "Commit"), ("is", "is"), ("on", "on"), ("main", "main")]
    assert word_sources(parentheses.FILTER, "The bug (line 42) is fixed.") == [
        ("The", "The"), ("bug", "bug"), ("is", "is"), ("fixed", "fixed")]
    assert word_sources(markdown.FILTER, "Text <b>bold</b>\n\n---\n[1]: https://x.y") == [
        ("Text", "Text"), ("bold", "bold")]
    assert word_sources(symbols.FILTER, "a_b | c") == [("a", "a"), ("b", "b"), ("c", "c")]


def test_the_pipeline_maps_each_spoken_word_to_the_text_of_the_entry() -> None:
    text = ("## Done\n\nI fixed `src/app/parser.py` (commit a1b2c3d), see https://github.com/npstash/x.\n\n"
            "```\ngit push\n```\n*Thanks.*")
    result = SpeechFilters.of(DEFAULT_NAMES).apply(text=text, context=EN)
    assert result.text == "Done\n\nI fixed parser, see github.com.\n\ncode omitted\n\nThanks."
    assert word_sources(SpeechFilters.of(DEFAULT_NAMES), text) == [
        ("Done", "Done"), ("I", "I"), ("fixed", "fixed"), ("parser", "src/app/parser.py"), ("see", "see"),
        ("github", "https://github.com/npstash/x"), ("com", "https://github.com/npstash/x"),
        ("code", "```\ngit push\n```"), ("omitted", "```\ngit push\n```"), ("Thanks", "Thanks")]
    # A filter that would leave no text does not run: its map does not apply either.
    stopped = SpeechFilters.of(["markdown", "parentheses"]).apply(text="**(see `log`)**", context=EN)
    assert stopped.text == "(see log)" and text_of(stopped, "**(see `log`)**", "log") == "log"


def text_of(result: SpokenText, original: str, word: str) -> str:
    start = result.text.index(word)
    first, last = result.source(start=start, end=start + len(word))
    return original[first:last]


def test_the_map_of_no_characters_is_an_empty_range_at_its_position() -> None:
    text = SpokenText.of(text="ab")
    assert text.source(start=1, end=1) == (1, 1) and text.source(start=2, end=2) == (2, 2)
    assert SpokenText.of(text="").source(start=0, end=0) == (0, 0)
    assert SpokenText.of(text="  x  ").strip() == SpokenText(text="x", sources=((2, 3),))
    assert SpokenText.of(text="   ").strip() == SpokenText(text="", sources=())


# --- the pipeline and its configuration ----------------------------------------------------------------------------

def test_the_filters_run_in_the_order_of_the_list_and_each_name_is_known() -> None:
    assert DEFAULT_NAMES == ("markdown", "urls", "paths", "hashes", "parentheses", "symbols")
    assert set(FILTERS) == set(DEFAULT_NAMES)
    text = "See [main](https://example.com/src/main.py) and `src/x.py` (commit a1b2c3d)."
    for names in (["markdown", "paths"], ["paths", "markdown"]):
        assert SpeechFilters.of(names).apply(text=text, context=EN).text == "See main and x (commit a1b2c3d)."
    assert SpeechFilters.of(["symbols"]).apply(text=text, context=EN).text == (
        "See main (https://example.com/src/main.py) and src/x.py (commit a1b2c3d).")
    assert SpeechFilters.of([]).apply(text=" plain ", context=EN).text == "plain"
    assert SpeechFilters.of(["hashes", "parentheses"]).names == ("hashes", "parentheses")
    with pytest.raises(ConfigError, match="emoji"):
        SpeechFilters.of(["markdown", "emoji"])


def test_the_pipeline_stops_before_a_filter_that_would_leave_no_text() -> None:
    # parentheses would remove all; symbols after it does not run.
    assert SpeechFilters.of(["markdown", "parentheses", "symbols"]).apply(
        text="**(see `log`)**", context=EN).text == "(see log)"
    assert SpeechFilters.of(["hashes"]).apply(text="a1b2c3d4e5", context=EN).text == "a1b2c3d4e5"
    assert SpeechFilters.of(["hashes", "symbols"]).apply(text="a1b2c3d4e5 ~", context=EN).text == "~"
    assert SpeechFilters.of(list(DEFAULT_NAMES)).apply(text="  ", context=EN).text == ""


def test_the_key_speech_filters_takes_only_known_names_and_applies_at_once(tmp_path: Path) -> None:
    check_names(["markdown", "symbols"])
    check_names([])
    bad_values: list[JsonValue] = [["markdown", "emoji"], "markdown", [1], None]
    for bad in bad_values:
        with pytest.raises(ConfigError):
            check_names(bad)
    conf = settings.load(local_path=None)
    assert conf.get("speech.filters") == list(DEFAULT_NAMES)
    assert not settings.applies_at_restart("speech.filters")
    local = tmp_path / "voice_client.yaml"
    local.write_text("speech:\n  filters: [markdown, emoji]\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="speech.filters"):
        settings.load(settings.CONFIG_FILE, local)
    local.write_text("speech:\n  filters: [symbols]\n", encoding="utf-8")
    assert settings.load(settings.CONFIG_FILE, local).get("speech.filters") == ["symbols"]


def test_the_phrases_of_the_filters_come_from_the_language_settings() -> None:
    phrases = settings.load_languages().phrases
    assert phrases.text(key="code_omitted", language="en") == "code omitted"
    assert phrases.text(key="code_omitted", language="pl") == "kod pominięty"
    assert phrases.languages() == {"en", "pl"}
