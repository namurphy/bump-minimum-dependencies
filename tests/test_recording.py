"""Test how PyPI responses are trimmed before they are recorded."""

from typing import Any

import pytest

from bump_minimum_dependencies import utils
from tests.conftest import _should_record, _trim

PROJECT_PAGE: dict[str, Any] = {
    "name": "example",
    "files": [
        {
            "filename": "example-1.0.tar.gz",
            "upload-time": "2024-01-02T00:00:00Z",
            "yanked": False,
            "requires-python": ">=3.10",
            "hashes": {"sha256": "0"},
            "size": 1,
        },
        {
            "filename": "example-1.0.zip",
            "upload-time": "2024-01-03T00:00:00Z",
            "yanked": False,
        },
        {
            "filename": "example-1.0-cp310-cp310-win_amd64.whl",
            "upload-time": "2024-01-04T00:00:00Z",
            "yanked": False,
            "requires-python": ">=3.10",
        },
        {
            "filename": "example-1.0-cp311-cp311-win_amd64.whl",
            "upload-time": "2024-01-05T00:00:00Z",
            "yanked": False,
            "requires-python": "",
        },
        {
            "filename": "example-1.0-cp312-cp312-win_amd64.whl",
            "upload-time": "2024-01-01T00:00:00Z",
            "yanked": True,
        },
        {
            "filename": "example-1.0-cp313-cp313-win_amd64.whl",
            "upload-time": "2024-01-06T00:00:00Z",
            "yanked": True,
        },
        {
            "filename": "README.txt",
            "upload-time": "2024-01-01T00:00:00Z",
            "yanked": False,
        },
    ],
}


def test_trim_keeps_wheels_and_earliest_other_files() -> None:  # ruff:ignore[D103]
    assert _trim(PROJECT_PAGE) == {
        "name": "example",
        "files": [
            {
                "filename": "example-1.0-cp312-cp312-win_amd64.whl",
                "upload-time": "2024-01-01T00:00:00Z",
                "yanked": True,
            },
            {
                "filename": "example-1.0.tar.gz",
                "upload-time": "2024-01-02T00:00:00Z",
                "yanked": False,
                "requires-python": ">=3.10",
            },
            {
                "filename": "example-1.0-cp310-cp310-win_amd64.whl",
                "upload-time": "2024-01-04T00:00:00Z",
                "yanked": False,
                "requires-python": ">=3.10",
            },
            {
                "filename": "example-1.0-cp311-cp311-win_amd64.whl",
                "upload-time": "2024-01-05T00:00:00Z",
                "yanked": False,
            },
        ],
    }


def test_trim_keeps_release_dates_and_wheels() -> None:  # ruff:ignore[D103]
    trimmed = _trim(PROJECT_PAGE)
    for skip_yanked in (True, False):
        assert utils.make_version_to_release_date_dict(
            trimmed, skip_yanked=skip_yanked
        ) == utils.make_version_to_release_date_dict(
            PROJECT_PAGE, skip_yanked=skip_yanked
        )
    wheels = {
        file.filename
        for files in utils.make_version_to_files_dict(trimmed).values()
        for file in files
        if file.is_wheel
    }
    assert wheels == {
        "example-1.0-cp310-cp310-win_amd64.whl",
        "example-1.0-cp311-cp311-win_amd64.whl",
    }


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        (None, False),
        ("", False),
        ("0", False),
        ("1", True),
        ("numpy", False),
        ("zope.interface", True),
        ("numpy,Zope_Interface", True),
        ("numpy, zope-interface ,", True),
    ],
)
def test_should_record(setting: str | None, expected: bool) -> None:  # ruff:ignore[D103,FBT001]
    assert _should_record("zope-interface", setting) is expected
