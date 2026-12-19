"""Test bump.py."""

import datetime as dt
import difflib
import logging
import os
import shutil
import subprocess
import typing
from pathlib import Path

import pytest
import requests
from _pytest.mark import ParameterSet
from _pytest.monkeypatch import MonkeyPatch
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version
from rich.console import Console

from bump_minimum_dependencies import bump, utils
from bump_minimum_dependencies.config import Window
from bump_minimum_dependencies.inputs import Inputs
from bump_minimum_dependencies.logging import logger
from bump_minimum_dependencies.pypi import PyPIClient
from bump_minimum_dependencies.wheels import wheel_targets

DEFAULT_TEST_VERBOSITY = "DEBUG"


def pyproject_diff(actual: Path, expected: Path) -> str | None:
    """
    Compare an updated ``pyproject.toml`` with the expected one.

    Parameters
    ----------
    actual : Path
        The ``pyproject.toml`` after the run.
    expected : Path
        The expected ``pyproject.toml``.

    Returns
    -------
    str or None
        A unified diff from the expected to the actual file, or `None`
        if they match.
    """
    diff = "".join(
        difflib.unified_diff(
            expected.read_text().splitlines(keepends=True),
            actual.read_text().splitlines(keepends=True),
            fromfile=str(expected),
            tofile="actual",
        )
    )
    return diff or None


def case(
    subdir: str,
    date: str,
    note: str | None = None,
    **kwargs: typing.Any,  # ruff:ignore[ANN401]
) -> ParameterSet:
    """
    Make a case for `test_bumping_minimum_requirements`.

    Parameters
    ----------
    subdir : str
        The subdirectory of ``tests/data/`` that holds ``pyproject.toml``
        and ``pyproject.expected.toml``, which is also the test ID.
    date : str
        The date to freeze time at.
    note : str, optional
        Why the case gives its result, shown when the test fails.
    **kwargs
        Keyword arguments for `~bump_minimum_dependencies.inputs.Inputs`.
        ``verbosity`` defaults to ``DEFAULT_TEST_VERBOSITY``.

    Returns
    -------
    ParameterSet
        The case, with ``subdir`` as its ID.
    """
    kwargs.setdefault("verbosity", DEFAULT_TEST_VERBOSITY)
    return pytest.param(subdir, date, kwargs, note, id=subdir)


@pytest.mark.parametrize(
    ("subdir", "date", "kwargs", "note"),
    [
        case(
            "bump_markers_24_21",
            "2026-01-01",
            drop_months=24,
            cooldown_months=21,
            bump_markers=True,
        ),
        case("basic_24_21", "2026-01-01", drop_months=24, cooldown_months=21),
        case(
            "no_project_table_24_21",
            "2026-08-18",
            drop_months=24,
            cooldown_months=21,
            only_group=["group"],
        ),
        case(
            "no_unnecessary_normalization_24_12",
            "2026-01-01",
            drop_months=24,
            cooldown_months=12,
            no_groups=True,
        ),
        case("bump_certifi_12_6", "2026-08-17", drop_months=12, cooldown_months=6),
        case("from_astropy_12_6", "2026-08-17", drop_months=12, cooldown_months=6),
        case("from_astropy_24_12", "2026-08-18", drop_months=24, cooldown_months=12),
        case(
            "from_astropy_360_360", "2026-08-18", drop_months=360, cooldown_months=360
        ),
        case("from_scipy_12_6", "2026-08-18", drop_months=12, cooldown_months=6),
        case("from_pydantic_12_0", "2026-08-18", drop_months=12, cooldown_months=0),
        case(
            "from_pyright_12_0",
            "2026-08-18",
            drop_months=12,
            cooldown_months=0,
            no_groups=True,
            no_extras=True,
        ),
        case(
            "from_matplotlib_360_360",
            "2026-08-18",
            drop_months=360,
            cooldown_months=360,
            no_groups=True,
            no_extras=True,
        ),
        case("dry_run", "2026-08-18", dry_run=True),
        case(
            "require_wheels_24_21",
            "2026-06-15",
            note=(
                "numpy 2.0 is the oldest minor release in the window, but only "
                "numpy 2.1 and later have wheels for Python 3.13."
            ),
            require_wheels=True,
        ),
        case(
            "requires_python_12_6",
            "2026-12-15",
            note=(
                "Without checking Requires-Python, numpy 2.4.1 would be chosen, "
                "but it needs Python 3.11 and the project supports Python 3.10."
            ),
            drop_months=12,
            cooldown_months=6,
        ),
    ],
)
def test_bumping_minimum_requirements(  # ruff:ignore[D103,PLR0913,PLR0917]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    subdir: str,
    kwargs: dict[str, typing.Any],
    date: str,
    note: str | None,
) -> None:
    freezer.move_to(date)

    inputs = Inputs(**kwargs)

    data_dir: Path = Path(__file__).parent / "data" / subdir
    original_pyproject: Path = data_dir / "pyproject.toml"
    expected_pyproject: Path = data_dir / "pyproject.expected.toml"
    pyproject: Path = tmp_path / "pyproject.toml"

    shutil.copy(original_pyproject, pyproject)
    monkeypatch.chdir(tmp_path)

    bumper = bump.BumpMinimumDependencies(inputs=inputs)
    bumper.run()

    diff = pyproject_diff(pyproject, expected_pyproject)
    if diff and os.environ.get("UPDATE_EXPECTED") == "1":
        shutil.copy(pyproject, expected_pyproject)
    elif diff:
        reason = (
            f"pyproject.toml does not match the expected result:\n\n{diff}\n"
            f"If the new result is intended, run with UPDATE_EXPECTED=1 to save it."
        )
        pytest.fail(reason=f"{reason}\nNote: {note}" if note else reason)


@pytest.mark.parametrize(
    ("name", "drop_months", "cooldown_months", "expected"),
    [
        ("plasmapy", 24, 0, "2024.2"),
        ("plasmapy", 4, 0, "2025.10"),
        ("plasmapy", 4, 3, "2025.8"),
        ("plasmapy", 48, 0, "0.8.1"),
        ("plasmapy", 1, 0, "2025.10"),
        ("numpy", 24, 0, "2"),
        ("numpy", 24, 23, "1.26"),
        ("astropy", 24, 12, "6.1"),
        ("astropy", 24, 23, "6"),
        ("pyproject-fmt", 100, 100, "0.1"),
    ],
)
def test_bumping_single_package(  # ruff:ignore[D103]
    name: str,
    drop_months: int,
    cooldown_months: int,
    expected: str,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    inputs = Inputs(drop_months=drop_months, cooldown_months=cooldown_months)

    freezer.move_to("2026-01-01")
    package = bump.BumpSinglePackage(name=name, inputs=inputs)
    release = package.oldest_supported_release()
    assert str(release) == expected


@pytest.mark.parametrize(
    "kwargs",
    [
        {"skip_package": ["typing-extensions"]},
        {"skip_package": ["Typing.Extensions"]},
        {"only_package": ["numpy"]},
    ],
)
def test_package_names_normalized(  # ruff:ignore[D103]
    tmp_path: Path,
    kwargs: dict[str, typing.Any],
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "example"\ndependencies = ["Typing_Extensions>=4"]\n'
    )
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject, **kwargs))
    assert bumper.project_dependencies_to_update == set()
    requirements = bumper.pyproject.core_requirements
    assert bumper.get_new_requirements(requirements, bumper.inputs) == []


def test_project_name_normalized(tmp_path: Path) -> None:
    """Test that the project's own requirements are skipped, however spelled."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "foo.bar"\ndependencies = ["Foo_Bar[test]"]\n'
        '[dependency-groups]\ntest = ["foo-bar[test]"]\n'
    )
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject))
    assert bumper.project_dependencies_to_update == set()
    requirements = bumper.pyproject.dependency_groups["test"]
    assert bumper.get_new_requirements(requirements, bumper.inputs) == []


@pytest.mark.parametrize(
    "exception", [requests.ConnectionError, requests.Timeout, requests.TooManyRedirects]
)
def test_network_error_skips_package(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exception: type[requests.RequestException],
) -> None:
    """Test that a network error is logged as one warning, without a traceback."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "example"\ndependencies = ["numpy>=1"]\n')
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject))

    def get(self: requests.Session, url: str, **kwargs: typing.Any) -> None:  # ruff:ignore[ANN401,ARG001]
        raise exception(url)

    monkeypatch.setattr(requests.Session, "get", get)

    with caplog.at_level(logging.DEBUG, logger=logger.name):
        assert bumper.plan() == []

    problems = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert [r.getMessage() for r in problems] == [
        (
            "[numpy] Cannot update `numpy>=1` in the project dependencies: "
            f"Cannot reach PyPI ({exception.__name__}). Skipping."
        )
    ]
    assert problems[0].exc_info is None


DROP_DATE = dt.date(2024, 1, 1)
COOLDOWN_DATE = dt.date(2025, 1, 1)


