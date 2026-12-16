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

import shutil
import warnings
from pathlib import Path

import nox
import nox_uv
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

nox.options.default_venv_backend = "uv"

_HERE = Path(__file__).parent

supported_python_versions: tuple[str, ...] = ("3.13", "3.14", "3.15")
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


@nox_uv.session(python=supported_python_versions, uv_groups=["dev"])
def test(session: nox.Session) -> None:
    """Run tests."""
    session.run(
        "pytest",
        ".",
        "--tb=short",
        "--doctest-modules",
        "--doctest-continue-on-failure",
        *session.posargs,
    )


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

if pyprojects_dir.is_dir():
    projects = [
        nox.param(path, id=path.name)
        for path in pyprojects_dir.iterdir()
        if path.is_dir()
    ]
else:
    projects = []


@nox.session(python=maxpython)
@nox.parametrize("package", projects)
def bump_pyproject(session: nox.Session, package: str) -> None:
    """Bump pyproject.toml on downloaded public repositories.

    Before running this session, run the `download_pyprojects` session.
    """
    session.install(".")

    path = pyprojects_dir / package
    session.chdir(path)
    session.log(f"Project: {path.name}")
    shutil.copy2("pyproject.original.toml", "pyproject.toml")

    # nox points UV_PYTHON and UV_PROJECT_ENVIRONMENT at this session's
    # virtual environment, which would make `uv add` use its Python even
    # when the project's requires-python excludes it, so unset them.
    session.run(
        "bump-minimum-dependencies",
        *session.posargs,
        env={"UV_PYTHON": None, "UV_PROJECT_ENVIRONMENT": None},
    )

    # diff exits with 1 when the files differ and 0 when nothing was
    # updated, which is not a failure.
    session.run(
        "diff",
        "--context=0",
        "pyproject.original.toml",
        "pyproject.toml",
        external=True,
        success_codes=[0, 1],
    )


if __name__ == "__main__":
    nox.main()
