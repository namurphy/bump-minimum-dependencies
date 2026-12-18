# /// script
# python_version = ">=3.13"
# dependencies = [
#     "nox[uv]>=2026.8.17",
#     "nox-uv>=0.8",
#     "requests>=2.34",
#     "tomli_w>=1.2",
#     "distlib>=0.4",
# ]
# ///

"""Test runner for bump-minimum-dependencies."""

import difflib
import os
import re
import shutil
import subprocess
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import nox
import nox_uv
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

nox.options.default_venv_backend = "uv"

_HERE = Path(__file__).parent

supported_python_versions: tuple[str, ...] = ("3.13", "3.14", "3.15")
minpython: str = min(supported_python_versions)
maxpython: str = max(supported_python_versions)


@nox_uv.session(python=maxpython, uv_groups=["dev"])
def lint(session: nox.Session) -> None:
    """Run prek on all files."""
    session.run(
        "prek",
        "run",
        "--all-files",
        "--quiet",
        *session.posargs,
    )


_PYTEST_ARGS: tuple[str, ...] = (
    "pytest",
    ".",
    "--tb=short",
    "--doctest-modules",
    "--doctest-continue-on-failure",
)


@nox_uv.session(python=supported_python_versions, uv_groups=["dev"])
def test(session: nox.Session) -> None:
    """Run tests, and report which lines they don't cover."""
    session.run(
        *_PYTEST_ARGS,
        "--cov=bump_minimum_dependencies",
        "--cov-report=term-missing",
        *session.posargs,
    )


@nox.session(python=minpython)
def test_lowest(session: nox.Session) -> None:
    """
    Run tests with the lowest allowed versions of the direct dependencies.

    These are the dependencies of the project and of its ``dev`` group,
    installed without ``uv.lock``. Their own dependencies get the highest
    versions allowed.
    """
    session.install("--resolution=lowest-direct", "--editable=.", "--group=dev")
    session.run(*_PYTEST_ARGS, *session.posargs)


@nox_uv.session(python=maxpython, uv_groups=["dev"])
def ty(session: nox.Session) -> None:
    """Perform static type checking with ty."""
    args = session.posargs or ["--fix"]
    session.run("ty", "check", ".", *args)


@nox.session(python=supported_python_versions)
def build(session: nox.Session) -> None:
    """Build the package."""
    session.run("uv", "build", "--verbose", *session.posargs)


@nox.session(python=supported_python_versions)
def run(session: nox.Session) -> None:
    """Run the package."""
    session.install(".")
    session.run("bump-minimum-dependencies", *session.posargs)