@pytest.mark.parametrize(
    ("releases", "expected"),
    [
        pytest.param(
            {
                "1.0": "2022-06-01",
                "1.1": "2023-06-01",
                "1.2": "2024-06-01",
                "1.3": "2025-06-01",
            },
            "1.2",
            id="oldest minor between drop and cooldown",
        ),
        pytest.param(
            {"1.0": "2022-06-01", "1.1": "2023-06-01", "1.2": "2025-06-01"},
            "1.1",
            id="newest minor before drop date",
        ),
        pytest.param(
            {"1.0.1": "2025-02-01", "1.0.2": "2025-03-01", "1.1": "2025-06-01"},
            "1.0.1",
            id="all releases after cooldown date",
        ),
        pytest.param(
            {"0.3.0": "2022-06-01", "0.3.5": "2023-12-01", "0.4.0": "2025-06-01"},
            "0.3.5",
            id="pre-1.0 micro bump",
        ),
        pytest.param(
            {"1.3.0": "2022-06-01", "1.3.5": "2023-12-01", "1.4.0": "2025-06-01"},
            "1.3.0",
            id="post-1.0 keeps micro",
        ),
        pytest.param(
            {"1.3.0": "2022-06-01", "1.3.25": "2023-12-01", "1.4.0": "2025-06-01"},
            "1.3.25",
            id="many micro releases",
        ),
        pytest.param(
            {"1!0.1.0": "2022-06-01", "1!0.1.3": "2023-12-01", "1!0.2": "2025-06-01"},
            "1!0.1.0",
            id="epoch keeps micro",
        ),
        pytest.param(
            {"1.0.post1": "2022-06-01", "1.1": "2023-06-01"},
            "1.1",
            id="minor starting with post release skipped",
        ),
        pytest.param(
            {"1.0": "2022-06-01", "1.1": "2024-01-01"},
            "1.1",
            id="release on drop date is kept",
        ),
        pytest.param(
            {"1.0": "2023-06-01", "1.1": "2025-01-01"},
            "1.0",
            id="release on cooldown date is in cooldown",
        ),
        pytest.param(
            {
                "4.9.0": "2023-01-01",
                "4.10.0.82": "2024-06-01",
                "4.10.0.84": "2024-07-01",
                "4.11.0.86": "2024-08-01",
            },
            "4.10.0.82",
            id="first release of a minor series has four parts",
        ),
    ],
)
def test_select_minimum_version(releases: dict[str, str], expected: str) -> None:  # ruff:ignore[D103]
    parsed = {Version(v): dt.date.fromisoformat(d) for v, d in releases.items()}
    result = bump.select_minimum_version(
        parsed,
        drop_date=DROP_DATE,
        cooldown_date=COOLDOWN_DATE,
    )
    assert result == Version(expected)


def test_select_minimum_version_no_releases() -> None:  # ruff:ignore[D103]
    with pytest.raises(bump.NoReleasesError):
        bump.select_minimum_version(
            {}, drop_date=DROP_DATE, cooldown_date=COOLDOWN_DATE
        )


class _PageClient(PyPIClient):
    """A client that returns a fixed project page."""

    def __init__(self, filenames: dict[str, bool]) -> None:
        super().__init__()
        self.filenames = filenames

    def get_project(self, name: str) -> dict[str, typing.Any]:
        """Return a page with the given files, mapped to whether they are yanked."""
        return {
            "name": name,
            "files": [
                {
                    "filename": filename,
                    "upload-time": "2024-01-01T00:00:00Z",
                    "yanked": yanked,
                }
                for filename, yanked in self.filenames.items()
            ],
        }


@pytest.mark.parametrize(
    ("filenames", "expected"),
    [
        pytest.param({}, "PyPI lists no releases of this package.", id="no files"),
        pytest.param(
            {"a-0.64b0.tar.gz": False, "a-0.65b0.tar.gz": False},
            "PyPI lists only prereleases and yanked releases, which are not "
            "considered (prereleases: 2, newest 0.65b0).",
            id="prereleases",
        ),
        pytest.param(
            {"a-1.0rc1.tar.gz": False, "a-1.0.tar.gz": True},
            "PyPI lists only prereleases and yanked releases, which are not "
            "considered (prereleases: 1, newest 1.0rc1; yanked: 1, newest 1.0).",
            id="prereleases and yanked",
        ),
        pytest.param(
            {"a-1.0.post1.tar.gz": False, "a-1.0.post2.tar.gz": False},
            "No minor series could be identified from the 2 releases "
            "(newest 1.0.post2).",
            id="only post releases",
        ),
    ],
)
def test_no_releases_reason(  # ruff:ignore[D103]
    filenames: dict[str, bool], expected: str
) -> None:
    client = _PageClient(filenames)
    with pytest.raises(bump.NoReleasesError) as exc_info:
        bump.BumpSinglePackage("a", Inputs(), client=client).oldest_supported_release()
    assert str(exc_info.value) == expected


def test_no_releases_warning(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "b"\ndependencies = ["a>=0.64b0"]\n'
    )
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(Inputs())
    bumper.client = _PageClient({"a-0.65b0.tar.gz": False})
    with caplog.at_level(logging.WARNING, logger=logger.name):
        assert bumper.plan() == []
    assert caplog.messages == [
        (
            "[a] Cannot update `a>=0.64b0` in the project dependencies: PyPI "
            "lists only prereleases and yanked releases, which are not "
            "considered (prereleases: 1, newest 0.65b0). Skipping."
        )
    ]


def test_invalid_requirement_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Test that requirements that cannot be parsed are reported once each,
    and only in the categories to update.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "b"\ndependencies = ["numpy>>1"]\n'
        'optional-dependencies.x = ["numpy=2"]\n'
        "[dependency-groups]\n"
        'skipped = ["numpy>>3"]\n'
        'test = ["numpy>>4", {include-group = "skipped"}]\n'
    )
    with caplog.at_level(logging.WARNING, logger=logger.name):
        bumper = bump.BumpMinimumDependencies(
            Inputs(pyproject_file=pyproject, skip_group=["skipped"])
        )
        assert bumper.plan() == []
    assert caplog.messages == [
        "Cannot parse the requirement `numpy>>1` in the project dependencies. Skipping.",
        "Cannot parse the requirement `numpy>>4` in the dependency group 'test'. Skipping.",
        (
            "Cannot parse the requirement `numpy=2` in the optional dependencies "
            "category 'x'. Skipping."
        ),
    ]


