"""Test the command line interface defined in main.py."""

import re
import shutil
import subprocess
import typing
from pathlib import Path

import click
import pytest
from _pytest.monkeypatch import MonkeyPatch
from click.testing import CliRunner

from bump_minimum_dependencies.main import main


def test_cli_end_to_end(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """
    Test that the CLI updates pyproject.toml as expected.

    Time is frozen with pytest-freezer rather than faked at the system
    level (e.g., with faketime), so that TLS certificate validation for
    requests to PyPI still uses the real time.
    """
    freezer.move_to("2026-01-01")

    data_dir = Path(__file__).parent / "data" / "basic_24_21"
    pyproject = tmp_path / "pyproject.toml"
    shutil.copy(data_dir / "pyproject.toml", pyproject)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        main,
        [
            "--pyproject-file=pyproject.toml",
            "--drop-months=24",
            "--cooldown-months=21",
            "--verbosity=INFO",
        ],
    )

    assert result.exit_code == 0, result.output
    assert pyproject.read_text() == (data_dir / "pyproject.expected.toml").read_text()
    assert "Updates" in result.stderr


def test_cli_no_updates(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that the CLI says so when no requirement needs updating."""
    freezer.move_to("2026-01-01")
    pyproject = tmp_path / "pyproject.toml"
    shutil.copy(BASIC_DATA / "pyproject.expected.toml", pyproject)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        main, ["--drop-months=24", "--cooldown-months=21", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert result.stderr == (
        "No requirements need updating (categories checked: project, "
        "group group, extra group).\n"
    )


def test_cli_today(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that --today replaces today's date, and is hidden from --help."""
    # Without --today, many requirements would need updating by this date.
    freezer.move_to("2030-01-01")
    pyproject = tmp_path / "pyproject.toml"
    shutil.copy(BASIC_DATA / "pyproject.expected.toml", pyproject)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        main,
        ["--drop-months=24", "--cooldown-months=21", "--dry-run", "--today=2026-01-01"],
    )

    assert result.exit_code == 0, result.output
    assert result.stderr.startswith("No requirements need updating")
    assert "--today" not in CliRunner().invoke(main, ["--help"]).output


def test_cli_undefined_group() -> None:
    """Test that the CLI reports an undefined dependency group."""
    pyproject = Path(__file__).parent / "data" / "simple_pyproject" / "pyproject.toml"
    result = CliRunner().invoke(
        main, [f"--pyproject-file={pyproject}", "--only-group=undefined", "--dry-run"]
    )
    assert result.exit_code == 1
    assert "undefined" in result.output


BASIC_DATA = Path(__file__).parent / "data" / "basic_24_21"


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("", id="current directory without uv on PATH"),
        pytest.param("sub", id="other directory"),
    ],
)
def test_cli_pyproject_in_directory(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    path: str,
) -> None:
    """
    Test that the pyproject.toml given by --pyproject-file is updated,
    using the uv installed with this package even when uv is not on PATH.
    """
    freezer.move_to("2026-01-01")
    pyproject = tmp_path / path / "pyproject.toml"
    pyproject.parent.mkdir(exist_ok=True)
    shutil.copy(BASIC_DATA / "pyproject.toml", pyproject)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")

    result = CliRunner().invoke(
        main,
        [
            f"--pyproject-file={pyproject.relative_to(tmp_path)}",
            "--drop-months=24",
            "--cooldown-months=21",
        ],
    )

    assert result.exit_code == 0, result.output
    assert pyproject.read_text() == (BASIC_DATA / "pyproject.expected.toml").read_text()
    # No pyproject.toml was created or changed outside the given directory.
    assert sorted(p.name for p in tmp_path.iterdir()) == [path or "pyproject.toml"]


