"""Test the command line interface defined in main.py."""

import shutil
from pathlib import Path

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


def test_cli_undefined_group() -> None:
    """Test that the CLI reports an undefined dependency group."""
    pyproject = Path(__file__).parent / "data" / "simple_pyproject" / "pyproject.toml"
    result = CliRunner().invoke(
        main, [f"--pyproject-file={pyproject}", "--only-group=undefined", "--dry-run"]
    )
    assert result.exit_code == 1
    assert "undefined" in result.output