def test_multiple_exclusions_warning(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Test that the warning for a requirement whose exclusions cannot be
    combined with the new lower bound names the requirement, its
    category, and the new lower bound, which differ between entries of
    the same package.
    """
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "b"\ndependencies = []\n'
        'optional-dependencies.x = ["a>=0.4,!=0.4.3,!=0.4.4"]\n'
        '[dependency-groups]\ntest = ["a>=0.4,!=0.4.3,!=0.4.4,<0.6"]\n'
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        bump.BumpSinglePackage, "oldest_supported_release", lambda _: "0.4.2"
    )
    bumper = bump.BumpMinimumDependencies(Inputs())
    bumper.client = _PageClient({"a-0.4.2.tar.gz": False})
    with caplog.at_level(logging.WARNING, logger=logger.name):
        assert bumper.plan() == []
    reason = (
        "Combining it with the new lower bound `>=0.4.2` would need more than "
        "one != exclusion, which this tool cannot write; raise the lower "
        "bound by hand if needed. Skipping."
    )
    assert caplog.messages == [
        (
            "[a] Cannot update `a!=0.4.3,!=0.4.4,<0.6,>=0.4` in the dependency "
            f"group 'test': {reason}"
        ),
        (
            "[a] Cannot update `a!=0.4.3,!=0.4.4,>=0.4` in the optional "
            f"dependencies category 'x': {reason}"
        ),
    ]


WHEEL_RELEASES = {
    # 1.0 is before the drop date
    "1.0.0": "2023-01-01",
    "1.0.1": "2023-02-01",
    # 1.1 is the oldest minor release in the window
    "1.1.0": "2024-02-01",
    "1.1.1": "2024-03-01",
    "1.1.2": "2024-04-01",
    "1.1.3": "2025-02-01",  # in the cooldown period
    "1.2.0": "2024-06-01",
    "1.3.0": "2025-03-01",  # in the cooldown period
}


@pytest.mark.parametrize(
    ("with_wheels", "expected"),
    [
        pytest.param(None, "1.1.0", id="wheels not checked"),
        pytest.param({"1.1.0"}, "1.1.0", id="has wheels"),
        pytest.param({"1.1.2", "1.2.0"}, "1.1.2", id="first micro"),
        pytest.param({"1.2.0"}, "1.2.0", id="next minor"),
        pytest.param({"1.0.1"}, "1.0.1", id="newest before drop date"),
        pytest.param(
            {"1.3.0"}, "1.3.0", id="only release with wheels in cooldown period"
        ),
        pytest.param(set(), "1.1.0", id="no wheels"),
    ],
)
def test_select_minimum_version_wheels(  # ruff:ignore[D103]
    with_wheels: set[str] | None,
    expected: str,
) -> None:
    releases = {Version(v): dt.date.fromisoformat(d) for v, d in WHEEL_RELEASES.items()}
    result = bump.select_minimum_version(
        releases,
        drop_date=DROP_DATE,
        cooldown_date=COOLDOWN_DATE,
        missing_wheels=(
            None
            if with_wheels is None
            else lambda version: [] if str(version) in with_wheels else ["x"]
        ),
    )
    assert result == Version(expected)


@pytest.mark.parametrize(
    ("missing", "default", "expected"),
    [
        pytest.param(
            {"1.1.2": ["windows"], "1.1.3": ["windows"], "1.2.0": ["windows"]},
            ["linux", "windows"],
            "1.1.2",
            id="no release has wheels for one target",
        ),
        pytest.param(
            {"1.1.0": ["linux"]},
            ["windows"],
            "1.1.0",
            id="no release has wheels for all targets",
        ),
    ],
)
def test_select_minimum_version_wheels_by_target(  # ruff:ignore[D103]
    missing: dict[str, list[str]],
    default: list[str],
    expected: str,
) -> None:
    # Releases not in ``missing`` lack wheels for the targets in ``default``.
    releases = {Version(v): dt.date.fromisoformat(d) for v, d in WHEEL_RELEASES.items()}
    result = bump.select_minimum_version(
        releases,
        drop_date=DROP_DATE,
        cooldown_date=COOLDOWN_DATE,
        missing_wheels=lambda version: missing.get(str(version), default),
    )
    assert result == Version(expected)


@pytest.mark.parametrize(
    ("releases", "with_wheels", "expected", "warned"),
    [
        pytest.param(WHEEL_RELEASES, {"1.2.0"}, "1.2.0", False, id="before cooldown"),
        pytest.param(WHEEL_RELEASES, {"1.3.0"}, "1.3.0", True, id="next minor"),
        pytest.param(WHEEL_RELEASES, {"1.1.3"}, "1.1.3", True, id="micro"),
        pytest.param(
            {"2.0.0": "2025-02-01", "2.1.0": "2025-03-01"},
            {"2.1.0"},
            "2.1.0",
            False,
            id="every release in cooldown period",
        ),
    ],
)
def test_select_minimum_version_warns_about_cooldown(  # ruff:ignore[D103]
    caplog: pytest.LogCaptureFixture,
    releases: dict[str, str],
    with_wheels: set[str],
    expected: str,
    warned: bool,  # ruff:ignore[FBT001]
) -> None:
    # Wheels push the selection into the cooldown period only when the
    # selection by date alone was before it.
    with caplog.at_level(logging.WARNING, logger=logger.name):
        result = bump.select_minimum_version(
            {Version(v): dt.date.fromisoformat(d) for v, d in releases.items()},
            drop_date=DROP_DATE,
            cooldown_date=COOLDOWN_DATE,
            prefix="[a]",
            missing_wheels=lambda v: [] if str(v) in with_wheels else ["x"],
        )
    assert result == Version(expected)
    warning = (
        f"[a] Selecting {expected} ({releases[expected]}), which is in the "
        f"cooldown period that starts on 2025-01-01, since no earlier release "
        f"has wheels for all wheel targets."
    )
    assert [r.message for r in caplog.records] == ([warning] if warned else [])


def test_select_minimum_version_names_missing_wheels(  # ruff:ignore[D103]
    caplog: pytest.LogCaptureFixture,
) -> None:
    def missing_wheels(version: Version) -> list[str]:
        if version == Version("1.2.0"):
            return []
        return ["CPython 3.13 on linux-x86_64", "CPython 3.13 on macos-arm64"]

    releases = {Version(v): dt.date.fromisoformat(d) for v, d in WHEEL_RELEASES.items()}
    with caplog.at_level(logging.INFO, logger=logger.name):
        result = bump.select_minimum_version(
            releases,
            drop_date=DROP_DATE,
            cooldown_date=COOLDOWN_DATE,
            prefix="[a]",
            missing_wheels=missing_wheels,
        )
    assert result == Version("1.2.0")
    assert (
        "[a] Skipping 1.1.0, which has no wheels for CPython 3.13 on "
        "linux-x86_64, CPython 3.13 on macos-arm64."
    ) in caplog.text
    # The selection made without checking for wheels is not logged.
    assert "New minimum version: 1.1.0" not in caplog.text
    assert "New minimum version: 1.2.0" in caplog.text
    assert not logger.disabled


def test_has_wheels_needs_targets() -> None:  # ruff:ignore[D103]
    package = bump.BumpSinglePackage("numpy", inputs=Inputs(require_wheels=True))
    with pytest.raises(ValueError, match="wheel_targets is required"):
        package.has_wheels(Version("2.1.0"))


def test_wheels_need_requires_python(tmp_path: Path) -> None:  # ruff:ignore[D103]
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "a"\ndependencies = ["numpy"]\n')
    with pytest.raises(ValueError, match=r"needs project\.requires-python"):
        bump.BumpMinimumDependencies(
            Inputs(pyproject_file=pyproject, require_wheels=True)
        )


def test_wheel_targets_from_inputs(tmp_path: Path) -> None:  # ruff:ignore[D103]
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "a"\nrequires-python = ">=3.12"\n')
    bumper = bump.BumpMinimumDependencies(
        Inputs(
            pyproject_file=pyproject,
            require_wheels=True,
            wheel_platform=["linux-aarch64"],
        )
    )
    assert [str(target) for target in bumper.wheel_targets or []] == [
        "CPython 3.12 on linux-aarch64"
    ]
    assert (
        bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject)).wheel_targets
        is None
    )


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        (">=3.12", ["CPython 3.12 on linux-aarch64", "CPython 3.13t on linux-aarch64"]),
        (">=3.14", ["CPython 3.14 on linux-aarch64", "CPython 3.14t on linux-aarch64"]),
    ],
)
def test_free_threaded_wheel_targets_from_inputs(  # ruff:ignore[D103]
    tmp_path: Path, requires_python: str, expected: list[str]
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        f'[project]\nname = "a"\nrequires-python = "{requires_python}"\n'
    )
    bumper = bump.BumpMinimumDependencies(
        Inputs(
            pyproject_file=pyproject,
            require_wheels=True,
            wheel_platform=["linux-aarch64"],
            free_threaded=True,
        )
    )
    assert [str(target) for target in bumper.wheel_targets or []] == expected


@pytest.mark.parametrize(("free_threaded", "expected"), [(False, "1.1"), (True, "1.2")])
def test_require_free_threaded_wheels(  # ruff:ignore[D103]
    freezer,  # ruff:ignore[ANN001]
    free_threaded: bool,  # ruff:ignore[FBT001]
    expected: str,
) -> None:
    # 1.1 is the oldest minor release in the window, but only 1.2 has
    # wheels for the free-threaded build.
    freezer.move_to("2026-01-01")
    client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1-cp313-cp313-win_amd64.whl", None)],
            "1.2": [
                ("a-1.2-cp313-cp313-win_amd64.whl", None),
                ("a-1.2-cp313-cp313t-win_amd64.whl", None),
            ],
        },
        dates={"1.0": "2023-06-01", "1.1": "2024-02-01", "1.2": "2025-01-01"},
    )
    package = bump.BumpSinglePackage(
        "a",
        Inputs(require_wheels=True),
        client=client,
        wheel_targets=wheel_targets(
            ">=3.13", ["windows-amd64"], free_threaded=free_threaded
        ),
    )
    assert package.oldest_supported_release() == expected


def test_free_threaded_needs_free_threaded_python(tmp_path: Path) -> None:  # ruff:ignore[D103]
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "a"\nrequires-python = ">=3.11,<3.13"\n')
    with pytest.raises(ValueError, match="no version of Python with a free-threaded"):
        bump.BumpMinimumDependencies(
            Inputs(pyproject_file=pyproject, require_wheels=True, free_threaded=True)
        )


@pytest.mark.parametrize(
    ("original", "new", "expected"),
    [
        pytest.param("", ">=1.26", ">=1.26", id="no original specifier"),
        pytest.param(">=1.22.4", ">=1.26", ">=1.26", id="raise lower bound"),
        pytest.param(">=2.4", ">=1.26", ">=2.4", id="original already newer"),
        pytest.param(">0.1", ">=1.9", ">=1.9", id="exclusive lower bound"),
        pytest.param(">=1,<9", ">=7.3", ">=7.3,<9", id="keep upper bound"),
        pytest.param("<2", ">=1", ">=1,<2", id="add lower bound to upper bound"),
        pytest.param("<2", ">=2", "<2", id="upper bound excludes new minimum"),
        pytest.param("~=1.20", ">=1.26", "~=1.26", id="compatible release"),
        pytest.param(
            "~=1.20", ">=1.26.3", ">=1.26.3,<2", id="compatible release with micro"
        ),
        pytest.param("~=1.20", ">=2", "~=1.20", id="compatible release excludes"),
        pytest.param("~=1.0.0", ">=1.3.7", "~=1.0.0", id="compatible micro excludes"),
        pytest.param("==2.*", ">=2.1", "~=2.1", id="prefix match"),
        pytest.param("==1.*", ">=2", "==1.*", id="prefix match excludes"),
        pytest.param("==0.2.2", ">=0.3", "==0.2.2", id="pin excludes"),
        pytest.param("==1.1.0", ">=1", "==1.1.0", id="pin includes"),
        pytest.param("!=0.19,<2", ">=0.20.1", ">=0.20.1,<2", id="drop old exclusion"),
        pytest.param(
            "!=2024.3", ">=2024.1", ">=2024.1,!=2024.3", id="keep new exclusion"
        ),
        pytest.param("!=1.2.*", ">=1.3", ">=1.3", id="drop old prefix exclusion"),
        pytest.param("!=1.2.*", ">=1", ">=1,!=1.2.*", id="keep prefix exclusion"),
        pytest.param(
            ">=13.0.0,<13.1.0", ">=11.1", "<13.1.0,>=13.0.0", id="equivalent kept"
        ),
        pytest.param(
            ">=7.2.3,!=8.0.0,!=8.0.1",
            ">=7",
            "!=8.0.0,!=8.0.1,>=7.2.3",
            id="exclusions kept when original already newer",
        ),
        pytest.param(
            "~=4.11.0.80", ">=4.11.0.86", "~=4.11.0.86", id="four-part compatible"
        ),
        pytest.param(
            "~=4.5.5.64",
            ">=4.11.0.86",
            "~=4.5.5.64",
            id="four-part compatible excludes",
        ),
        pytest.param(
            ">=4.5,<=4.11.0.86", ">=4.11.0.86", "==4.11.0.86", id="four-part pin"
        ),
        pytest.param(
            ">=4.10.0.0", ">=4.11.0.0", ">=4.11", id="four-part trailing zeros"
        ),
        pytest.param(
            ">=4.5,!=4.11.0.88",
            ">=4.11.0.86",
            ">=4.11.0.86,!=4.11.0.88",
            id="four-part exclusion kept",
        ),
        pytest.param(">=6.2", ">=6.2.0.1", ">=6.2.0.1", id="four-part lower bound"),
        pytest.param(
            ">=6.2.0.1", ">=6.2", ">=6.2.0.1", id="four-part original already newer"
        ),
    ],
)
def test_combine_requirements(original: str, new: str, expected: str) -> None:  # ruff:ignore[D103]
    result = bump.combine_requirements(SpecifierSet(original), new)
    assert result == expected


def test_combine_requirements_multiple_exclusions() -> None:
    """Test that dep_logic's ``||`` output for several ``!=`` is rejected."""
    with pytest.raises(bump.BrokenSpecifierError):
        bump.combine_requirements(SpecifierSet(">=0.4,!=0.4.3,!=0.4.4"), ">=0.4.2")


@pytest.mark.parametrize(
    ("original", "new", "logged"),
    [
        pytest.param("~=1.20", ">=2", True, id="incompatible"),
        pytest.param(">=1.20", ">=2", False, id="compatible"),
        pytest.param(">=2.4", ">=2", False, id="original already newer"),
    ],
)
def test_combine_requirements_logs_incompatible(
    caplog: pytest.LogCaptureFixture, original: str, new: str, *, logged: bool
) -> None:
    """Test that keeping a requirement that excludes the new bound is logged."""
    with caplog.at_level(logging.INFO, logger=logger.name):
        bump.combine_requirements(SpecifierSet(original), new, prefix="[numpy]")
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    expected = f"[numpy] Keeping {original}, which excludes the new lower bound {new}."
    assert (expected in messages) is logged


@pytest.mark.parametrize(
    ("new_requirement", "old_requirements", "expected"),
    [
        pytest.param("numpy>=1.26.0", ["NumPy>=1.26"], True, id="case and .0"),
        pytest.param("numpy<2,>=1", ["numpy>=1,<2"], True, id="specifier order"),
        pytest.param(
            "dask[dataframe]>=2025.9",
            ["dask[dataframe]>=2025.9.0"],
            True,
            id="extras",
        ),
        pytest.param("numpy>=1.27", ["numpy>=1.26"], False, id="new lower bound"),
        pytest.param(
            "dask>=2025.9", ["dask[dataframe]>=2025.9"], False, id="different extras"
        ),
        pytest.param("numpy>=1.26", ["scipy>=1.26"], False, id="different package"),
    ],
)
def test_requirement_already_included(  # ruff:ignore[D103]
    new_requirement: str,
    old_requirements: list[str],
    *,
    expected: bool,
) -> None:
    result = bump.requirement_already_included(
        new_requirement=new_requirement,
        old_requirements=[Requirement(r) for r in old_requirements],
    )
    assert result is expected


SIMPLE_PYPROJECT = (
    Path(__file__).parent / "data" / "simple_pyproject" / "pyproject.toml"
)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"only_group": ["undefined"]},
        {"only_extra": ["undefined"]},
        {"only_group": ["group"], "skip_group": ["group"]},
        {"only_extra": ["optional"], "skip_extra": ["optional"]},
        {"only_group": ["GROUP"], "skip_group": ["group"]},
        {"only_extra": ["Optional"], "skip_extra": ["optional"]},
    ],
)
def test_invalid_selection(kwargs: dict[str, typing.Any]) -> None:  # ruff:ignore[D103]
    inputs = Inputs(pyproject_file=SIMPLE_PYPROJECT, **kwargs)
    with pytest.raises(bump.InvalidSelectionError):
        bump.BumpMinimumDependencies(inputs)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"only_group": ["docs"]}, "dependency groups are not defined: docs"),
        ({"only_extra": ["test"]}, "extras are not defined: test"),
    ],
)
def test_only_category_not_defined(  # ruff:ignore[D103]
    tmp_path: Path,
    kwargs: dict[str, typing.Any],
    match: str,
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "example"\ndependencies = []\n')
    with pytest.raises(bump.InvalidSelectionError, match=match):
        bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject, **kwargs))


