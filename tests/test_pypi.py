"""Test pypi.py."""

import datetime as dt
import json
from typing import Any

import pytest
import requests
from packaging.version import Version

from bump_minimum_dependencies.pypi import PyPIClient
from bump_minimum_dependencies.utils import ReleaseFile

PROJECT_PAGE: dict[str, Any] = {
    "name": "zope-interface",
    "files": [
        {
            "filename": "zope_interface-7.0.tar.gz",
            "upload-time": "2024-08-01T12:00:00.000000Z",
            "yanked": False,
        },
        {
            "filename": "zope_interface-7.0-cp312-cp312-win_amd64.whl",
            "upload-time": "2024-07-31T12:00:00.000000Z",
            "yanked": False,
            "requires-python": ">=3.8",
        },
        {
            "filename": "zope_interface-7.1b1.tar.gz",
            "upload-time": "2024-09-01T12:00:00.000000Z",
            "yanked": False,
        },
        {
            "filename": "zope_interface-7.1.tar.gz",
            "upload-time": "2024-10-01T12:00:00.000000Z",
            "yanked": True,
        },
    ],
}


class RecordingSession:
    """Record the URLs requested from a real session and fake the responses."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, status_code: int = 200) -> None:
        self.session = requests.Session()
        self.status_code = status_code
        self.urls: list[str] = []
        monkeypatch.setattr(self.session, "get", self.get)

    def get(self, url: str, **kwargs: Any) -> requests.Response:  # ruff:ignore[ANN401,ARG002]
        """Record the URL and return the project page."""
        self.urls.append(url)
        response = requests.Response()
        response.status_code = self.status_code
        response.url = url
        response._content = json.dumps(PROJECT_PAGE).encode()
        return response


def test_release_dates(monkeypatch: pytest.MonkeyPatch) -> None:  # ruff:ignore[D103]
    client = PyPIClient(session=RecordingSession(monkeypatch).session)
    assert client.release_dates("zope.interface") == {
        Version("7.0"): dt.date(2024, 7, 31)
    }


def test_release_dates_cached_by_normalized_name(  # ruff:ignore[D103]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = RecordingSession(monkeypatch)
    client = PyPIClient(session=session.session)
    for name in ("zope.interface", "Zope.Interface", "zope_interface"):
        client.release_dates(name)
    assert session.urls == ["https://pypi.org/simple/zope-interface/"]


def test_release_dates_returns_copy(monkeypatch: pytest.MonkeyPatch) -> None:  # ruff:ignore[D103]
    client = PyPIClient(session=RecordingSession(monkeypatch).session)
    client.release_dates("zope.interface").clear()
    assert client.release_dates("zope.interface")


def test_release_files(monkeypatch: pytest.MonkeyPatch) -> None:  # ruff:ignore[D103]
    client = PyPIClient(session=RecordingSession(monkeypatch).session)
    assert client.release_files("zope.interface") == {
        Version("7.0"): [
            ReleaseFile(
                "zope_interface-7.0-cp312-cp312-win_amd64.whl",
                dt.date(2024, 7, 31),
                ">=3.8",
            ),
            ReleaseFile("zope_interface-7.0.tar.gz", dt.date(2024, 8, 1)),
        ]
    }


def test_release_files_and_dates_share_one_request(  # ruff:ignore[D103]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = RecordingSession(monkeypatch)
    client = PyPIClient(session=session.session)
    client.release_files("zope.interface")
    client.release_dates("Zope.Interface")
    assert session.urls == ["https://pypi.org/simple/zope-interface/"]


def test_release_files_returns_copy(monkeypatch: pytest.MonkeyPatch) -> None:  # ruff:ignore[D103]
    client = PyPIClient(session=RecordingSession(monkeypatch).session)
    client.release_files("zope.interface")[Version("7.0")].clear()
    assert client.release_files("zope.interface")[Version("7.0")]


def test_index_url(monkeypatch: pytest.MonkeyPatch) -> None:  # ruff:ignore[D103]
    session = RecordingSession(monkeypatch)
    client = PyPIClient("https://example.org/simple/", session=session.session)
    client.release_dates("zope.interface")
    assert session.urls == ["https://example.org/simple/zope-interface/"]


def test_http_error_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:  # ruff:ignore[D103]
    session = RecordingSession(monkeypatch, status_code=404)
    client = PyPIClient(session=session.session)
    for _ in range(2):
        with pytest.raises(requests.HTTPError):
            client.release_dates("zope.interface")
    assert len(session.urls) == 2  # ruff:ignore[PLR2004]


@pytest.mark.network
def test_live_pypi() -> None:
    """Test the client against PyPI itself."""
    release_dates = PyPIClient().release_dates("bump-minimum-dependencies")
    assert release_dates[Version("0.1.0")] == dt.date(2026, 8, 19)


def test_excluded_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that prereleases and yanked releases are listed."""
    session = RecordingSession(monkeypatch)
    client = PyPIClient(session=session.session)
    assert client.excluded_versions("zope.interface") == (
        [Version("7.1b1")],
        [Version("7.1")],
    )
    client.release_dates("zope.interface")
    assert len(session.urls) == 1