def _get_retry_session(
    retries: int = 3, backoff_factor: float = 1.0
) -> requests.Session:
    """Create a requests Session configured with exponential backoff retries."""
    session = requests.Session()
    retry_strategy = Retry(
        total=retries,
        backoff_factor=backoff_factor,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _download_pyproject(
    repo_slug: str,
    session: requests.Session | None = None,
) -> list[Path]:
    """Download the `pyproject.toml` file from a GitHub repository.

    The file is saved in `example_pyprojects/OWNER__REPO`.

    Parameters
    ----------
    repo_slug : str
        The GitHub repository target formatted as "OWNER/REPO".
    session : requests.Session, optional
        A session with pre-configured retry behavior.

    Returns
    -------
    list of Path
        Paths to the downloaded local files, or an empty list if not found.
    """
    file_name = "pyproject.toml"
    # Direct raw endpoint bypasses API overhead and rate limits
    raw_url = f"https://raw.githubusercontent.com/{repo_slug}/HEAD/{file_name}"
    headers = {"User-Agent": "Python-GH-File-Fetcher"}

    http = session or _get_retry_session()

    try:
        # Tuple timeout: (connect_timeout, read_timeout)
        response = http.get(raw_url, headers=headers, timeout=(5, 30))
    except requests.RequestException as exc:
        warnings.warn(
            f"Network error downloading '{file_name}' from '{repo_slug}': {exc}",
            UserWarning,
            stacklevel=2,
        )
        return []

    if response.status_code == 404:  # ruff:ignore[PLR2004]
        warnings.warn(
            f"'{file_name}' not found in repository '{repo_slug}'. Skipping download.",
            UserWarning,
            stacklevel=2,
        )
        return []

    if not response.ok:
        warnings.warn(
            f"HTTP {response.status_code} downloading '{file_name}' from '{repo_slug}'. Skipping.",
            UserWarning,
            stacklevel=2,
        )
        return []

    # Include the owner so that repositories with the same name don't
    # overwrite each other.
    output_path = Path("example_pyprojects") / repo_slug.replace("/", "__")
    output_path.mkdir(parents=True, exist_ok=True)

    dest_file = output_path / file_name
    dest_file.write_bytes(response.content)

    return [dest_file]


def _copy_pyproject_files(
    target_name: str = "pyproject.original.toml",
    root_dir: str | Path = "example_pyprojects",
) -> list[Path]:
    """Search for and copy `pyproject.toml` files.

    Recursively search subdirectories for `pyproject.toml` and copy
    each to `target_name` within the same directory.

    Parameters
    ----------
    target_name : str
        The destination filename (e.g., "pyproject.original.toml" or
        "pyproject.result.toml").
    root_dir : str or Path, default="example_pyprojects"
        The root directory to search from.

    Returns
    -------
    list of Path
        Paths to the newly created target files.
    """
    root_path = Path(root_dir).resolve()
    created_files: list[Path] = []

    for src_path in root_path.rglob("pyproject.toml"):
        # Skip pyproject.toml in the root directory itself
        if src_path.parent == root_path:
            continue

        dest_path = src_path.with_name(target_name)
        shutil.copy2(src_path, dest_path)
        created_files.append(dest_path)

    return created_files


@nox.session()
def download_pyprojects(session: nox.Session) -> None:
    """Download `pyproject.toml` from public repositories."""
    repositories = [
        "apache/airflow",
        "astral-sh/ruff",  # maturin, only groups
        "astropy/astropy",
        "BerriAI/litellm",  # uv workspace, many == pins
        "bokeh/bokeh",
        "dask/dask",
        "django/django",
        "encode/httpx",
        "fastapi/fastapi",
        "fastapi/typer",  # pdm backend
        "gammapy/gammapy",
        "google/flax",  # markers, repeated packages
        "gradio-app/gradio",  # dynamic dependencies
        "holoviz/panel",
        "home-assistant/core",
        "huggingface/transformers",  # no [project] table
        "ibis-project/ibis",  # 27 extras
        "indygreg/python-build-standalone",
        "ipython/ipython",
        "jupyterlab/jupyterlab",  # [tool.pixi]
        "matplotlib/matplotlib",
        "mitmproxy/mitmproxy",  # upper bounds on most dependencies
        "mlflow/mlflow",  # uv workspace
        "napari/napari",  # self-referencing extras
        "narwhals-dev/narwhals",  # uv workspace, only extras and groups
        "networkx/networkx",  # no required dependencies
        "numpy/numpy",
        "open-webui/open-webui",  # nearly all == pins, requires-python <3.13
        "openai/openai-agents-python",  # uv workspace, many != exclusions
        "pallets/click",
        "pallets/flask",
        "pandas-dev/pandas",
        "paperless-ngx/paperless-ngx",  # uv project that is not a package
        "pdm-project/pdm",  # pdm backend
        "PlasmaPy/PlasmaPy",
        "plotly/plotly.py",
        "prefecthq/prefect",  # self-referencing extras, requires-python upper bound
        "psf/black",
        "psf/requests",
        "pyca/cryptography",
        "pydantic/pydantic",
        "pydantic/pydantic-ai",  # uv workspace, dynamic dependencies
        "pydata/xarray",
        "pylint-dev/pylint",
        "pypa/pip",
        "pypa/setuptools",  # markers, repeated packages
        "pypa/virtualenv",  # 20 groups
        "pytest-dev/pytest",
        "python-attrs/attrs",
        "python-pillow/Pillow",
        "python-poetry/poetry",
        "python/mypy",
        "pytorch/pytorch",
        "pyvista/pyvista",
        "Rapptz/discord.py",  # dynamic dependencies, static extras
        "scikit-image/scikit-image",
        "scikit-learn/scikit-learn",
        "scipy/scipy",
        "spacetelescope/jwst",  # requires-python upper bound
        "spedas/pyspedas",  # markers, repeated packages
        "sphinx-doc/sphinx",
        "sqlalchemy/sqlalchemy",  # has had TOML parse errors
        "statsmodels/statsmodels",
        "sunpy/ndcube",
        "sunpy/sunpy",
        "Textualize/rich",
        "Textualize/textual",  # Poetry dependencies only
        "tox-dev/tox",
        "unslothai/unsloth",  # about 1000 requirements, mostly URLs or with markers
        "urllib3/urllib3",  # [tool.uv.sources]
        "vllm-project/vllm",  # dynamic dependencies
        "wntrblm/nox",
        "yt-dlp/yt-dlp",  # markers
        "yt-project/yt",
        "zulip/zulip",  # uv project that is not a package
    ]

    for repository in repositories:
        downloaded = _download_pyproject(repo_slug=repository)
        session.log("\n".join([str(d) for d in downloaded]))

    _copy_pyproject_files()


pyprojects_dir = Path.cwd() / "example_pyprojects"


@nox.session(python=maxpython)
def bump_pyproject(session: nox.Session) -> None:
    """Bump pyproject.toml on downloaded public repositories.

    Before running this session, run the `download_pyprojects` session.
    To run on only some of the projects, set the BUMP_PROJECTS environment
    variable to their comma-separated directory names, such as
    ``BUMP_PROJECTS=pallets__flask,numpy__numpy``. Arguments after ``--``
    are passed to bump-minimum-dependencies.
    """
    if not pyprojects_dir.is_dir():
        session.error("Run the download_pyprojects session first.")
    available = {path.name: path for path in pyprojects_dir.iterdir() if path.is_dir()}
    if selected := os.environ.get("BUMP_PROJECTS"):
        names = [name.strip() for name in selected.split(",") if name.strip()]
        if unknown := [name for name in names if name not in available]:
            session.error(f"Not in {pyprojects_dir}: {', '.join(unknown)}")
    else:
        names = sorted(available, key=str.lower)

    session.install(".")
    for name in names:
        _bump_project(session, available[name])


def _bump_project(session: nox.Session, path: Path) -> None:
    """Run bump-minimum-dependencies on one downloaded project.

    The tool's output is written to ``bump.log``, the changes to
    ``pyproject.toml`` to ``bump.diff``, and the tool's exit status to
    ``bump.status``, all in ``path``. The files from the previous run, if
    any, are first renamed to ``bump.previous.log``, ``bump.previous.diff``
    and ``bump.previous.status``.

    Parameters
    ----------
    session : nox.Session
        The session with bump-minimum-dependencies installed.
    path : Path
        The directory with ``pyproject.original.toml``.
    """
    session.log(f"Project: {path.name}")
    for suffix in _BUMP_SUFFIXES:
        current = path / f"bump{suffix}"
        if current.exists():
            current.replace(path / f"bump.previous{suffix}")

    original = path / "pyproject.original.toml"
    pyproject = path / "pyproject.toml"
    shutil.copy2(original, pyproject)

    args = list(session.posargs)
    if not any(arg.startswith("--verbosity") for arg in args):
        args.append("--verbosity=info")

    # nox points UV_PYTHON and UV_PROJECT_ENVIRONMENT at this session's
    # virtual environment, which would make `uv add` use its Python even
    # when the project's requires-python excludes it, so unset them.
    # NO_COLOR and a large COLUMNS give plain text that rich doesn't wrap.
    # subprocess is used instead of session.run, which doesn't return the
    # exit status of a command that succeeds.
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"UV_PYTHON", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"}
    }
    env |= {"NO_COLOR": "1", "COLUMNS": "1000"}
    session.log(f"bump-minimum-dependencies {' '.join(args)}")
    result = subprocess.run(  # ruff:ignore[S603]
        [Path(session.bin) / "bump-minimum-dependencies", *args],
        cwd=path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    # rich pads each line to the full width.
    output = "\n".join(line.rstrip() for line in result.stdout.splitlines())

    diff = "".join(
        difflib.unified_diff(
            original.read_text().splitlines(keepends=True),
            pyproject.read_text().splitlines(keepends=True),
            fromfile=original.name,
            tofile=pyproject.name,
            n=0,
        )
    )

    (path / "bump.log").write_text(output + "\n")
    (path / "bump.diff").write_text(diff)
    (path / "bump.status").write_text(f"{result.returncode}\n")

    print(output)  # ruff:ignore[T201]
    print(diff)  # ruff:ignore[T201]
    session.log(
        f"Exit status {result.returncode}; output in {path / 'bump.log'}, "
        f"changes in {path / 'bump.diff'}"
    )


@nox.session(python=False)
def summarize_bumps(session: nox.Session) -> None:
    """Summarize the results of bump_pyproject in example_pyprojects/SUMMARY.md.

    Run this session after the `bump_pyproject` session.
    """
    if not pyprojects_dir.is_dir():
        session.error("Run the download_pyprojects session first.")
    summary_file = pyprojects_dir / "SUMMARY.md"
    summary_file.write_text(_summarize_bumps(pyprojects_dir))
    session.log(f"Wrote {summary_file}")


_BUMP_SUFFIXES = (".log", ".diff", ".status")
_LOG_RECORD = re.compile(r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL) +(.*)$")
_MESSAGE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\[[^\]]+\]"), "[PKG]"),
    (re.compile(r"`[^`]*`"), "`…`"),
    (re.compile(r"(Cannot update `…` in the )[^:]+:"), r"\1…:"),
    (re.compile(r"(entries for )\S+( in the )"), r"\1…\2"),
    (re.compile(r"'[^']*'"), "'…'"),
    (re.compile(r"\d[\w.]*\w|\d"), "N"),
]