def test_no_groups_or_extras(tmp_path: Path) -> None:
    """Test that a project without groups or extras needs no options."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "example"\ndependencies = []\n')
    bumper = bump.BumpMinimumDependencies(
        Inputs(pyproject_file=pyproject, skip_group=["docs"], skip_extra=["test"])
    )
    assert bumper.categories_to_update == [bump.Category()]


def test_dynamic_dependencies(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that dynamic project dependencies are reported."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "example"\ndynamic = ["dependencies"]\n')
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject))

    with caplog.at_level(logging.INFO, logger=logger.name):
        assert bumper.plan() == []

    assert any("listed in project.dynamic" in m for m in caplog.messages)


def test_missing_pyproject(tmp_path: Path) -> None:  # ruff:ignore[D103]
    inputs = Inputs(pyproject_file=tmp_path / "pyproject.toml")
    with pytest.raises(FileNotFoundError, match="Cannot load"):
        bump.BumpMinimumDependencies(inputs)


def test_inputs_not_mutated() -> None:  # ruff:ignore[D103]
    inputs = Inputs(pyproject_file=SIMPLE_PYPROJECT)
    bump.BumpMinimumDependencies(inputs)
    assert inputs.packages_to_skip == set()


BASIC_DATA = Path(__file__).parent / "data" / "basic_24_21"


@pytest.fixture
def basic_bumper(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> bump.BumpMinimumDependencies:
    """Make a bumper for a copy of the basic_24_21 test case."""
    freezer.move_to("2026-01-01")
    shutil.copy(BASIC_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    monkeypatch.chdir(tmp_path)
    return bump.BumpMinimumDependencies(Inputs(drop_months=24, cooldown_months=21))


@pytest.fixture
def locking_bumper(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
) -> bump.BumpMinimumDependencies:
    """Make a bumper like ``basic_bumper`` that also updates uv.lock."""
    freezer.move_to("2026-01-01")
    shutil.copy(BASIC_DATA / "pyproject.toml", tmp_path / "pyproject.toml")
    monkeypatch.chdir(tmp_path)
    return bump.BumpMinimumDependencies(
        Inputs(drop_months=24, cooldown_months=21, lock=True)
    )


def test_plan(basic_bumper: bump.BumpMinimumDependencies) -> None:
    """Test that planning does not change pyproject.toml."""
    plan = basic_bumper.plan()

    assert (
        Path("pyproject.toml").read_text()
        == (BASIC_DATA / "pyproject.toml").read_text()
    )
    assert len(plan) == 10  # ruff:ignore[PLR2004]
    # numpy 1.26.0 has no wheels for Python 3.13, the project's lowest.
    no_wheels = ("linux-x86_64", "macos-arm64", "windows-amd64")
    assert plan[-2:] == [
        bump.PlannedBump(
            Requirement("numpy>=1.22.4"),
            "numpy>=1.26",
            bump.Category("group", "group"),
            missing_wheels=no_wheels,
            wheel_platforms=no_wheels,
        ),
        bump.PlannedBump(
            Requirement("numpy>=1.22.4"),
            "numpy>=1.26",
            bump.Category("extra", "group"),
            missing_wheels=no_wheels,
            wheel_platforms=no_wheels,
        ),
    ]
    assert {planned.category.label for planned in plan} == {
        "project",
        "group group",
        "extra group",
    }


UV_ERROR = "Cannot perform ambiguous update; found multiple entries for `sunpy`"


def test_apply_reports_failures(
    basic_bumper: bump.BumpMinimumDependencies,
    monkeypatch: MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a failed uv command is reported and the rest still run."""
    commands: list[list[str]] = []

    def fake_run(
        command: list[str],
        **kwargs: typing.Any,  # ruff:ignore[ANN401,ARG001]
    ) -> subprocess.CompletedProcess[str]:
        if command[1] == "add":
            commands.append(command)
        if command[-1].startswith("sunpy"):
            return subprocess.CompletedProcess(
                command, 2, "", f"Using CPython 3.14\nerror: {UV_ERROR}:\n  - detail\n"
            )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with caplog.at_level(logging.WARNING, logger=logger.name):
        report = basic_bumper.run()

    assert len(commands) == len(report.planned) == 10  # ruff:ignore[PLR2004]
    assert [planned.new_requirement for planned in report.failed] == ["sunpy>=5.1"]
    assert list(report.failure_reasons.values()) == [UV_ERROR]

    # uv's whole error message is logged, without a Python traceback.
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is None
    assert "exit status 2" in errors[0].message
    assert f"error: {UV_ERROR}:\n  - detail" in errors[0].message

    console = Console(record=True, width=120)
    console.print(report.table())
    text = console.export_text()
    assert "failed (1)" in text
    assert f"(1) sunpy: {UV_ERROR}" in text
    assert "updated" in text
    assert ">=1.22.4" in text
    assert ">=1.26" in text


