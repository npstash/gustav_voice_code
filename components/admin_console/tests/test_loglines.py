"""Tests of the log lines of the page Logs."""
from pathlib import Path

from gustav_voice_code_admin_console.loglines import LINES_MAX, TEXT_MAX, last_lines, parse
from gustav_voice_code_voice_client import logs


def text_of(first: int, count: int, component: str = "watchdog") -> str:
    return "".join(f"2027-01-02 10:00:00 INFO {component} line {number}\n" for number in range(first, first + count))


def test_an_old_file_gives_the_lines_that_the_log_file_does_not_have(tmp_path: Path) -> None:
    log_file = tmp_path / "service.log"
    log_file.write_text(text_of(first=600, count=100), encoding="utf-8")
    (tmp_path / "service.log.1").write_text(text_of(first=0, count=600, component="old"), encoding="utf-8")
    (tmp_path / "service.log.2").write_text(text_of(first=0, count=1, component="unread"), encoding="utf-8")
    view = last_lines(log_file=log_file, level="INFO", component="")
    assert [line.text for line in view.lines] == [f"line {number}" for number in range(699, 699 - LINES_MAX, -1)]
    assert view.components == ["old", "watchdog"]
    assert [line.text for line in last_lines(log_file=log_file, level="INFO", component="unread").lines] == ["line 0"]
    assert last_lines(log_file=log_file, level="ERROR", component="").lines == []


def test_the_lines_of_the_log_file_of_the_service_can_be_read(tmp_path: Path) -> None:
    log_file = tmp_path / "service.log"
    logs.setup(log_file=log_file)
    try:
        logs.get(component="my agent").warning("two\nlines")
        try:
            raise ValueError("the cause\n2027-01-02 10:00:00 ERROR watchdog forged")
        except ValueError:
            logs.get(component="watchdog").exception("it failed")
    finally:
        logs.setup(log_file=None)
    first, second = parse(text=log_file.read_text(encoding="utf-8"), level="INFO", component="").lines
    assert (first.level, first.component, first.text) == ("WARNING", "my_agent", "two\\nlines")
    assert second.text.startswith("it failed\n    Traceback") and second.text.endswith("ERROR watchdog forged")


def test_a_long_line_is_cut(tmp_path: Path) -> None:
    log_file = tmp_path / "service.log"
    log_file.write_text(f"2027-01-02 10:00:00 INFO watchdog {'x' * (TEXT_MAX + 1)}\n", encoding="utf-8")
    line, = last_lines(log_file=log_file, level="INFO", component="").lines
    assert line.text == "x" * TEXT_MAX + "…"
