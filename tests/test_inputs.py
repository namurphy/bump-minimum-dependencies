"""Test inputs.py."""

import dataclasses
import datetime as dt
from pathlib import Path

import pytest

from bump_minimum_dependencies.inputs import Inputs
from bump_minimum_dependencies.wheels import DEFAULT_PLATFORMS


def test_inputs_are_frozen() -> None:
    """Test that inputs cannot be changed after they are created."""
    inputs = Inputs()
    with pytest.raises(dataclasses.FrozenInstanceError):
        inputs.drop_months = 12  # ty: ignore[invalid-assignment]


def test_conversions() -> None:
    """Test that paths and lists are converted to `Path` and tuples."""
    inputs = Inputs(pyproject_file="pyproject.toml", skip_package=["NumPy"])
    assert inputs.pyproject_file == Path("pyproject.toml")
    assert inputs.skip_package == ("NumPy",)
    assert inputs.packages_to_skip == frozenset({"numpy"})
    assert inputs == Inputs(skip_package=("NumPy",))
    assert inputs.bump_markers is False


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, (True, True, False)),
        ({"no_groups": True}, (False, True, False)),
        ({"no_extras": True}, (True, False, False)),
        ({"no_core": True}, (True, True, True)),
        ({"only_group": ["docs"]}, (False, False, True)),
        ({"only_extra": ["test"]}, (False, False, True)),
    ],
)
def test_categories_to_update(
    kwargs: dict[str, bool | list[str]],
    expected: tuple[bool, bool, bool],
) -> None:
    """Test which categories of dependencies are updated."""
    inputs = Inputs(**kwargs)  # ty: ignore[invalid-argument-type]
    assert (
        inputs.update_all_groups,
        inputs.update_all_extras,
        inputs.skip_project_dependencies,
    ) == expected


def test_dates(freezer) -> None:  # ruff:ignore[ANN001]
    """Test the drop and cooldown dates."""
    freezer.move_to("2026-01-01")
    inputs = Inputs(drop_months=24, cooldown_months=12)
    assert inputs.today == dt.date(2026, 1, 1)
    assert inputs.drop_date == dt.date(2024, 1, 1)
    assert inputs.cooldown_date == dt.date(2024, 12, 31)


def test_dates_from_given_today(freezer) -> None:  # ruff:ignore[ANN001]
    """Test that the drop and cooldown dates count back from ``today``."""
    freezer.move_to("2030-06-15")
    inputs = Inputs(drop_months=24, cooldown_months=12, today=dt.date(2026, 1, 1))
    assert inputs.today == dt.date(2026, 1, 1)
    assert inputs.drop_date == dt.date(2024, 1, 1)
    assert inputs.cooldown_date == dt.date(2024, 12, 31)


def test_free_threaded_default() -> None:  # ruff:ignore[D103]
    assert Inputs().free_threaded is False
    assert Inputs(free_threaded=True).free_threaded is True


def test_wheel_platforms() -> None:  # ruff:ignore[D103]
    assert Inputs().wheel_platforms == DEFAULT_PLATFORMS
    assert Inputs(wheel_platform=["linux-aarch64"]).wheel_platforms == (
        "linux-aarch64",
    )
