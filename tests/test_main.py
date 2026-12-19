"""Test the command line interface defined in main.py."""

import re
import shutil
import subprocess
import typing
from pathlib import Path

import click
import pytest
import requests
from _pytest.monkeypatch import MonkeyPatch
from click.testing import CliRunner

from bump_minimum_dependencies.exit_status import ExitStatus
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
            "--verbosity=info",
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
    assert result.exit_code == ExitStatus.INVALID_OPTIONS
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


@pytest.mark.parametrize("lock", [False, True])
def test_cli_lock(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    lock: bool,  # ruff:ignore[FBT001]
) -> None:
    """Test that uv.lock is checked and updated only with --lock."""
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

    result = CliRunner().invoke(main, [*args, "--lock"] if lock else args)

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == "uv add --frozen 'numpy>=1.26'"
    if lock:
        assert commands == [["lock", "--check"]]
        assert lines[-1] == "uv lock"
        assert "uv.lock not updated (dry run)" in result.stderr
    else:
        assert not commands
        assert "uv lock" not in lines


@pytest.mark.parametrize(
    ("failing", "exit_code"),
    [
        pytest.param(None, 0, id="nothing fails"),
        pytest.param("add", 4, id="uv add fails"),
        pytest.param("lock", 5, id="uv lock fails"),
    ],
)
def test_cli_exit_status(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    failing: str | None,
    exit_code: int,
) -> None:
    """Test that the exit status says which uv command failed."""
    freezer.move_to("2026-01-01")
    shutil.copy(BASIC_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "uv.lock").touch()
    monkeypatch.chdir(tmp_path)

    def fake_run(
        command: list[str],
        **kwargs: typing.Any,  # ruff:ignore[ANN401,ARG001]
    ) -> subprocess.CompletedProcess[str]:
        if command[1] == failing and "--check" not in command:
            return subprocess.CompletedProcess(command, 1, "", "error: failed")
        return subprocess.CompletedProcess(command, 0, f"{tmp_path}\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = CliRunner().invoke(main, ["--only-package=numpy", "--lock"])

    assert result.exit_code == exit_code, result.output


def test_cli_exit_status_nothing_to_update(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Test that the exit status is 0 when no requirement needs updating."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "a"\ndependencies = ["numpy>=2.2"]\n'
    )
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--today=2026-01-01"])
    assert result.exit_code == 0, result.output
    assert "No requirements need updating" in result.stderr


def _response(status_code: int) -> requests.Response:
    """Make a response whose body is not JSON."""
    response = requests.Response()
    response.status_code = status_code
    response._content = b"<html>"
    return response


@pytest.mark.parametrize(
    ("result_for_scipy", "exit_code"),
    [
        pytest.param(requests.ConnectionError(), 7, id="offline"),
        pytest.param(_response(503), 7, id="server error"),
        pytest.param(_response(200), 7, id="not JSON"),
        pytest.param(_response(404), 0, id="not on PyPI"),
        pytest.param(RuntimeError(), 1, id="unexpected error"),
    ],
)
def test_cli_exit_status_failed_request(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    result_for_scipy: requests.Response | Exception,
    exit_code: int,
) -> None:
    """Test the exit status when a request fails, and that others are still used."""
    recorded_get = requests.Session.get

    def get(
        self: requests.Session,
        url: str,
        **kwargs: typing.Any,  # ruff:ignore[ANN401]
    ) -> requests.Response:
        if "scipy" not in url:
            return recorded_get(self, url, **kwargs)
        if isinstance(result_for_scipy, Exception):
            raise result_for_scipy
        return result_for_scipy

    monkeypatch.setattr(requests.Session, "get", get)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "a"\ndependencies = ["numpy>=1.22", "scipy>=1.8"]\n'
    )
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", "--today=2026-01-01"])
    assert result.exit_code == exit_code, result.output
    assert result.stdout.startswith("uv add --frozen 'numpy>=")


def test_cli_pyproject_file_name(tmp_path: Path) -> None:
    """Test that a file not named pyproject.toml is rejected."""
    other = tmp_path / "other.toml"
    shutil.copy(BASIC_DATA / "pyproject.toml", other)
    result = CliRunner().invoke(main, [f"--pyproject-file={other}", "--dry-run"])
    assert result.exit_code == ExitStatus.INVALID_OPTIONS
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


def test_cli_rejects_upper_case_verbosity() -> None:
    """Test that the verbosity levels are accepted only in lower case."""
    result = CliRunner().invoke(main, ["--verbosity=INFO"])
    assert result.exit_code == click.UsageError.exit_code
    assert "Invalid value for '--verbosity'" in result.output


def test_cli_free_threaded_needs_require_wheels() -> None:  # ruff:ignore[D103]
    result = CliRunner().invoke(
        main, [f"--pyproject-file={BASIC_DATA / 'pyproject.toml'}", "--free-threaded"]
    )
    assert result.exit_code == ExitStatus.INVALID_OPTIONS
    assert "--free-threaded needs --require-wheels" in result.output


