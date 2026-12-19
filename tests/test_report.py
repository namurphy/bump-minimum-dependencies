"""Test the summary table."""

import datetime as dt
from pathlib import Path

import pytest
from _pytest.monkeypatch import MonkeyPatch
from packaging.requirements import Requirement
from rich.console import Console

from bump_minimum_dependencies import bump
from bump_minimum_dependencies.exit_status import ExitStatus
from bump_minimum_dependencies.inputs import Inputs

PYPROJECT = """\
[project]
name = "a"
{requires_python}
dependencies = ["numpy>=1.22.4"]
"""


def _table_text(report: bump.BumpReport) -> str:
    console = Console(width=200, record=True)
    console.print(report.table())
    return console.export_text()


@pytest.mark.parametrize(
    ("date", "expected"),
    [
        # The new minimum is numpy 2.0, which has no wheels for Python 3.13.
        pytest.param(
            "2026-06-15",
            ("linux-x86_64", "macos-arm64", "windows-amd64"),
            id="no wheels",
        ),
        # The new minimum is numpy 2.2, which has them.
        pytest.param("2026-12-15", (), id="wheels"),
    ],
)
def test_plan_reports_missing_wheels(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    date: str,
    expected: tuple[str, ...],
) -> None:
    freezer.move_to(date)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT.format(requires_python='requires-python = ">=3.13"'))
    monkeypatch.chdir(tmp_path)
    plan = bump.BumpMinimumDependencies(Inputs()).plan()
    assert [planned.missing_wheels for planned in plan] == [expected]


def test_plan_reports_missing_wheels_on_wheel_platforms(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    freezer.move_to("2026-06-15")
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT.format(requires_python='requires-python = ">=3.13"'))
    monkeypatch.chdir(tmp_path)
    plan = bump.BumpMinimumDependencies(
        Inputs(wheel_platform=["macos-x86_64", "linux-aarch64"])
    ).plan()
    assert [planned.missing_wheels for planned in plan] == [
        ("macos-x86_64", "linux-aarch64")
    ]