@dataclass
class _BumpResult:
    """The saved results of running bump-minimum-dependencies on a project."""

    name: str
    status: int | None
    log: list[str] = field(default_factory=list)
    diff: list[str] = field(default_factory=list)
    time: datetime | None = None

    @classmethod
    def read(cls, path: Path, stem: str = "bump") -> "_BumpResult":
        """Read the files that `_bump_project` wrote in ``path``.

        Use ``stem="bump.previous"`` for the previous run's files.
        """
        status_file = path / f"{stem}.status"
        log_file = path / f"{stem}.log"
        diff_file = path / f"{stem}.diff"
        return cls(
            name=path.name,
            status=int(status_file.read_text()) if status_file.exists() else None,
            log=log_file.read_text().splitlines() if log_file.exists() else [],
            diff=diff_file.read_text().splitlines() if diff_file.exists() else [],
            time=(
                datetime.fromtimestamp(log_file.stat().st_mtime, tz=UTC)
                if log_file.exists()
                else None
            ),
        )

    @property
    def warning_patterns(self) -> set[str]:
        """Return the patterns of the warning messages."""
        return {_message_pattern(message) for message in self.records("WARNING")}

    def records(self, level: str) -> list[str]:
        """Return the first line of each log record at ``level``."""
        return [
            match[2]
            for line in self.log
            if (match := _LOG_RECORD.match(line)) and match[1] == level
        ]

    @property
    def crash(self) -> str | None:
        """Return the last line of an uncaught exception's traceback."""
        if "Traceback (most recent call last):" not in self.log:
            return None
        return next((line for line in reversed(self.log) if line.strip()), "")

    @property
    def cli_error(self) -> str | None:
        """Return the error that the command line interface reported."""
        return next((line for line in self.log if line.startswith("Error: ")), None)

    @property
    def changed_lines(self) -> int:
        """Return the number of lines that the tool changed or added."""
        return sum(
            line.startswith("+") and not line.startswith("+++") for line in self.diff
        )

    @property
    def outcome(self) -> str:
        """Return a short description of the result."""
        if self.status is None:
            return "not run"
        if self.crash is not None:
            return "crashed"
        if self.cli_error is not None:
            return "CLI error"
        if self.status != 0:
            return "failed"
        return "updated" if self.changed_lines else "unchanged"


