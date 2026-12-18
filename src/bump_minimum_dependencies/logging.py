"""Define logger tools."""

__all__ = [
    "configure_logging",
    "log_uv_command",
    "logger",
    "package_prefix",
    "stderr_console",
]

import logging
import os
import sys

from rich.console import Console
from rich.highlighter import ReprHighlighter
from rich.logging import RichHandler
from rich.text import Text

keywords: list[str] = [
    "Skipping.",
    "Continuing.",
    "Requirements to update:",
    "frozen",
    "quiet",
    "Combined requirement:",
]

# The size used when standard error is not a terminal, such as in the log
# of a continuous integration job, instead of rich's default of 80 columns.
_NON_TERMINAL_WIDTH = 160
_NON_TERMINAL_HEIGHT = 25

logger: logging.Logger = logging.getLogger("bump-minimum-dependencies")
logger.addHandler(logging.NullHandler())


class _Highlighter(ReprHighlighter):
    """Highlight package prefixes and uv commands in log messages."""

    def highlight(self, text: Text) -> None:
        """Apply styles to ``text`` in place."""
        super().highlight(text)
        text.highlight_regex(r"^\[[^\]]+\]", "magenta")
        text.highlight_regex(r"(?<=^Running: ).+", "bold")


def stderr_console() -> Console:
    """
    Create a console that writes to standard error.

    When standard error is not a terminal and the ``COLUMNS`` environment
    variable does not give a width, the console is wide enough that most
    log messages are not wrapped and the summary table is not truncated.

    Returns
    -------
    rich.console.Console
        The console.
    """
    # Console.is_terminal is also true when FORCE_COLOR is set, so check
    # the stream itself.
    if sys.stderr.isatty() or os.environ.get("COLUMNS", "").isdigit():
        return Console(stderr=True)
    # rich ignores the width for TERM=dumb unless the height is also given.
    return Console(stderr=True, width=_NON_TERMINAL_WIDTH, height=_NON_TERMINAL_HEIGHT)


def configure_logging(verbosity: str | int = "WARNING") -> None:
    """
    Send log messages to standard error using rich.

    This is called by the command line tool. Importing the package does
    not configure logging, so applications that use the package keep
    control of their own logging configuration.

    Parameters
    ----------
    verbosity : str or int, optional
        The logging level, such as ``"DEBUG"`` or ``logging.INFO``.
    """
    logger.setLevel(verbosity)
    if any(isinstance(handler, RichHandler) for handler in logger.handlers):
        return
    logger.addHandler(
        RichHandler(
            # Keep standard output for the uv commands printed by --dry-run.
            console=stderr_console(),
            rich_tracebacks=False,
            show_time=False,
            show_path=False,
            markup=False,
            keywords=keywords,
            highlighter=_Highlighter(),
        )
    )


def package_prefix(package: str) -> str:
    """
    Create a prefix for log messages about a package.

    Examples
    --------
    >>> package_prefix("numpy")
    '[numpy]'
    """
    return f"[{package}]"


def log_uv_command(command: list[str]) -> None:
    """Log a uv command that is about to be run."""
    msg = f"Running: {' '.join(command)}"
    logger.info(msg)