def test_cli_wheels_need_requires_python(  # ruff:ignore[D103]
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "a"\ndependencies = ["numpy"]\n'
    )
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", "--require-wheels"])
    assert result.exit_code == ExitStatus.INVALID_PYPROJECT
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


def _basic_with_table(tmp_path: Path, table: str) -> Path:
    """Copy the basic pyproject.toml into tmp_path, adding a tool table."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        (BASIC_DATA / "pyproject.toml").read_text()
        + "\n[tool.bump-minimum-dependencies]\n"
        + table
    )
    return pyproject


NUMPY_ONLY = 'only-package = ["numpy"]\nno-groups = true\nno-extras = true\n'


@pytest.mark.parametrize(
    ("table", "args", "expected"),
    [
        pytest.param("", [], "uv add --frozen 'numpy>=1.26'\n", id="no table settings"),
        pytest.param(
            "drop-months = 12\ncooldown-months = 6\n",
            [],
            "uv add --frozen 'numpy>=2.3'\n",
            id="months from table",
        ),
        pytest.param(
            "drop-months = 12\ncooldown-months = 6\n",
            ["--drop-months=24"],
            "uv add --frozen 'numpy>=2'\n",
            id="command line overrides table",
        ),
        pytest.param(
            "drop-months = 12\ncooldown-months = 6\n",
            ["--no-config", "--only-package=numpy", "--no-groups", "--no-extras"],
            "uv add --frozen 'numpy>=1.26'\n",
            id="no-config",
        ),
        pytest.param(
            "drop-months = 12\ncooldown-months = 6\n",
            [
                "--pyproject-file=pyproject.toml",
                "--no-config",
                "--only-package=numpy",
                "--no-groups",
                "--no-extras",
            ],
            "uv add --frozen 'numpy>=1.26'\n",
            id="no-config after pyproject-file",
        ),
        pytest.param(
            "",
            ["--only-package=requests"],
            "uv add --frozen 'requests>=2.31'\n",
            id="command line list replaces table list",
        ),
    ],
)
def test_cli_tool_table(  # ruff:ignore[PLR0913]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    table: str,
    args: list[str],
    expected: str,
) -> None:
    """Test that the tool table sets defaults for the command line options."""
    freezer.move_to("2026-01-01")
    _basic_with_table(tmp_path, NUMPY_ONLY + table)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", *args])
    assert result.exit_code == 0, result.output
    assert result.stdout == expected


def test_cli_tool_table_logs_settings(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the settings from the table are logged at INFO level."""
    freezer.move_to("2026-01-01")
    _basic_with_table(tmp_path, NUMPY_ONLY + 'verbosity = "info"\n')
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run"])
    assert result.exit_code == 0, result.output
    assert (
        "Settings from [tool.bump-minimum-dependencies] in pyproject.toml: "
        "only_package=['numpy'], no_groups=True, no_extras=True, verbosity='info'"
    ) in caplog.text


@pytest.mark.parametrize(
    ("table", "message"),
    [
        (
            "drop-mnths = 12\n",
            (
                "Error: [tool.bump-minimum-dependencies] in pyproject.toml: "
                "Unknown setting 'drop-mnths'. Did you mean 'drop-months'?"
            ),
        ),
        (
            "dry-run = true\n",
            "'dry-run' can only be given on the command line.",
        ),
        ("drop-months = 12\ndrop-months = 13\n", "Error: Cannot read pyproject.toml:"),
    ],
)
def test_cli_tool_table_errors(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    table: str,
    message: str,
) -> None:
    """Test that errors in the tool table are reported without a traceback."""
    _basic_with_table(tmp_path, table)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run"])
    assert result.exit_code == ExitStatus.INVALID_PYPROJECT
    assert message in result.stderr
    assert "Traceback" not in result.output