def test_apply_uv_not_found(
    basic_bumper: bump.BumpMinimumDependencies,
    monkeypatch: MonkeyPatch,
) -> None:
    """Test that a missing uv executable is reported as failed updates."""

    def fake_run(command: list[str], **kwargs: typing.Any) -> None:  # ruff:ignore[ANN401,ARG001]
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(subprocess, "run", fake_run)

    report = basic_bumper.run()

    assert report.failed == report.planned
    assert len(report.planned) == 10  # ruff:ignore[PLR2004]
    assert all(
        reason.startswith("uv executable not found")
        for reason in report.failure_reasons.values()
    )


class FakeUv:
    """
    Record uv commands instead of running them.

    Parameters
    ----------
    lock_is_current : bool, optional
        Whether ``uv lock --check`` succeeds.

    lock_fails : bool, optional
        Whether ``uv lock`` fails.

    add_fails : bool, optional
        Whether every ``uv add`` fails.

    workspace_dir : str, optional
        What ``uv workspace dir`` prints. When empty, it fails, so the
        lockfile next to ``pyproject.toml`` is used. Its commands are
        not recorded in `commands`, because they change nothing.
    """

    def __init__(
        self,
        *,
        lock_is_current: bool = True,
        lock_fails: bool = False,
        add_fails: bool = False,
        workspace_dir: str = "",
    ) -> None:
        self.commands: list[list[str]] = []
        self.workspace_dir = workspace_dir
        self.lock_is_current = lock_is_current
        self.lock_fails = lock_fails
        self.add_fails = add_fails

    def __call__(
        self,
        command: list[str],
        **kwargs: typing.Any,  # ruff:ignore[ANN401,ARG002]
    ) -> subprocess.CompletedProcess[str]:
        """Record a command, failing as configured."""
        args = command[1:]
        if args[:2] == ["workspace", "dir"]:
            returncode = 0 if self.workspace_dir else 2
            return subprocess.CompletedProcess(
                command, returncode, self.workspace_dir, ""
            )
        self.commands.append(["uv", *args])
        returncode = 0
        if args[0] == "lock" and "--check" in args:
            returncode = 0 if self.lock_is_current else 1
        elif (args[0] == "lock" and self.lock_fails) or (
            args[0] == "add" and self.add_fails
        ):
            return subprocess.CompletedProcess(
                command, 2, "", f"error: uv {args[0]} failed\n"
            )
        return subprocess.CompletedProcess(command, returncode, "", "")

    @property
    def lock_commands(self) -> list[list[str]]:
        """The ``uv lock`` commands run, with or without ``--check``."""
        return [c for c in self.commands if c[1] == "lock"]


@pytest.fixture
def fake_uv(monkeypatch: MonkeyPatch) -> FakeUv:
    """Record uv commands instead of running them."""
    fake = FakeUv()
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


def test_apply_updates_current_lockfile(
    locking_bumper: bump.BumpMinimumDependencies, fake_uv: FakeUv
) -> None:
    """Test that an up-to-date uv.lock is checked first and updated last."""
    Path("uv.lock").touch()

    report = locking_bumper.run()

    assert fake_uv.commands[0] == ["uv", "lock", "--check"]
    assert fake_uv.commands[-1] == ["uv", "lock"]
    assert len(fake_uv.commands) == len(report.planned) + 2
    assert all(c[1] == "add" for c in fake_uv.commands[1:-1])
    assert report.lock_status == "updated"

    console = Console(record=True, width=120)
    console.print(report.table())
    assert "uv.lock updated" in console.export_text()


def test_apply_skips_outdated_lockfile(
    locking_bumper: bump.BumpMinimumDependencies,
    fake_uv: FakeUv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that uv.lock is not updated when it was already out of date."""
    Path("uv.lock").touch()
    fake_uv.lock_is_current = False

    report = locking_bumper.run()

    assert fake_uv.lock_commands == [["uv", "lock", "--check"]]
    assert report.lock_status is None
    assert "out of date" in caplog.text


def test_apply_without_lockfile(
    locking_bumper: bump.BumpMinimumDependencies, fake_uv: FakeUv
) -> None:
    """Test that uv lock is not run when there is no uv.lock."""
    report = locking_bumper.run()

    assert not fake_uv.lock_commands
    assert len(fake_uv.commands) == len(report.planned)
    assert report.lock_status is None


def test_apply_without_lock(
    basic_bumper: bump.BumpMinimumDependencies, fake_uv: FakeUv
) -> None:
    """Test that uv.lock is left alone by default, without running uv lock."""
    Path("uv.lock").touch()

    report = basic_bumper.run()

    assert not fake_uv.lock_commands
    assert report.lock_status is None


def test_apply_lock_fails(
    locking_bumper: bump.BumpMinimumDependencies,
    fake_uv: FakeUv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a failed uv lock is reported without failing the updates."""
    Path("uv.lock").touch()
    fake_uv.lock_fails = True

    report = locking_bumper.run()

    assert fake_uv.commands[-1] == ["uv", "lock"]
    assert report.lock_status == "failed"
    assert not report.failed
    assert "uv.lock was not" in caplog.text
    assert "error: uv lock failed" in caplog.text

    console = Console(record=True, width=120)
    console.print(report.table())
    assert "uv.lock not updated" in console.export_text()


@pytest.mark.parametrize(
    "name",
    ["[/x]", "[link=https://example.com]docs[/link]", "[bold]tests"],
)
def test_table_shows_category_names_literally(name: str) -> None:
    """
    Test that names of groups and extras that look like rich markup are
    shown as written rather than interpreted, which could fail or hide
    part of the name.
    """
    report = bump.BumpReport(
        planned=(
            bump.PlannedBump(
                Requirement("numpy>=1.22.4"),
                "numpy>=1.26",
                bump.Category("group", name),
            ),
        ),
        skipped=(
            bump.SkippedRequirement(
                Requirement("scipy>=1.8"), bump.Category("extra", name), "a reason"
            ),
        ),
    )

    console = Console(record=True, width=200)
    console.print(report.table())
    text = console.export_text()

    assert f"group {name}" in text
    assert f"extra {name}" in text


def test_apply_every_update_fails(
    locking_bumper: bump.BumpMinimumDependencies, fake_uv: FakeUv
) -> None:
    """Test that uv lock is not run when no update was made."""
    Path("uv.lock").touch()
    fake_uv.add_fails = True

    report = locking_bumper.run()

    assert fake_uv.lock_commands == [["uv", "lock", "--check"]]
    assert report.failed == report.planned
    assert report.lock_status is None


def test_apply_lock_dry_run(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    fake_uv: FakeUv,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test that a dry run checks uv.lock and prints uv lock with --project."""
    freezer.move_to("2026-01-01")
    pyproject = tmp_path / "sub" / "pyproject.toml"
    pyproject.parent.mkdir()
    shutil.copy(BASIC_DATA / "pyproject.toml", pyproject)
    (pyproject.parent / "uv.lock").touch()
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(
        Inputs(
            pyproject_file="sub/pyproject.toml",
            drop_months=24,
            cooldown_months=21,
            dry_run=True,
            lock=True,
        )
    )

    report = bumper.run()

    assert fake_uv.commands == [["uv", "lock", "--project=sub", "--check"]]
    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == len(report.planned) + 1
    assert printed[-1] == "uv lock --project=sub"
    assert report.lock_status == "dry run"


def test_apply_updates_workspace_lockfile(
    locking_bumper: bump.BumpMinimumDependencies, fake_uv: FakeUv, tmp_path: Path
) -> None:
    """Test that a workspace member's updates lock the workspace root."""
    root = tmp_path.parent / f"{tmp_path.name}-root"
    root.mkdir()
    (root / "uv.lock").touch()
    fake_uv.workspace_dir = f"{root}\n"

    report = locking_bumper.run()

    assert locking_bumper.lockfile == root / "uv.lock"
    assert fake_uv.commands[0] == ["uv", "lock", "--check"]
    assert fake_uv.commands[-1] == ["uv", "lock"]
    assert report.lock_status == "updated"


def test_lockfile_in_workspace_root(tmp_path: Path) -> None:
    """Test with real uv that a workspace member uses the root's uv.lock."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "root"\nversion = "0.1.0"\n'
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n'
    )
    member = tmp_path / "packages" / "a"
    member.mkdir(parents=True)
    (member / "pyproject.toml").write_text(
        '[project]\nname = "a"\nversion = "0.1.0"\ndependencies = ["numpy>=1"]\n'
    )
    bumper = bump.BumpMinimumDependencies(
        Inputs(pyproject_file=member / "pyproject.toml")
    )
    assert bumper.lockfile.resolve() == (tmp_path / "uv.lock").resolve()


def test_lockfile_without_project_table(tmp_path: Path) -> None:
    """Test with real uv that the lockfile is next to pyproject.toml when uv
    cannot find the workspace root.
    """
    pyproject = tmp_path / "pyproject.toml"
    shutil.copy(
        Path(__file__).parent / "data" / "no_project_table_24_21" / "pyproject.toml",
        pyproject,
    )
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject))
    assert bumper.lockfile == tmp_path / "uv.lock"


@pytest.mark.network
def test_lockfile_updated_with_uv(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    """Test with real uv that an up-to-date uv.lock stays up to date."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.1.0"\n'
        'requires-python = ">=3.13"\ndependencies = ["packaging>=20"]\n'
    )
    monkeypatch.chdir(tmp_path)
    uv = bump._uv_executable()
    subprocess.run([uv, "lock"], check=True)  # ruff:ignore[S603]

    report = bump.BumpMinimumDependencies(Inputs(lock=True)).run()

    assert report.lock_status == "updated"
    assert not report.failed
    (planned,) = report.planned
    subprocess.run([uv, "lock", "--check"], check=True)  # ruff:ignore[S603]
    specifier = str(Requirement(planned.new_requirement).specifier)
    assert f'specifier = "{specifier}"' in Path("uv.lock").read_text()


@pytest.mark.parametrize(
    ("kind", "name"),
    [("project", "dev"), ("group", None), ("extra", None)],
)
def test_category_name_required(kind: typing.Any, name: str | None) -> None:  # ruff:ignore[ANN401]
    """Test that groups and extras need a name, and project dependencies don't."""
    with pytest.raises(ValueError, match="category"):
        bump.Category(kind, name)


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, bump.Category()),
        ({"group": "docs"}, bump.Category("group", "docs")),
        ({"extra": "test"}, bump.Category("extra", "test")),
    ],
)
def test_category_from_options(  # ruff:ignore[D103]
    kwargs: dict[str, str],
    expected: bump.Category,
) -> None:
    assert bump.Category.from_options(**kwargs) == expected


