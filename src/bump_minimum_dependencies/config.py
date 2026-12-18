"""Read settings from the ``[tool.bump-minimum-dependencies]`` table."""

__all__ = [
    "CATEGORY_TABLES",
    "NOT_SETTABLE",
    "TOOL_TABLE",
    "CategoryKey",
    "CategoryKind",
    "ConfigError",
    "Window",
    "category_windows_from_table",
    "settable_options",
    "settings_from_table",
]

import dataclasses
import difflib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import click
from packaging.utils import canonicalize_name

TOOL_TABLE = "bump-minimum-dependencies"

NOT_SETTABLE = frozenset({"pyproject-file", "dry-run", "lock"})
"""
Options that the table cannot set, besides hidden ones and ``--help``.

``--lock`` is here because ``uv lock`` can run code from the project, so
a ``pyproject.toml`` that is not trusted must not be able to turn it on.
"""

type CategoryKind = Literal["group", "extra"]

CATEGORY_TABLES: dict[str, CategoryKind] = {"groups": "group", "extras": "extra"}
"""The subtables that set windows for categories, and their category kinds."""

_WINDOW_KEYS = {"drop-months": "drop_months", "cooldown-months": "cooldown_months"}

type CategoryKey = tuple[CategoryKind, str | None]
"""
A category kind (``"group"`` or ``"extra"``) with a normalized name, or
`None` for every category of that kind.
"""


@dataclasses.dataclass(frozen=True)
class Window:
    """
    The drop and cooldown periods set for a category, in months.

    `None` means that the value is not set for the category, so it is
    taken from a less specific setting.
    """

    drop_months: float | None = None
    cooldown_months: float | None = None

    def __or__(self, fallback: "Window") -> "Window":
        """
        Fill in the values not set in this window from ``fallback``.

        Examples
        --------
        >>> Window(drop_months=6) | Window(drop_months=12, cooldown_months=3)
        Window(drop_months=6, cooldown_months=3)
        """
        return Window(
            drop_months=(
                fallback.drop_months if self.drop_months is None else self.drop_months
            ),
            cooldown_months=(
                fallback.cooldown_months
                if self.cooldown_months is None
                else self.cooldown_months
            ),
        )


class ConfigError(ValueError):
    """An error in the ``[tool.bump-minimum-dependencies]`` table."""

    def __init__(self, pyproject_file: Path | str, message: str) -> None:
        super().__init__(f"[tool.{TOOL_TABLE}] in {pyproject_file}: {message}")


def _key(option: click.Option) -> str:
    """Get the name of an option without its leading dashes, like ``drop-months``."""
    long_names = [opt for opt in option.opts if opt.startswith("--")]
    return (long_names or option.opts)[0].lstrip("-")


def settable_options(
    command: click.Command, ctx: click.Context
) -> dict[str, click.Option]:
    """
    Get the options of a command that the table can set.

    Parameters
    ----------
    command : `click.Command`
        The command whose options are read.

    ctx : `click.Context`
        The context of the command.

    Returns
    -------
    dict of str to `click.Option`
        The options, by their long name without dashes. Hidden options,
        options that don't pass a value to the command (such as
        ``--help``, ``--version`` and ``--no-config``), and those in
        `NOT_SETTABLE` are left out.
    """
    return {
        _key(param): param
        for param in command.get_params(ctx)
        if isinstance(param, click.Option)
        and param.expose_value
        and not param.hidden
        and _key(param) not in NOT_SETTABLE
    }


def _unknown_key_message(key: str, options: Mapping[str, click.Option]) -> str:
    if key in NOT_SETTABLE:
        return f"{key!r} can only be given on the command line."
    message = f"Unknown setting {key!r}."
    if matches := difflib.get_close_matches(key, options, n=1):
        message += f" Did you mean {matches[0]!r}?"
    return message


def _check_type(key: str, value: object, option: click.Option) -> str | None:
    """Return why ``value`` has the wrong TOML type for ``option``, if it does."""
    if option.is_flag:
        if not isinstance(value, bool):
            return f"{key!r} must be true or false."
    elif option.multiple:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return f"{key!r} must be an array of strings."
    elif isinstance(value, bool) or not isinstance(value, int | float | str):
        return f"{key!r} must be a number or a string."
    return None


