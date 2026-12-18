"""Test config.py."""

from typing import Any

import click
import pytest

from bump_minimum_dependencies.config import (
    ConfigError,
    Window,
    category_windows_from_table,
    settable_options,
    settings_from_table,
)
from bump_minimum_dependencies.main import main


def _settings(table: dict[str, Any]) -> dict[str, Any]:
    ctx = click.Context(main)
    return settings_from_table(
        table, command=main, ctx=ctx, pyproject_file="pyproject.toml"
    )


def test_settable_options() -> None:
    """Test that only options passed to main() can be set, except a few."""
    names = set(settable_options(main, click.Context(main)))
    assert {"drop-months", "skip-package", "require-wheels", "verbosity"} <= names
    for name in (
        "pyproject-file",
        "dry-run",
        "lock",
        "today",
        "no-config",
        "help",
        "version",
    ):
        assert name not in names


def test_settings_from_table() -> None:
    """Test that keys become parameter names and values are kept."""
    table = {
        "drop-months": 36,
        "cooldown-months": 30.5,
        "require-wheels": True,
        "skip-package": ["numpy", "scipy"],
        "wheel-platform": ["macos-arm64"],
        "verbosity": "info",
    }
    assert _settings(table) == {
        "drop_months": 36,
        "cooldown_months": 30.5,
        "require_wheels": True,
        "skip_package": ["numpy", "scipy"],
        "wheel_platform": ["macos-arm64"],
        "verbosity": "info",
    }


def test_empty_table() -> None:  # ruff:ignore[D103]
    assert _settings({}) == {}


@pytest.mark.parametrize(
    ("table", "message"),
    [
        (
            {"drop-mnths": 3},
            "Unknown setting 'drop-mnths'. Did you mean 'drop-months'?",
        ),
        ({"frobnicate": 3}, "Unknown setting 'frobnicate'."),
        ({"dry-run": True}, "'dry-run' can only be given on the command line."),
        ({"pyproject-file": "a.toml"}, "'pyproject-file' can only be given"),
        ({"lock": True}, "'lock' can only be given on the command line."),
        ({"today": "2026-01-01"}, "Unknown setting 'today'."),
        ({"require-wheels": "true"}, "'require-wheels' must be true or false."),
        ({"skip-package": "numpy"}, "'skip-package' must be an array of strings."),
        ({"skip-package": [1]}, "'skip-package' must be an array of strings."),
        ({"drop-months": True}, "'drop-months' must be a number or a string."),
        ({"drop-months": [1]}, "'drop-months' must be a number or a string."),
        ({"drop-months": -1}, "'drop-months':"),
        ({"wheel-platform": ["amiga"]}, "'wheel-platform':"),
        ({"verbosity": "LOUD"}, "'verbosity':"),
    ],
)
def test_invalid_settings(table: dict[str, Any], message: str) -> None:
    """Test that invalid keys and values are rejected with a clear message."""
    with pytest.raises(ConfigError) as excinfo:
        _settings(table)
    assert str(excinfo.value).startswith(
        "[tool.bump-minimum-dependencies] in pyproject.toml: "
    )
    assert message in str(excinfo.value)


def test_groups_and_extras_are_not_options() -> None:
    """Test that the category subtables are left to `category_windows_from_table`."""
    table = {"drop-months": 12, "groups": {"drop-months": 6}, "extras": {}}
    assert _settings(table) == {"drop_months": 12}


def test_category_windows_from_table() -> None:  # ruff:ignore[D103]
    table = {
        "drop-months": 24,
        "groups": {
            "drop-months": 12,
            "cooldown-months": 6.5,
            "Docs_Build": {"drop-months": 6},
            "empty": {},
        },
        "extras": {"test": {"cooldown-months": 3}},
    }
    assert category_windows_from_table(table, pyproject_file="pyproject.toml") == {
        ("group", None): Window(drop_months=12, cooldown_months=6.5),
        ("group", "docs-build"): Window(drop_months=6),
        ("extra", "test"): Window(cooldown_months=3),
    }


def test_no_category_windows() -> None:  # ruff:ignore[D103]
    assert category_windows_from_table({}, pyproject_file="pyproject.toml") == {}


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ({"groups": 12}, "'groups' must be a table."),
        (
            {"groups": {"drop-mnths": 12}},
            "Unknown setting 'drop-mnths' in groups. Did you mean 'drop-months'?",
        ),
        (
            {"extras": {"test": {"skip-package": ["numpy"]}}},
            "Unknown setting 'skip-package' in extras.test.",
        ),
        (
            {"groups": {"drop-months": "12"}},
            "'drop-months' in groups must be a non-negative number.",
        ),
        (
            {"groups": {"docs": {"cooldown-months": True}}},
            "'cooldown-months' in groups.docs must be a non-negative number.",
        ),
        (
            {"extras": {"drop-months": -1}},
            "'drop-months' in extras must be a non-negative number.",
        ),
        (
            {"groups": {"docs": {"drop-months": 6, "cooldown-months": 9}}},
            "cooldown-months=9 cannot exceed drop-months=6 in groups.docs.",
        ),
    ],
)
def test_invalid_category_windows(table: dict[str, Any], message: str) -> None:
    """Test that invalid category subtables are rejected with a clear message."""
    with pytest.raises(ConfigError) as excinfo:
        category_windows_from_table(table, pyproject_file="pyproject.toml")
    assert str(excinfo.value) == (
        f"[tool.bump-minimum-dependencies] in pyproject.toml: {message}"
    )


def test_window_fallback() -> None:  # ruff:ignore[D103]
    assert Window(cooldown_months=3) | Window(drop_months=6, cooldown_months=4) == (
        Window(drop_months=6, cooldown_months=3)
    )
    assert Window() | Window() == Window()