def test_category_from_options_group_and_extra() -> None:
    """Test that a category cannot be both a group and an extra."""
    with pytest.raises(ValueError, match="both group and extra"):
        bump.Category.from_options(group="a", extra="b")


def test_categories_to_update() -> None:
    """Test the order of the categories to update."""
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=SIMPLE_PYPROJECT))
    assert bumper.categories_to_update == [
        bump.Category(),
        bump.Category("group", "group"),
        bump.Category("extra", "optional"),
    ]


CATEGORIES_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["plasmapy"]
optional-dependencies.astropy = ["astropy"]
optional-dependencies.numpy = ["numpy>=1.22.4"]
optional-dependencies.sunpy = ["sunpy>=1"]

[dependency-groups]
astropy = ["astropy"]
numpy = ["numpy>=1.22.4"]
sunpy = ["sunpy>=1"]
"""

SKIP_TWO_GROUPS_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = []

[dependency-groups]
skip-this = ["numpy>1.20"]
skip-this-too = ["numpy>1.21"]
update-this = ["numpy>=1.22"]
"""

SKIP_TWO_EXTRAS_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
optional-dependencies.skip-this = ["numpy>=1.21"]
optional-dependencies.skip-this-too = ["numpy>=1.22"]
optional-dependencies.update-this = ["numpy>=1.20"]
"""

NO_GROUPS_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = []
optional-dependencies.typing = ["mypy>0.1"]
optional-dependencies.doc = ["sphinx>=1,<9"]
optional-dependencies.test = ["pytest!=9.1.1"]

[dependency-groups]
lint = ["mypy>0.1"]
"""

ONLY_PACKAGE_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["numpy>=1.21", "plasmapy>=0.3.1"]
optional-dependencies.skip = ["numpy>1.21", "plasmapy>=0.3.1"]
optional-dependencies.update = ["numpy>1.21", "plasmapy>=0.3.1"]

[dependency-groups]
skip = ["numpy>1.21", "plasmapy>=0.3.1"]
update = ["numpy>1.21", "plasmapy>=0.3.1"]
"""

CATEGORY_WINDOWS_PYPROJECT = """\
[project]
name = "example"
dependencies = ["numpy>=1.22.4"]
optional-dependencies.other = ["numpy>=1.22.4"]
optional-dependencies.test = ["numpy>=1.22.4"]

[dependency-groups]
dev = ["numpy>=1.22.4"]
Docs = ["numpy>=1.22.4"]
"""

UV_SOURCES_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["numpy>=1.22.4", "plasmapy>=0.3.1", "requests>=2.19.1"]

[dependency-groups]
group = ["astropy", "numpy>=1.22.4", "plasmapy>=0.3.1"]

[[tool.uv.index]]
name = "custom"
url = "https://example.com/simple"
explicit = true

[tool.uv.sources]
numpy = { git = "https://github.com/numpy/numpy" }
AstroPy = { index = "custom" }
"""


@pytest.mark.parametrize(
    ("pyproject", "date", "kwargs", "expected"),
    [
        pytest.param(
            CATEGORIES_PYPROJECT,
            "2026-01-01",
            {"drop_months": 24, "cooldown_months": 21, "only_group": ["numpy"]},
            {("group numpy", "numpy>=1.26")},
            id="only group",
        ),
        pytest.param(
            CATEGORIES_PYPROJECT,
            "2026-01-01",
            {
                "drop_months": 24,
                "cooldown_months": 21,
                "only_group": ["astropy", "numpy"],
            },
            {("group astropy", "astropy>=6"), ("group numpy", "numpy>=1.26")},
            id="two groups",
        ),
        pytest.param(
            CATEGORIES_PYPROJECT,
            "2026-01-01",
            {"drop_months": 24, "cooldown_months": 21, "only_extra": ["numpy"]},
            {("extra numpy", "numpy>=1.26")},
            id="only extra",
        ),
        pytest.param(
            CATEGORIES_PYPROJECT,
            "2026-01-01",
            {
                "drop_months": 24,
                "cooldown_months": 21,
                "only_extra": ["astropy", "numpy"],
            },
            {("extra astropy", "astropy>=6"), ("extra numpy", "numpy>=1.26")},
            id="two extras",
        ),
        pytest.param(
            CATEGORIES_PYPROJECT,
            "2026-01-01",
            {"drop_months": 24, "cooldown_months": 21, "no_extras": True},
            {
                ("project", "plasmapy>=2024.2"),
                ("group astropy", "astropy>=6"),
                ("group numpy", "numpy>=1.26"),
                ("group sunpy", "sunpy>=5.1"),
            },
            id="no extras",
        ),
        pytest.param(
            NO_GROUPS_PYPROJECT,
            "2026-01-01",
            {"drop_months": 24, "cooldown_months": 12, "no_groups": True},
            {
                ("extra typing", "mypy>=1.9"),
                ("extra doc", "sphinx>=7.3,<9"),
                ("extra test", "pytest>=8,!=9.1.1"),
            },
            id="no groups",
        ),
        pytest.param(
            SKIP_TWO_GROUPS_PYPROJECT,
            "2026-08-18",
            {
                "drop_months": 12,
                "cooldown_months": 6,
                "no_extras": True,
                "skip_group": ["skip-this", "skip-this-too"],
            },
            {("group update-this", "numpy>=2.4.1")},
            id="skip two groups",
        ),
        pytest.param(
            SKIP_TWO_EXTRAS_PYPROJECT,
            "2026-08-18",
            {
                "drop_months": 12,
                "cooldown_months": 6,
                "no_groups": True,
                "skip_extra": ["skip-this", "skip-this-too"],
            },
            {("extra update-this", "numpy>=2.4.1")},
            id="skip two extras",
        ),
        pytest.param(
            ONLY_PACKAGE_PYPROJECT,
            "2026-08-17",
            {
                "drop_months": 0,
                "cooldown_months": 0,
                "only_group": ["update"],
                "only_extra": ["update"],
                "only_package": ["numpy"],
            },
            {("group update", "numpy>=2.5"), ("extra update", "numpy>=2.5")},
            id="only package",
        ),
        pytest.param(
            CATEGORY_WINDOWS_PYPROJECT,
            "2026-01-01",
            {
                "drop_months": 24,
                "cooldown_months": 21,
                "category_windows": {
                    ("group", None): Window(drop_months=12),
                    ("group", "docs"): Window(drop_months=6, cooldown_months=3),
                    ("extra", "test"): Window(cooldown_months=6),
                },
            },
            {
                # 24 and 21 months
                ("project", "numpy>=1.26"),
                ("extra other", "numpy>=1.26"),
                # 12 months, with the cooldown shortened from 21 to 12 months
                ("group dev", "numpy>=2.2"),
                # 6 and 3 months
                ("group Docs", "numpy>=2.3"),
                # 24 and 6 months
                ("extra test", "numpy>=2"),
            },
            id="category windows",
        ),
        pytest.param(
            UV_SOURCES_PYPROJECT,
            "2026-01-01",
            {"drop_months": 24, "cooldown_months": 21},
            {
                ("project", "plasmapy>=2024.2"),
                ("project", "requests>=2.31"),
                ("group group", "plasmapy>=2024.2"),
            },
            id="uv sources",
        ),
    ],
)
def test_planned_updates(  # ruff:ignore[PLR0913]
    tmp_path: Path,
    freezer,  # ruff:ignore[ANN001]
    pyproject: str,
    date: str,
    kwargs: dict[str, typing.Any],
    expected: set[tuple[str, str]],
) -> None:
    """
    Test which requirements are planned to be updated, and to what, when
    categories or packages are selected or skipped.
    """
    freezer.move_to(date)
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(pyproject)
    bumper = bump.BumpMinimumDependencies(
        Inputs(pyproject_file=pyproject_file, **kwargs)
    )

    plan = bumper.plan()

    assert pyproject_file.read_text() == pyproject
    assert len(plan) == len(expected)
    assert {(p.category.label, p.new_requirement) for p in plan} == expected


def test_planned_updates_sorted(
    tmp_path: Path,
    freezer,  # ruff:ignore[ANN001]
) -> None:
    """
    Test that the updates in a category are planned in order of package
    name and then requirement, whatever the order of the set they come
    from, so that the summary table is the same from run to run.
    """
    freezer.move_to("2026-06-15")
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(
        "[project]\n"
        'name = "example"\n'
        'dependencies = ["Jinja2", "ipython", "dask", "fsspec", "coverage", '
        '"build", "h5py", "cython"]\n'
    )
    plan = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject_file)).plan()
    names = [canonicalize_name(p.original.name) for p in plan]
    assert len(names) > 1
    assert names == sorted(names)


