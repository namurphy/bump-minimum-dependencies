"""Define the exit statuses of the command line tool."""

__all__ = ["ExitStatus"]

import enum


class ExitStatus(enum.IntEnum):
    """
    The exit statuses of ``bump-minimum-dependencies``.

    When several apply to a run, the lowest one other than `SUCCESS` is
    used. The numbers are part of the public interface.
    """

    SUCCESS = 0
    """Every update was made, or nothing needed to be updated."""

    UNEXPECTED_ERROR = 1
    """
    An unexpected error, either while planning the update of one
    requirement, which was skipped, or that stopped the run. This is the
    status that Python uses for an uncaught exception.
    """

    INVALID_OPTIONS = 2
    """
    The options are invalid, or inconsistent with each other or with
    ``pyproject.toml``. This is the status that click uses.
    """

    INVALID_PYPROJECT = 3
    """
    ``pyproject.toml`` cannot be read, has invalid settings for this
    tool, or lacks something that the options need.
    """

    UV_ADD_FAILED = 4
    """A ``uv add`` command failed."""

    UV_LOCK_FAILED = 5
    """The ``uv lock`` command failed."""

    MULTIPLE_ENTRIES = 6
    """
    A package that needs updating has more than one entry in the same
    category, which ``uv add`` cannot update.
    """

    PYPI_UNAVAILABLE = 7
    """
    A request to PyPI failed, other than because the package is not on
    PyPI, so its requirements were not checked.
    """