def _message_pattern(message: str) -> str:
    """Replace the parts of a log message that vary between packages.

    Examples
    --------
    >>> _message_pattern(
    ...     "[numpy] Cannot update `numpy` in the dependency group 'docs': "
    ...     "only 'numpy' 1.0b1 for Python 3.13."
    ... )
    "[PKG] Cannot update `…` in the …: only '…' N for Python N."
    >>> _message_pattern(
    ...     "[spin] There are 2 identical entries for spin in the dependency group "
    ...     "'dev' (`spin`), which uv add cannot update."
    ... )
    "[PKG] There are N identical entries for … in the dependency group '…' (`…`), which uv add cannot update."
    """
    for pattern, replacement in _MESSAGE_PATTERNS:
        message = pattern.sub(replacement, message)
    return message


def _changes(previous: _BumpResult, current: _BumpResult) -> list[str]:
    """Describe how a project's results changed since the previous run.

    Parameters
    ----------
    previous, current : _BumpResult
        The results of the previous run and of the latest run.

    Returns
    -------
    list of str
        Markdown list items, or an empty list when the results are the
        same or either run is missing.
    """
    if previous.status is None or current.status is None:
        return []
    details = []
    if previous.outcome != current.outcome or previous.status != current.status:
        details.append(
            f"outcome {previous.outcome} (exit status {previous.status}) → "
            f"{current.outcome} (exit status {current.status})"
        )
    if previous.diff != current.diff:
        details.append(
            f"changes differ ({previous.changed_lines} → {current.changed_lines} "
            "lines; compare `bump.previous.diff` with `bump.diff`)"
        )
    details += [
        f"new warning: {pattern}"
        for pattern in sorted(current.warning_patterns - previous.warning_patterns)
    ]
    details += [
        f"warning gone: {pattern}"
        for pattern in sorted(previous.warning_patterns - current.warning_patterns)
    ]
    if not details:
        return []
    times = " → ".join(
        f"{r.time:%Y-%m-%d %H:%M}" for r in (previous, current) if r.time
    )
    return [f"- {current.name} ({times} UTC):"] + [f"  - {d}" for d in details]


