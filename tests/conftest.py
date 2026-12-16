"""
Serve PyPI responses from files recorded in ``tests/data/pypi/``.

Requests to the PyPI Simple API are answered from those files, so tests
give the same results no matter what is later uploaded to or yanked
from PyPI. A package that is not on PyPI is recorded as
``{"status": 404}``. Tests marked ``network`` make live requests instead.

To record new responses, such as for a new test case, run the tests
with the environment variable ``RECORD_PYPI`` set to a comma-separated
list of package names, such as ``RECORD_PYPI=numpy,scipy``. Only those
packages are recorded again. ``RECORD_PYPI=1`` records every package
that the tests request.
"""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import requests
from packaging.utils import canonicalize_name

from bump_minimum_dependencies.utils import version_from_pypi_filename

if TYPE_CHECKING:
    from packaging.version import Version

PYPI_DATA = Path(__file__).parent / "data" / "pypi"
SIMPLE_API = "https://pypi.org/simple/"
_FILE_KEYS = ("filename", "upload-time", "yanked")
_OPTIONAL_FILE_KEYS = ("requires-python",)


def pytest_configure(config: pytest.Config) -> None:
    """Register the ``network`` marker."""
    config.addinivalue_line(
        "markers", "network: test makes live requests to PyPI instead of using files"
    )


def recorded_response_path(name: str) -> Path:
    """Get the path of the recorded response for a package."""
    return PYPI_DATA / f"{canonicalize_name(name)}.json"


def _should_record(name: str, setting: str | None) -> bool:
    """
    Decide whether to record the response for a package, given the
    value of ``RECORD_PYPI``: ``1`` for every package, or a
    comma-separated list of package names, compared after normalization.
    """
    if not setting or setting == "0":
        return False
    if setting == "1":
        return True
    names = {canonicalize_name(n.strip()) for n in setting.split(",") if n.strip()}
    return canonicalize_name(name) in names


def _keep(file: dict[str, Any]) -> dict[str, Any]:
    """Keep only the keys of a file that the client uses."""
    kept = {k: file[k] for k in _FILE_KEYS}
    kept.update({k: file[k] for k in _OPTIONAL_FILE_KEYS if file.get(k)})
    return kept


def _trim(project_page: dict[str, Any]) -> dict[str, Any]:
    """
    Keep only the parts of a project page that the client uses.

    For each version, keep every wheel that is not yanked, so that the
    wheels available for a release can be tested, plus the earliest
    other file that is not yanked and the earliest yanked file. This
    keeps the earliest upload that is not yanked, which sets the
    release date in `make_version_to_files_dict`. Files with no valid
    version are dropped.
    """
    kept: dict[tuple[Version, bool, bool], list[dict[str, Any]]] = {}
    for file in project_page["files"]:
        version = version_from_pypi_filename(file["filename"], project_page["name"])
        if version is None:
            continue
        yanked = bool(file["yanked"])
        wheel = file["filename"].endswith(".whl") and not yanked
        key = (version, yanked, wheel)
        if wheel:
            kept.setdefault(key, []).append(_keep(file))
        elif key not in kept or file["upload-time"] < kept[key][0]["upload-time"]:
            kept[key] = [_keep(file)]

    files = sorted(
        (file for group in kept.values() for file in group),
        key=lambda file: (file["upload-time"], file["filename"]),
    )
    return {"name": project_page["name"], "files": files}


def _dump(project_page: dict[str, Any]) -> str:
    """Write one file per line, so that changes give readable diffs."""
    files = ",\n".join(json.dumps(file) for file in project_page["files"])
    return f'{{"name": {json.dumps(project_page["name"])}, "files": [\n{files}\n]}}\n'


def _response(url: str, recorded: dict[str, Any]) -> requests.Response:
    """
    Make a response from a recorded project page, or from
    ``{"status": 404}`` for a package that is not on PyPI.
    """
    response = requests.Response()
    response.url = url
    response.status_code = recorded.get("status", 200)
    if response.status_code == 404:  # ruff:ignore[PLR2004]
        response.reason = "Not Found"
    response._content = json.dumps(recorded).encode()  # ruff:ignore[SLF001]
    return response


@pytest.fixture(autouse=True)
def recorded_pypi(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Answer requests to the PyPI Simple API from recorded files."""
    if request.node.get_closest_marker("network"):
        yield
        return

    setting = os.environ.get("RECORD_PYPI")
    original_get = requests.Session.get

    def get(self: requests.Session, url: str, **kwargs: Any) -> requests.Response:  # ruff:ignore[ANN401]
        if not url.startswith(SIMPLE_API):
            return original_get(self, url, **kwargs)

        name = url.removeprefix(SIMPLE_API).strip("/")
        path = recorded_response_path(name)

        if _should_record(name, setting):
            response = original_get(self, url, **kwargs)
            if response.status_code == 404:  # ruff:ignore[PLR2004]
                path.write_text('{"status": 404}\n')
            else:
                response.raise_for_status()
                path.write_text(_dump(_trim(response.json())))

        if not path.exists():
            pytest.fail(
                f"No recorded PyPI response for {name!r} in {PYPI_DATA}. "
                f"Run the tests with RECORD_PYPI={canonicalize_name(name)} to record it."
            )

        return _response(url, json.loads(path.read_text()))

    monkeypatch.setattr(requests.Session, "get", get)
    yield