def test_cli_dry_run_other_directory(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that dry-run commands select the project with --project."""
    freezer.move_to("2026-01-01")
    pyproject = tmp_path / "sub" / "pyproject.toml"
    pyproject.parent.mkdir()
    shutil.copy(BASIC_DATA / "pyproject.toml", pyproject)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        main,
        ["--pyproject-file=sub/pyproject.toml", "--only-package=numpy", "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert (
        result.stdout.splitlines()[0] == "uv add --project=sub --frozen 'numpy>=1.26'"
    )


@pytest.mark.parametrize("no_lock", [False, True])
def test_cli_no_lock(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    no_lock: bool,  # ruff:ignore[FBT001]
) -> None:
    """Test that --no-lock keeps uv.lock from being checked or updated."""
    freezer.move_to("2026-01-01")
    shutil.copy(BASIC_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "uv.lock").touch()
    monkeypatch.chdir(tmp_path)
    commands: list[list[str]] = []

    def fake_run(
        command: list[str],
        **kwargs: typing.Any,  # ruff:ignore[ANN401,ARG001]
    ) -> subprocess.CompletedProcess[str]:
        if command[1:3] != ["workspace", "dir"]:
            commands.append(command[1:])
        return subprocess.CompletedProcess(command, 0, f"{tmp_path}\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    args = ["--only-package=numpy", "--dry-run"]

    result = CliRunner().invoke(main, [*args, "--no-lock"] if no_lock else args)

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == "uv add --frozen 'numpy>=1.26'"
    if no_lock:
        assert not commands
        assert "uv lock" not in lines
    else:
        assert commands == [["lock", "--check"]]
        assert lines[-1] == "uv lock"
        assert "uv.lock not updated (dry run)" in result.stderr


@pytest.mark.parametrize(
    ("failing", "exit_code"),
    [
        pytest.param(None, 0, id="nothing fails"),
        pytest.param("add", 1, id="uv add fails"),
        pytest.param("lock", 1, id="uv lock fails"),
    ],
)
def test_cli_exit_status(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    failing: str | None,
    exit_code: int,
) -> None:
    """Test that the exit status is 1 when a uv add or uv lock command fails."""
    freezer.move_to("2026-01-01")
    shutil.copy(BASIC_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "uv.lock").touch()
    monkeypatch.chdir(tmp_path)

    def fake_run(
        command: list[str],
        **kwargs: typing.Any,  # ruff:ignore[ANN401,ARG001]
    ) -> subprocess.CompletedProcess[str]:
        if command[1] == failing and "--check" not in command:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, f"{tmp_path}\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = CliRunner().invoke(main, ["--only-package=numpy"])

    assert result.exit_code == exit_code, result.output


def test_cli_pyproject_file_name(tmp_path: Path) -> None:
    """Test that a file not named pyproject.toml is rejected."""
    other = tmp_path / "other.toml"
    shutil.copy(BASIC_DATA / "pyproject.toml", other)
    result = CliRunner().invoke(main, [f"--pyproject-file={other}", "--dry-run"])
    assert result.exit_code == 1
    assert "can only change a file named pyproject.toml" in result.output


MARKERS_PYPROJECT = """\
[project]
name = "example"
dependencies = ["numpy>=1.22.4; python_version < '3.14'"]
"""


def test_cli_bump_markers(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that --bump-markers keeps the marker in the uv add command."""
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(MARKERS_PYPROJECT)
    monkeypatch.chdir(tmp_path)

    without_flag = CliRunner().invoke(main, ["--dry-run"])
    with_flag = CliRunner().invoke(main, ["--dry-run", "--bump-markers"])

    assert without_flag.exit_code == with_flag.exit_code == 0
    assert without_flag.stdout == ""
    assert with_flag.stdout == (
        "uv add --frozen 'numpy>=1.26; python_version < \"3.14\"'\n"
    )


WHEELS_DATA = Path(__file__).parent / "data" / "require_wheels_24_21"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param([], "uv add --frozen 'numpy>=2'\n", id="ignore"),
        pytest.param(
            ["--require-wheels"], "uv add --frozen 'numpy>=2.1'\n", id="require"
        ),
        pytest.param(
            ["--require-wheels", "--wheel-platform=linux-x86_64"],
            "uv add --frozen 'numpy>=2.1'\n",
            id="require on one platform",
        ),
    ],
)
def test_cli_wheels(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    args: list[str],
    expected: str,
) -> None:
    freezer.move_to("2026-06-15")
    shutil.copy(WHEELS_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", *args])
    assert result.exit_code == 0, result.output
    assert result.stdout == expected


def test_cli_wheel_platform_without_require_wheels(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    # --wheel-platform only changes the Wheels column, not the selection.
    freezer.move_to("2026-06-15")
    shutil.copy(WHEELS_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", "--wheel-platform=macos-arm64"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "uv add --frozen 'numpy>=2'\n"


def test_cli_no_core(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that --no-core leaves project.dependencies alone but updates extras."""
    freezer.move_to("2026-06-15")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "a"\ndependencies = ["numpy"]\n\n'
        '[project.optional-dependencies]\ntest = ["numpy"]\n'
    )
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", "--no-core"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "uv add --frozen --optional=test 'numpy>=2'\n"


def test_cli_rejects_verbosity_notset() -> None:
    """Test that NOTSET, which would defer to the parent logger's level, is rejected."""
    result = CliRunner().invoke(main, ["--verbosity=NOTSET"])
    assert result.exit_code == click.UsageError.exit_code
    assert "Invalid value for '--verbosity'" in result.output


def test_cli_free_threaded_needs_require_wheels() -> None:  # ruff:ignore[D103]
    result = CliRunner().invoke(
        main, [f"--pyproject-file={BASIC_DATA / 'pyproject.toml'}", "--free-threaded"]
    )
    assert result.exit_code == 1
    assert "--free-threaded needs --require-wheels" in result.output


def test_cli_wheels_need_requires_python(  # ruff:ignore[D103]
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "a"\ndependencies = ["numpy"]\n'
    )
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", "--require-wheels"])
    assert result.exit_code == 1
    assert "needs project.requires-python" in result.output


REQUIRES_PYTHON_DATA = Path(__file__).parent / "data" / "requires_python_12_6"


def test_cli_checks_requires_python(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that releases that don't support the project's lowest Python are skipped.

    Without the check, the new minimum would be ``numpy>=2.4.1``.
    """
    freezer.move_to("2026-12-15")
    shutil.copy(REQUIRES_PYTHON_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(
        main, ["--dry-run", "--drop-months=12", "--cooldown-months=6"]
    )
    assert result.exit_code == 0, result.output
    assert result.stdout == "uv add --frozen 'numpy>=2.2'\n"


def test_readme_usage_matches_help() -> None:
    """Test that the Usage section of README.md matches ``--help`` output."""
    readme = Path(__file__).parents[1] / "README.md"
    match = re.search(
        r"<!-- usage-start -->\s*```groff\n(.*?)```\s*<!-- usage-end -->",
        readme.read_text(encoding="utf-8"),
        flags=re.DOTALL,
    )
    assert match, "README.md has no block between usage-start and usage-end"

    result = CliRunner().invoke(main, ["--help"], prog_name="bump-minimum-dependencies")
    assert result.exit_code == 0

    assert match.group(1) == result.output, (
        "The Usage section of README.md is out of date. Replace the block "
        "between <!-- usage-start --> and <!-- usage-end --> with the output "
        "of `bump-minimum-dependencies --help`."
    )