def settings_from_table(
    table: Mapping[str, Any],
    *,
    command: click.Command,
    ctx: click.Context,
    pyproject_file: Path | str,
) -> dict[str, Any]:
    """
    Convert the ``[tool.bump-minimum-dependencies]`` table into defaults
    for the command line options.

    Parameters
    ----------
    table : mapping
        The table, as read from ``pyproject.toml``.

    command : `click.Command`
        The command whose options the table sets.

    ctx : `click.Context`
        The context of the command.

    pyproject_file : path-like
        The file the table was read from, for error messages.

    Returns
    -------
    dict of str to object
        The values, keyed by parameter name, for use as
        `click.Context.default_map`.

    Raises
    ------
    ConfigError
        If a key is not an option that the table can set, or its value
        has the wrong type or is not valid for the option. The
        ``groups`` and ``extras`` subtables are left out; see
        `category_windows_from_table`.
    """
    options = settable_options(command, ctx)
    settings: dict[str, Any] = {}
    for key, value in table.items():
        if key in CATEGORY_TABLES:
            continue
        option = options.get(key)
        if option is None or option.name is None:
            raise ConfigError(pyproject_file, _unknown_key_message(key, options))
        if problem := _check_type(key, value, option):
            raise ConfigError(pyproject_file, problem)
        try:
            option.type_cast_value(ctx, value)
        except click.BadParameter as exc:
            raise ConfigError(pyproject_file, f"{key!r}: {exc.message}") from exc
        settings[option.name] = value
    return settings


def _window(
    table: Mapping[str, Any], *, where: str, pyproject_file: Path | str
) -> Window:
    """Read the window set by the number values of a table."""
    values: dict[str, float] = {}
    for key, value in table.items():
        if isinstance(value, dict):
            continue
        if key not in _WINDOW_KEYS:
            msg = f"Unknown setting {key!r} in {where}."
            if matches := difflib.get_close_matches(key, _WINDOW_KEYS, n=1):
                msg += f" Did you mean {matches[0]!r}?"
            raise ConfigError(pyproject_file, msg)
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            msg = f"{key!r} in {where} must be a non-negative number."
            raise ConfigError(pyproject_file, msg)
        values[_WINDOW_KEYS[key]] = value
    window = Window(**values)
    if (
        window.drop_months is not None
        and window.cooldown_months is not None
        and window.cooldown_months > window.drop_months
    ):
        msg = (
            f"cooldown-months={window.cooldown_months} cannot exceed "
            f"drop-months={window.drop_months} in {where}."
        )
        raise ConfigError(pyproject_file, msg)
    return window


def category_windows_from_table(
    table: Mapping[str, Any], *, pyproject_file: Path | str
) -> dict[CategoryKey, Window]:
    """
    Read the drop and cooldown periods set for dependency groups and
    extras.

    In the ``groups`` (or ``extras``) subtable of the
    ``[tool.bump-minimum-dependencies]`` table, ``drop-months`` and
    ``cooldown-months`` set the periods for every dependency group (or
    extra), and a table named after a group (or extra) sets them for
    that one.

    Parameters
    ----------
    table : mapping
        The ``[tool.bump-minimum-dependencies]`` table, as read from
        ``pyproject.toml``.

    pyproject_file : path-like
        The file the table was read from, for error messages.

    Returns
    -------
    dict of `CategoryKey` to `Window`
        The windows set, keyed by category kind and normalized name, or
        `None` for those set for every category of a kind. Windows that
        set nothing are left out.

    Raises
    ------
    ConfigError
        If a subtable is not a table, has a key other than
        ``drop-months`` and ``cooldown-months`` or a value that is not a
        non-negative number, or sets a cooldown period longer than its
        drop period.

    Examples
    --------
    >>> table = {"groups": {"drop-months": 12, "docs": {"drop-months": 6}}}
    >>> windows = category_windows_from_table(table, pyproject_file="pyproject.toml")
    >>> windows["group", None]
    Window(drop_months=12, cooldown_months=None)
    >>> windows["group", "docs"]
    Window(drop_months=6, cooldown_months=None)
    """
    windows: dict[CategoryKey, Window] = {}
    for table_name, kind in CATEGORY_TABLES.items():
        subtable = table.get(table_name, {})
        if not isinstance(subtable, dict):
            msg = f"{table_name!r} must be a table."
            raise ConfigError(pyproject_file, msg)
        named: dict[CategoryKey, Window] = {
            (kind, None): _window(
                subtable, where=table_name, pyproject_file=pyproject_file
            )
        }
        for name, value in subtable.items():
            if isinstance(value, dict):
                named[kind, canonicalize_name(name)] = _window(
                    value, where=f"{table_name}.{name}", pyproject_file=pyproject_file
                )
        windows.update({key: w for key, w in named.items() if w != Window()})
    return windows
