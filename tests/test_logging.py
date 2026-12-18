"""Test logging.py."""

import logging
import sys

import pytest
from rich.logging import RichHandler

from bump_minimum_dependencies import logging as bmd_logging


def test_import_does_not_configure_root_logger() -> None:
    """Test that importing the package leaves the root logger alone."""
    assert not any(
        isinstance(handler, RichHandler) for handler in logging.getLogger().handlers
    )


def test_configure_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test that configure_logging sets the level and adds one handler,
    which writes to standard error.
    """
    logger = bmd_logging.logger
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logger.level)

    bmd_logging.configure_logging("DEBUG")
    bmd_logging.configure_logging("INFO")

    assert logger.level == logging.INFO
    rich_handlers = [h for h in logger.handlers if isinstance(h, RichHandler)]
    assert len(rich_handlers) == 1
    assert not rich_handlers[0].markup
    assert rich_handlers[0].console.stderr


def test_messages_are_plain_text(caplog: pytest.LogCaptureFixture) -> None:
    """Test that log messages contain no rich markup."""
    with caplog.at_level(logging.INFO, logger=bmd_logging.logger.name):
        bmd_logging.log_uv_command(["uv", "add", "--frozen", "foo[test]>=1"])
    assert caplog.messages == ["Running: uv add --frozen foo[test]>=1"]


@pytest.mark.parametrize(
    ("is_terminal", "env", "expected"),
    [
        (False, {}, 160),
        (False, {"FORCE_COLOR": "1"}, 160),
        (False, {"FORCE_COLOR": "1", "TERM": "dumb"}, 160),
        (False, {"COLUMNS": "100"}, 100),
        (True, {"COLUMNS": "100"}, 100),
        (True, {"TERM": "dumb"}, 80),
    ],
)
def test_stderr_console_width(
    monkeypatch: pytest.MonkeyPatch,
    is_terminal: bool,  # ruff:ignore[FBT001]
    env: dict[str, str],
    expected: int,
) -> None:
    """Test that the console is wide only when not writing to a terminal."""
    for name in ("COLUMNS", "FORCE_COLOR", "TTY_COMPATIBLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: is_terminal)

    console = bmd_logging.stderr_console()

    assert console.stderr
    assert console.width == expected