NAMES_PYPROJECT = """\
[project]
name = "example"
dependencies = []
optional-dependencies.test_all = ["numpy"]

[dependency-groups]
Skip_This = ["numpy"]
docs = ["numpy"]
"""


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        pytest.param(
            {"only_extra": ["test-all"]},
            [bump.Category("extra", "test_all")],
            id="only extra",
        ),
        pytest.param(
            {"only_group": ["skip.this"]},
            [bump.Category("group", "Skip_This")],
            id="only group",
        ),
        pytest.param(
            {"skip_group": ["skip-this"], "skip_extra": ["Test-All"]},
            [bump.Category(), bump.Category("group", "docs")],
            id="skip group and extra",
        ),
    ],
)
def test_category_names_normalized(  # ruff:ignore[D103]
    tmp_path: Path,
    kwargs: dict[str, typing.Any],
    expected: list[bump.Category],
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(NAMES_PYPROJECT)
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject, **kwargs))
    assert bumper.categories_to_update == expected


class FakeClient(PyPIClient):
    """
    A client with fixed release files, keyed by version string. Every
    file of a version is uploaded on its date in ``dates``, or else on
    2024-01-01.
    """

    def __init__(
        self,
        files: dict[str, list[tuple[str, str | None]]],
        dates: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        dates = dates or {}
        self.files = {
            Version(version): [
                utils.ReleaseFile(
                    filename,
                    dt.date.fromisoformat(dates.get(version, "2024-01-01")),
                    requires_python,
                )
                for filename, requires_python in version_files
            ]
            for version, version_files in files.items()
        }

    def release_files(self, name: str) -> dict[Version, list[utils.ReleaseFile]]:  # ruff:ignore[ARG002]
        """Get the release files."""
        return self.files

    def release_dates(self, name: str) -> dict[Version, dt.date]:  # ruff:ignore[ARG002]
        """Get the release dates."""
        return {version: files[0].upload_date for version, files in self.files.items()}


def test_bump_single_package_lowest_python() -> None:  # ruff:ignore[D103]
    client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1.tar.gz", "<3.13,>=3.9")],
            "1.2": [("a-1.2.tar.gz", ">=3.11"), ("a-1.2-py3-none-any.whl", ">=3.10")],
            "1.3": [("a-1.3.tar.gz", ">=3.11")],
            "1.4": [("a-1.4.tar.gz", ">=3.10,!=3.10.*")],
        }
    )
    package = bump.BumpSinglePackage(
        "a",
        Inputs(),
        client=client,
        lowest_python=(3, 10),
    )
    assert sorted(package.versions_to_release_dates) == [
        Version("1.0"),
        Version("1.1"),
        Version("1.2"),
    ]


def test_bump_single_package_no_supported_releases() -> None:  # ruff:ignore[D103]
    client = FakeClient({"1.0": [("a-1.0.tar.gz", ">=3.12")]})
    with pytest.raises(bump.NoSupportedReleasesError, match=r"Python 3\.10"):
        bump.BumpSinglePackage(
            "a",
            Inputs(),
            client=client,
            lowest_python=(3, 10),
        )


@pytest.mark.parametrize(
    ("project", "kwargs", "expected"),
    [
        pytest.param('requires-python = ">=3.10.2"', {}, (3, 10), id="given"),
        pytest.param("", {}, None, id="missing"),
        pytest.param('requires-python = "~=2.7"', {}, None, id="no Python 3"),
        pytest.param('requires-python = ">=3.6.*"', {}, None, id="invalid"),
    ],
)
def test_lowest_python(  # ruff:ignore[D103]
    tmp_path: Path,
    project: str,
    kwargs: dict[str, typing.Any],
    expected: tuple[int, int] | None,
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(f'[project]\nname = "a"\n{project}\n')
    bumper = bump.BumpMinimumDependencies(Inputs(pyproject_file=pyproject, **kwargs))
    assert bumper.lowest_python == expected


COMPILED_WHEELS = [
    ("a-1.2-cp313-cp313-manylinux_2_17_x86_64.whl", None),
    ("a-1.2-cp313-cp313-macosx_11_0_arm64.whl", None),
    ("a-1.2-cp313-cp313-win_amd64.whl", None),
]


@pytest.mark.parametrize(
    ("newest_wheels", "require_wheels", "pure", "expected"),
    [
        # 1.1 is the oldest minor release in the window, but only 1.2 has
        # wheels, and it is in the cooldown period.
        pytest.param([("a-1.2-py3-none-any.whl", None)], True, True, "1.1", id="pure"),
        pytest.param(COMPILED_WHEELS, True, False, "1.2", id="compiled"),
        pytest.param(
            [*COMPILED_WHEELS, ("a-1.2-py3-none-any.whl", None)],
            True,
            False,
            "1.2",
            id="pure and compiled",
        ),
        pytest.param(COMPILED_WHEELS, False, False, "1.1", id="not required"),
    ],
)
def test_require_wheels_skips_pure_python(  # ruff:ignore[D103,PLR0913]
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
    newest_wheels: list[tuple[str, str | None]],
    require_wheels: bool,  # ruff:ignore[FBT001]
    pure: bool,  # ruff:ignore[FBT001]
    expected: str,
) -> None:
    freezer.move_to("2026-01-01")
    client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1.tar.gz", None)],
            "1.2": [("a-1.2.tar.gz", None), *newest_wheels],
        },
        dates={"1.0": "2023-06-01", "1.1": "2024-02-01", "1.2": "2025-01-01"},
    )
    package = bump.BumpSinglePackage(
        "a",
        Inputs(require_wheels=require_wheels),
        client=client,
        wheel_targets=wheel_targets(">=3.13"),
    )
    assert package.is_pure_python is pure
    with caplog.at_level(logging.INFO, logger=logger.name):
        assert package.oldest_supported_release() == expected
    exempt = [
        r.levelno
        for r in caplog.records
        if r.message.startswith("[a] Not checking for wheels")
    ]
    assert exempt == ([logging.INFO] if pure and require_wheels else [])


@pytest.mark.parametrize("require_wheels", [True, False])
def test_require_wheels_sdist_only(  # ruff:ignore[D103]
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
    require_wheels: bool,  # ruff:ignore[FBT001]
) -> None:
    # A package that has only ever shipped sdists is not exempt as pure
    # Python, but since no release has wheels, the minimum is chosen by
    # date alone, as without --require-wheels.
    freezer.move_to("2026-01-01")
    client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1.tar.gz", None)],
            "1.2": [("a-1.2.tar.gz", None)],
        },
        dates={"1.0": "2023-06-01", "1.1": "2024-02-01", "1.2": "2025-01-01"},
    )
    package = bump.BumpSinglePackage(
        "a",
        Inputs(require_wheels=require_wheels),
        client=client,
        wheel_targets=wheel_targets(">=3.13"),
    )
    assert package.is_pure_python is False
    with caplog.at_level(logging.INFO, logger=logger.name):
        assert package.oldest_supported_release() == "1.1"
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == (
        [
            (
                "[a] No release has wheels for CPython 3.13 on linux-x86_64, "
                "CPython 3.13 on macos-arm64, CPython 3.13 on windows-amd64. "
                "Selecting the minimum version without checking for wheels."
            )
        ]
        if require_wheels
        else []
    )


def test_require_wheels_ignores_platform_without_wheels(  # ruff:ignore[D103]
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
) -> None:
    # No release has Windows wheels, so only Linux and macOS are checked.
    # 1.1 is the oldest minor release in the window, but it has no wheels.
    freezer.move_to("2026-01-01")
    client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1.tar.gz", None)],
            "1.2": [("a-1.2.tar.gz", None), *COMPILED_WHEELS[:2]],
        },
        dates={"1.0": "2023-06-01", "1.1": "2024-02-01", "1.2": "2025-01-01"},
    )
    package = bump.BumpSinglePackage(
        "a",
        Inputs(require_wheels=True),
        client=client,
        wheel_targets=wheel_targets(">=3.13"),
    )
    with caplog.at_level(logging.INFO, logger=logger.name):
        assert package.oldest_supported_release() == "1.2"
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [
        (
            "[a] No release has wheels for CPython 3.13 on windows-amd64, so "
            "wheels are checked only for the other targets."
        ),
        (
            "[a] Selecting 1.2 (2025-01-01), which is in the cooldown period "
            "that starts on 2024-04-01, since no earlier release has wheels for "
            "all wheel targets."
        ),
    ]


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        pytest.param("", "1.2", id="no marker"),
        pytest.param('; sys_platform == "win32"', "1.1", id="windows only"),
    ],
)
def test_require_wheels_for_marker_platforms(  # ruff:ignore[D103]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    marker: str,
    expected: str,
) -> None:
    # 1.1 is the oldest minor release in the window, but it has wheels
    # only for Windows, so it is chosen only when the marker allows no
    # other platform.
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(
        "[project]\n"
        'name = "project"\n'
        'requires-python = ">=3.13"\n'
        f"dependencies = ['a>=1.0{marker}']\n"
    )
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(
        Inputs(require_wheels=True, bump_markers=True)
    )
    bumper.client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1.tar.gz", None), COMPILED_WHEELS[2]],
            "1.2": [("a-1.2.tar.gz", None), *COMPILED_WHEELS],
        },
        dates={"1.0": "2023-06-01", "1.1": "2024-02-01", "1.2": "2025-01-01"},
    )
    plan = bumper.plan()
    assert [str(Requirement(p.new_requirement).specifier) for p in plan] == [
        f">={expected}"
    ]