def test_cli_table_cooldown_exceeds_table_drop(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Test that invalid options from the table give the status for invalid options."""
    _basic_with_table(tmp_path, "drop-months = 12\ncooldown-months = 18\n")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run"])
    assert result.exit_code == ExitStatus.INVALID_OPTIONS
    assert result.stderr == (
        "Error: --cooldown-months=18.0 (from [tool.bump-minimum-dependencies]) "
        "cannot exceed --drop-months=12.0 "
        "(from [tool.bump-minimum-dependencies]).\n"
    )


@pytest.mark.parametrize("options", [[], ["--no-config"]])
@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"[project\n", id="invalid TOML"),
        pytest.param(b'[project]\nname = "\xff"\n', id="not UTF-8"),
    ],
)
def test_cli_unreadable_pyproject(
    tmp_path: Path, monkeypatch: MonkeyPatch, content: bytes, options: list[str]
) -> None:
    """Test that a file that is not valid TOML is reported without a traceback."""
    (tmp_path / "pyproject.toml").write_bytes(content)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", *options])
    assert result.exit_code == ExitStatus.INVALID_PYPROJECT
    assert result.stderr.startswith("Error: ")


def test_cli_cooldown_from_command_line_exceeds_table_drop(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Test that the error says which value came from the table."""
    _basic_with_table(tmp_path, "drop-months = 12\n")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", "--cooldown-months=18"])
    assert result.exit_code == ExitStatus.INVALID_OPTIONS
    assert (
        "Error: --cooldown-months=18.0 cannot exceed --drop-months=12.0 "
        "(from [tool.bump-minimum-dependencies])." in result.stderr
    )


def test_cli_tool_table_clamps_default_cooldown(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """Test that a drop period from the table shortens the default cooldown."""
    freezer.move_to("2026-01-01")
    _basic_with_table(tmp_path, NUMPY_ONLY + "drop-months = 12\n")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run"])
    assert result.exit_code == 0, result.output


CATEGORY_WINDOWS_TABLE = """\
only-package = ["numpy"]

[tool.bump-minimum-dependencies.groups]
drop-months = 12

[tool.bump-minimum-dependencies.extras.group]
drop-months = 6
cooldown-months = 3
"""


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param(
            [],
            "uv add --frozen 'numpy>=1.26'\n"
            "uv add --frozen --group=group 'numpy>=2.2'\n"
            "uv add --frozen --optional=group 'numpy>=2.3'\n",
            id="table",
        ),
        pytest.param(
            ["--drop-months=30"],
            "uv add --frozen 'numpy>=1.26'\n"
            "uv add --frozen --group=group 'numpy>=2.2'\n"
            "uv add --frozen --optional=group 'numpy>=2.3'\n",
            id="table wins over command line",
        ),
        pytest.param(
            ["--no-config", "--only-package=numpy"],
            "uv add --frozen 'numpy>=1.26'\n"
            "uv add --frozen --group=group 'numpy>=1.26'\n"
            "uv add --frozen --optional=group 'numpy>=1.26'\n",
            id="no-config",
        ),
    ],
)
def test_cli_category_windows(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    args: list[str],
    expected: str,
) -> None:
    """Test that groups and extras use the periods set for them in the table."""
    freezer.move_to("2026-01-01")
    _basic_with_table(tmp_path, CATEGORY_WINDOWS_TABLE)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run", *args])
    assert result.exit_code == 0, result.output
    assert result.stdout == expected
    if "--no-config" in args:
        assert "drop date" not in result.stderr
    else:
        stderr = " ".join(result.stderr.split())
        assert "group group: drop date 2024-12-31, cooldown date 2024-12-31" in stderr
        assert "extra group: drop date 2025-07-02, cooldown date 2025-10-01" in stderr


def test_cli_warns_when_table_overrides_command_line(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Test the warning when --drop-months or --cooldown-months does not
    apply to a category with its own period in the table.
    """
    freezer.move_to("2026-01-01")
    _basic_with_table(tmp_path, CATEGORY_WINDOWS_TABLE)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(
        main, ["--dry-run", "--drop-months=30", "--cooldown-months=21"]
    )
    assert result.exit_code == 0, result.output
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warnings == [
        (
            "--drop-months=30.0 does not apply to dependency group 'group', which "
            "uses drop-months=12 from [tool.bump-minimum-dependencies]."
        ),
        (
            "--drop-months=30.0 does not apply to optional dependencies category "
            "'group', which uses drop-months=6 from [tool.bump-minimum-dependencies]."
        ),
        (
            "--cooldown-months=21.0 does not apply to optional dependencies category "
            "'group', which uses cooldown-months=3 from "
            "[tool.bump-minimum-dependencies]."
        ),
    ]


def test_cli_category_window_error(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    """Test that an error in a category subtable is reported without a traceback."""
    _basic_with_table(
        tmp_path, "[tool.bump-minimum-dependencies.groups]\ndrop-mnths = 1\n"
    )
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(main, ["--dry-run"])
    assert result.exit_code == ExitStatus.INVALID_PYPROJECT
    assert result.stderr == (
        "Error: [tool.bump-minimum-dependencies] in pyproject.toml: Unknown "
        "setting 'drop-mnths' in groups. Did you mean 'drop-months'?\n"
    )


KITCHEN_SINK_DATA = Path(__file__).parent / "data" / "kitchen_sink_12_6"


def test_cli_kitchen_sink(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """
    Test the CLI on a pyproject.toml with many typical requirements and
    edge cases, configured by its [tool.bump-minimum-dependencies] table.

    The comments in ``kitchen_sink_12_6/pyproject.toml`` explain each
    expected result. The exit status is 6 because pytest-xdist has two
    entries in the "test" extra, which uv add cannot update.
    """
    freezer.move_to("2026-08-18")
    pyproject = tmp_path / "pyproject.toml"
    shutil.copy(KITCHEN_SINK_DATA / "pyproject.toml", pyproject)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, [])

    assert result.exit_code == ExitStatus.MULTIPLE_ENTRIES, result.output
    assert "pytest-xdist" in result.stderr
    assert (
        pyproject.read_text()
        == (KITCHEN_SINK_DATA / "pyproject.expected.toml").read_text()
    )