def test_plan_without_requires_python(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    freezer.move_to("2026-06-15")
    (tmp_path / "pyproject.toml").write_text(PYPROJECT.format(requires_python=""))
    monkeypatch.chdir(tmp_path)
    plan = bump.BumpMinimumDependencies(Inputs()).plan()
    assert [planned.missing_wheels for planned in plan] == [None]
    assert "Wheels" not in _table_text(bump.BumpReport(tuple(plan), dry_run=True))


def test_table_wheels_column() -> None:  # ruff:ignore[D103]
    report = bump.BumpReport(
        (
            bump.PlannedBump(
                Requirement("numpy>=1.22"), "numpy>=2", missing_wheels=("macos-arm64",)
            ),
            bump.PlannedBump(
                Requirement("scipy>=1.10"), "scipy>=1.14", missing_wheels=()
            ),
            bump.PlannedBump(Requirement("rich>=13"), "rich>=14"),
            bump.PlannedBump(
                Requirement("attrs>=22"),
                "attrs>=24",
                missing_wheels=("linux-x86_64",),
                pure_python=True,
            ),
            bump.PlannedBump(
                Requirement("uvloop>=0.17"),
                "uvloop>=0.19",
                missing_wheels=("linux-x86_64", "windows-amd64"),
                unavailable_wheels=("windows-amd64",),
            ),
        ),
        dry_run=True,
    )
    lines = _table_text(report).splitlines()
    assert any("Wheels" in line for line in lines)
    assert any("numpy" in line and "none for macos-arm64" in line for line in lines)
    assert any("scipy" in line and "yes" in line for line in lines)
    assert any("attrs" in line and "not needed (pure Python)" in line for line in lines)
    assert any(
        "uvloop" in line
        and "none for linux-x86_64; no release has any for windows-amd64" in line
        for line in lines
    )


def test_plan_reports_missing_wheels_for_marker(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    # numpy 2.0 has no wheels for Python 3.13, but only Linux is reported,
    # since the marker allows no other platform.
    freezer.move_to("2026-06-15")
    (tmp_path / "pyproject.toml").write_text(
        PYPROJECT.format(requires_python='requires-python = ">=3.13"').replace(
            '"numpy>=1.22.4"', """'numpy>=1.22.4; sys_platform == "linux"'"""
        )
    )
    monkeypatch.chdir(tmp_path)
    plan = bump.BumpMinimumDependencies(Inputs(bump_markers=True)).plan()
    assert [planned.missing_wheels for planned in plan] == [("linux-x86_64",)]


def test_table_notes_failure_reasons() -> None:
    """Test that failures with the same reason share a numbered note."""
    first, second, third = (
        bump.PlannedBump(Requirement(f"vtk{old}"), f"vtk{new}")
        for old, new in [("<9.8", ">=9.4,<9.8"), (">=9.3", ">=9.4"), ("", ">=9.4")]
    )
    report = bump.BumpReport(
        planned=(first, second, third),
        failed=(first, second, third),
        failure_reasons={first: "ambiguous", second: "ambiguous", third: "other"},
    )
    text = _table_text(report)
    assert text.count("failed (1)") == 2  # ruff:ignore[PLR2004]
    assert text.count("failed (2)") == 1
    assert "(1) vtk: ambiguous" in text
    assert "(2) vtk: other" in text


def test_table_lists_skipped_requirements() -> None:
    """
    Test that skipped requirements are listed with numbered notes, in
    their category, and don't make the run fail.
    """
    numpy = bump.PlannedBump(
        Requirement("numpy>=1.22"), "numpy>=2", bump.Category("group", "test")
    )
    reason = "PyPI lists no releases of this package."
    report = bump.BumpReport(
        planned=(numpy,),
        skipped=(
            bump.SkippedRequirement(
                Requirement("a>=1"), bump.Category("extra", "x"), reason
            ),
            bump.SkippedRequirement(Requirement("a"), bump.Category(), reason),
        ),
    )
    assert report.succeeded
    lines = _table_text(report).splitlines()
    rows = [line for line in lines if "│" in line and "Package" not in line]
    assert [row.split("│")[1].strip() for row in rows] == [
        "project",
        "group test",
        "extra x",
    ]
    assert "skipped (1)" in rows[0]
    assert ">=1" in rows[2]
    assert "skipped (1)" in rows[2]
    assert f"(1) a: {reason}" in [line.strip() for line in lines]


def test_plan_records_skipped_requirements(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Test that `plan` records each skipped requirement, once per call."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "b"\ndependencies = ["a>=0.64b0"]\n'
        'optional-dependencies.x = ["a"]\n'
    )
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(Inputs())
    monkeypatch.setattr(bumper.client, "get_project", lambda _: {"files": []})
    for _ in range(2):
        assert bumper.plan() == []
        assert bumper.skipped == [
            bump.SkippedRequirement(
                Requirement("a>=0.64b0"),
                bump.Category(),
                "PyPI lists no releases of this package.",
            ),
            bump.SkippedRequirement(
                Requirement("a"),
                bump.Category("extra", "x"),
                "PyPI lists no releases of this package.",
            ),
        ]


def test_table_wheels_column_no_release_has_any() -> None:
    """
    Test that the platforms aren't listed when no release has wheels for
    any platform checked, but are when some release has them for one.
    """
    platforms = ("linux-x86_64", "macos-arm64", "windows-amd64")
    report = bump.BumpReport(
        (
            bump.PlannedBump(
                Requirement("cymysql"),
                "cymysql>=1",
                missing_wheels=platforms,
                unavailable_wheels=platforms,
                wheel_platforms=platforms,
            ),
            bump.PlannedBump(
                Requirement("mysqlclient"),
                "mysqlclient>=2.2",
                missing_wheels=platforms[:2],
                unavailable_wheels=platforms[:2],
                wheel_platforms=platforms,
            ),
        ),
        dry_run=True,
    )
    lines = _table_text(report).splitlines()
    cymysql = next(line for line in lines if "cymysql" in line)
    assert "no release has any" in cymysql
    assert "linux" not in cymysql
    assert any(
        "mysqlclient" in line
        and "no release has any for linux-x86_64, macos-arm64" in line
        for line in lines
    )


def test_table_category_dates() -> None:
    """Test that the caption gives the dates of categories with their own periods."""
    numpy = bump.PlannedBump(
        Requirement("numpy>=1.22"), "numpy>=2", bump.Category("group", "docs")
    )
    report = bump.BumpReport(
        planned=(numpy,),
        category_dates=(("group docs", dt.date(2025, 7, 2), dt.date(2025, 10, 1)),),
    )
    # The caption wraps at the width of the table.
    assert "group docs: drop date 2025-07-02, cooldown date 2025-10-01" in " ".join(
        _table_text(report).split()
    )
    assert "drop date" not in _table_text(bump.BumpReport(planned=(numpy,)))


UV_ADD_FAILURE = bump.PlannedBump(
    Requirement("numpy>=1.22.4"), "numpy>=1.26", bump.Category()
)
MULTIPLE_ENTRIES = bump.PlannedBump(
    Requirement("scipy>=1.8"), "scipy>=1.14", bump.Category(), problem="2 entries"
)
PYPI_UNAVAILABLE = bump.SkippedRequirement(
    Requirement("a"), bump.Category(), "offline", ExitStatus.PYPI_UNAVAILABLE
)
UNEXPECTED_ERROR = bump.SkippedRequirement(
    Requirement("c"), bump.Category(), "a bug", ExitStatus.UNEXPECTED_ERROR
)
NO_RELEASES = bump.SkippedRequirement(Requirement("b"), bump.Category(), "no releases")


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        pytest.param(
            bump.BumpReport(planned=(UV_ADD_FAILURE,), lock_status="updated"),
            ExitStatus.SUCCESS,
            id="success",
        ),
        pytest.param(
            bump.BumpReport(
                failed=(MULTIPLE_ENTRIES, UV_ADD_FAILURE), lock_status="failed"
            ),
            ExitStatus.UV_ADD_FAILED,
            id="everything fails",
        ),
        pytest.param(
            bump.BumpReport(failed=(MULTIPLE_ENTRIES,), lock_status="failed"),
            ExitStatus.UV_LOCK_FAILED,
            id="uv lock fails and multiple entries",
        ),
        pytest.param(
            bump.BumpReport(failed=(MULTIPLE_ENTRIES,), dry_run=True),
            ExitStatus.MULTIPLE_ENTRIES,
            id="multiple entries",
        ),
        pytest.param(
            bump.BumpReport(
                failed=(MULTIPLE_ENTRIES,), skipped=(NO_RELEASES, PYPI_UNAVAILABLE)
            ),
            ExitStatus.MULTIPLE_ENTRIES,
            id="multiple entries and PyPI unavailable",
        ),
        pytest.param(
            bump.BumpReport(skipped=(NO_RELEASES, PYPI_UNAVAILABLE)),
            ExitStatus.PYPI_UNAVAILABLE,
            id="PyPI unavailable",
        ),
        pytest.param(
            bump.BumpReport(
                failed=(UV_ADD_FAILURE,), skipped=(PYPI_UNAVAILABLE, UNEXPECTED_ERROR)
            ),
            ExitStatus.UNEXPECTED_ERROR,
            id="unexpected error",
        ),
        pytest.param(
            bump.BumpReport(skipped=(NO_RELEASES,)),
            ExitStatus.SUCCESS,
            id="no releases",
        ),
    ],
)
def test_exit_status(report: bump.BumpReport, expected: ExitStatus) -> None:
    """Test that the lowest exit status that applies is used."""
    assert report.exit_status is expected