def _summarize_bumps(root: Path, max_projects: int = 8) -> str:
    """Summarize the results of `_bump_project` for each project in ``root``.

    Parameters
    ----------
    root : Path
        The directory with one subdirectory for each project.
    max_projects : int, default=8
        The most projects to name for each warning message pattern.

    Returns
    -------
    str
        The summary, in Markdown.
    """
    results = [
        _BumpResult.read(path)
        for path in sorted(root.iterdir(), key=lambda p: p.name.lower())
        if path.is_dir()
    ]
    lines = [
        "# Results of bump_pyproject",
        "",
        f"Written {datetime.now(UTC):%Y-%m-%d %H:%M} UTC for {len(results)} projects.",
        (
            "Each project's directory has the tool's output in `bump.log`, "
            "the changes in `bump.diff`, and the exit status in `bump.status`."
        ),
        "",
        "## Projects",
        "",
        "| Project | Outcome | Exit status | Lines changed | Warnings | Errors |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {r.name} | {r.outcome} | {'' if r.status is None else r.status} "
        f"| {r.changed_lines} | {len(r.records('WARNING'))} "
        f"| {len(r.records('ERROR'))} |"
        for r in results
    ]

    def section(title: str, items: list[str]) -> None:
        lines.extend(["", f"## {title}", ""])
        lines.extend(items or ["None."])

    section(
        "Crashed",
        [f"- {r.name}: `{r.crash}`" for r in results if r.crash is not None],
    )
    section(
        "CLI errors",
        [f"- {r.name}: {r.cli_error}" for r in results if r.cli_error is not None],
    )
    section(
        "Errors logged",
        [f"- {r.name}: {message}" for r in results for message in r.records("ERROR")],
    )

    projects_by_pattern: dict[str, list[str]] = defaultdict(list)
    for r in results:
        for message in r.records("WARNING"):
            projects_by_pattern[_message_pattern(message)].append(r.name)
    warning_lines = []
    for pattern, names in sorted(
        projects_by_pattern.items(), key=lambda item: (-len(item[1]), item[0])
    ):
        projects = sorted(set(names), key=str.lower)
        shown = ", ".join(projects[:max_projects])
        if len(projects) > max_projects:
            shown += f", and {len(projects) - max_projects} more"
        warning_lines.append(f"- **{len(names)}**: {pattern}\n  ({shown})")
    section("Warnings, by message", warning_lines)

    previous_results = {
        r.name: _BumpResult.read(root / r.name, stem="bump.previous") for r in results
    }
    section(
        "Changed since the previous run",
        [line for r in results for line in _changes(previous_results[r.name], r)],
    )

    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    nox.main()