@pytest.mark.parametrize(
    ("newest_wheels", "unavailable", "pure"),
    [
        pytest.param([("a-1.2-py3-none-any.whl", None)], (), True, id="pure"),
        pytest.param(COMPILED_WHEELS[:2], ("windows-amd64",), False, id="no windows"),
        pytest.param(COMPILED_WHEELS, (), False, id="all platforms"),
    ],
)
def test_plan_reports_why_wheels_are_missing(  # ruff:ignore[D103,PLR0913]
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    newest_wheels: list[tuple[str, str | None]],
    unavailable: tuple[str, ...],
    pure: bool,  # ruff:ignore[FBT001]
) -> None:
    # The new minimum, 1.1, has only an sdist.
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "project"\nrequires-python = ">=3.13"\n'
        "dependencies = ['a>=1.0']\n"
    )
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(Inputs())
    bumper.client = FakeClient(
        {
            "1.0": [("a-1.0.tar.gz", None)],
            "1.1": [("a-1.1.tar.gz", None)],
            "1.2": [("a-1.2.tar.gz", None), *newest_wheels],
        },
        dates={"1.0": "2023-06-01", "1.1": "2024-02-01", "1.2": "2025-01-01"},
    )
    [planned] = bumper.plan()
    assert planned.new_requirement == "a>=1.1"
    assert planned.missing_wheels == ("linux-x86_64", "macos-arm64", "windows-amd64")
    assert planned.unavailable_wheels == unavailable
    assert planned.pure_python is pure


MULTIPLE_ENTRIES_PYPROJECT = """\
[project]
name = "example"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["requests>=2.19.1", "requests!=2.20.0", "plasmapy>=0.3.1"]

[dependency-groups]
group = [
  "numpy>=1.22.4",
  "numpy>=1.22.4",
  "plasmapy>=0.3.1; python_version < '3.14'",
]
"""


def test_multiple_entries(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    fake_uv: FakeUv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Test that a package with more than one entry in a category, which
    uv add cannot update, is reported as failed without running uv add.
    """
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(MULTIPLE_ENTRIES_PYPROJECT)
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(Inputs(drop_months=24, cooldown_months=21))

    with caplog.at_level(logging.INFO, logger=logger.name):
        report = bumper.run()

    added = {command[-1] for command in fake_uv.commands if command[1] == "add"}
    assert added == {"plasmapy>=2024.2"}
    # One row per package, for its entries combined.
    assert [
        (p.category.label, str(p.original), p.new_requirement) for p in report.failed
    ] == [
        ("project", "requests!=2.20.0,>=2.19.1", "requests>=2.31"),
        ("group group", "numpy>=1.22.4", "numpy>=1.26"),
    ]
    assert set(report.failure_reasons.values()) == {
        (
            "2 entries in the project dependencies, which uv add cannot update; "
            "combine them into one requirement, such as `requests>=2.31`"
        ),
        (
            "2 identical entries in the dependency group 'group', which uv add "
            "cannot update; remove the duplicates, then update it to "
            "`numpy>=1.26`"
        ),
    }
    assert not report.succeeded

    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [
        (
            "[requests] There are 2 entries for requests in the project "
            "dependencies (`requests!=2.20.0`, `requests>=2.19.1`), which uv add "
            "cannot update. Combine them into one requirement, such as "
            "`requests>=2.31` (`requests!=2.20.0,>=2.19.1` with the new lower "
            "bound), to update it."
        ),
        (
            "[numpy] There are 2 identical entries for numpy in the dependency "
            "group 'group' (`numpy>=1.22.4`), which uv add cannot update. Remove "
            "the duplicates to update it to `numpy>=1.26`."
        ),
    ]
    assert (
        '[plasmapy] Skipping plasmapy>=0.3.1; python_version < "3.14": '
        "requirements with environment markers are updated only with "
        "--bump-markers."
    ) in caplog.messages


@pytest.mark.parametrize(
    ("entries", "new_requirement", "expected"),
    [
        pytest.param(
            ["vtk<9.8", "vtk>=9.3"],
            None,
            "combine them into one requirement, such as `vtk<9.8,>=9.3`",
            id="combined without new requirement",
        ),
        pytest.param(
            ["vtk<9.8", "vtk>=9.3"],
            "vtk<9.8,>=9.3",
            "combine them into one requirement, such as `vtk<9.8,>=9.3`",
            id="new requirement same as combined",
        ),
        pytest.param(
            ["vtk<9.8", "vtk>=9.3"],
            "vtk<9.8,>=9.4",
            "combine them into one requirement, such as `vtk<9.8,>=9.4`",
            id="combined with new requirement",
        ),
        pytest.param(
            ["spin"], None, "remove the duplicates", id="identical without new"
        ),
        pytest.param(
            ["spin"],
            "spin>=0.13",
            "remove the duplicates, then update it to `spin>=0.13`",
            id="identical with new",
        ),
    ],
)
def test_multiple_entries_problem(
    entries: list[str], new_requirement: str | None, expected: str
) -> None:
    """Test the advice for a package with several entries in a category."""
    problem = bump._multiple_entries_problem(
        [Requirement(entry) for entry in entries],
        count=2,
        category=bump.Category(),
        new_requirement=new_requirement,
    )
    assert problem.endswith(f"which uv add cannot update; {expected}")


def test_multiple_entries_dry_run(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    fake_uv: FakeUv,
) -> None:
    """Test that a dry run also reports packages with multiple entries."""
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(MULTIPLE_ENTRIES_PYPROJECT)
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(
        Inputs(drop_months=24, cooldown_months=21, dry_run=True)
    )

    report = bumper.run()

    assert not [command for command in fake_uv.commands if command[1] == "add"]
    assert {p.original.name for p in report.failed} == {"requests", "numpy"}
    console = Console(record=True, width=200)
    console.print(report.table())
    text = console.export_text()
    assert "failed (1)" in text
    assert "not run" in text


def test_markers_skip_logged(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a requirement skipped because of its marker is logged."""
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.1.0"\n'
        "dependencies = [\"plasmapy>=0.3.1; python_version < '3.14'\"]\n"
    )
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(Inputs(drop_months=24, cooldown_months=21))

    with caplog.at_level(logging.INFO, logger=logger.name):
        assert bumper.plan() == []

    assert (
        '[plasmapy] Skipping plasmapy>=0.3.1; python_version < "3.14": '
        "requirements with environment markers are updated only with "
        "--bump-markers."
    ) in caplog.messages


def test_bump_markers_multiple_entries_logged(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    freezer,  # ruff:ignore[ANN001]
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Test that with --bump-markers, a package skipped because it has more
    than one entry, one with a marker, is logged with the reason.
    """
    freezer.move_to("2026-01-01")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.1.0"\n'
        'dependencies = ["numpy>=1.22.4", "numpy>=1.22.4; python_version < \'3.14\'"]\n'
    )
    monkeypatch.chdir(tmp_path)
    bumper = bump.BumpMinimumDependencies(
        Inputs(drop_months=24, cooldown_months=21, bump_markers=True)
    )

    with caplog.at_level(logging.INFO, logger=logger.name):
        assert bumper.plan() == []

    assert (
        '[numpy] Skipping numpy>=1.22.4, numpy>=1.22.4; python_version < "3.14": '
        "there are 2 entries for this package in the project dependencies, at "
        "least one with an environment marker, so it is unclear which one uv "
        "add would replace."
    ) in caplog.messages


def test_inputs_for_categories(tmp_path: Path) -> None:
    """
    Test that each category gets the periods set for it, and that a
    cooldown taken from a less specific setting is shortened to the
    drop period.
    """
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(CATEGORY_WINDOWS_PYPROJECT)
    inputs = Inputs(
        pyproject_file=pyproject_file,
        drop_months=24,
        cooldown_months=21,
        category_windows={
            ("group", None): Window(cooldown_months=9),
            ("group", "docs"): Window(drop_months=6),
        },
        today=dt.date(2026, 1, 1),
    )
    bumper = bump.BumpMinimumDependencies(inputs)

    assert bumper.inputs_for(bump.Category()) is inputs
    assert bumper.inputs_for(bump.Category("extra", "test")) is inputs
    dev = bumper.inputs_for(bump.Category("group", "dev"))
    assert (dev.drop_months, dev.cooldown_months) == (24, 9)
    assert dev.today == inputs.today
    docs = bumper.inputs_for(bump.Category("group", "Docs"))
    assert (docs.drop_months, docs.cooldown_months) == (6, 6)
    assert bumper.categories_with_own_window("drop_months") == [
        (bump.Category("group", "Docs"), 6)
    ]
    assert bumper.categories_with_own_window("cooldown_months") == [
        (bump.Category("group", "Docs"), 9),
        (bump.Category("group", "dev"), 9),
    ]


def test_undefined_category_window(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that periods set for an undefined category are ignored with a warning."""
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(CATEGORY_WINDOWS_PYPROJECT)
    bump.BumpMinimumDependencies(
        Inputs(
            pyproject_file=pyproject_file,
            category_windows={
                ("extra", "missing"): Window(drop_months=6),
                ("group", "docs"): Window(drop_months=6),
            },
        )
    )
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warnings == [
        (
            "[tool.bump-minimum-dependencies.extras.missing] sets periods for "
            "optional dependencies category 'missing', which is not defined in "
            f"{pyproject_file}. Ignoring it."
        )
    ]
