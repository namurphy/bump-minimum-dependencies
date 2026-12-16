"""Test utils.py."""

import datetime as dt

import packaging.requirements
import packaging.version
import pytest
from packaging import requirements

from bump_minimum_dependencies import utils
from bump_minimum_dependencies.pypi import PyPIClient


@pytest.mark.parametrize(
    ("input_", "expected"),
    [
        ("ASTROPY>=3.0.0.0.0", "astropy>=3"),
        ("PyYAML>4.0.0,<5.0.0", "pyyaml>4,<5"),
        (packaging.version.Version("0.1.0"), "0.1"),
        (packaging.requirements.Requirement("a<0.6.0,>=0.3.0"), "a<0.6,>=0.3"),
    ],
)
def test_normalize_requirement_string(  # ruff:ignore[D103]
    input_: str | packaging.version.Version | requirements.Requirement,
    expected: str,
) -> None:
    result = utils.normalize_requirement_string(input_)
    assert result == expected


@pytest.mark.parametrize(
    ("filename", "package", "version"),
    [
        ("plasmapy-0.3.0.tar.gz", "plasmapy", "0.3.0"),
        (
            "bump_minimum_dependencies-0.1.1-py3-none-any.whl",
            "bump-minimum-dependencies",
            "0.1.1",
        ),
        (
            "bump_minimum_dependencies-0.1.1.tar.gz",
            "bump_minimum_dependencies",
            "0.1.1",
        ),
        ("pytz-2026.1.post1-py2.py3-none-any.whl", "pytz", "2026.1.post1"),
        ("pytz-2015.6-py2.py3-none-any.whl", "pytz", "2015.6"),
        ("pytz-2015.6.tar.bz2", "pytz", "2015.6"),
        ("pytz-2015.6.tar.gz", "pytz", "2015.6"),
        ("pytz-2015.6.zip", "pytz", "2015.6"),
        ("astropy-1.0.3-cp26-none-win32.whl", "astropy", "1.0.3"),
        ("astropy-1.1.post1.tar.gz", "astropy", "1.1.post1"),
        ("astropy-1.3-cp27-cp27m-manylinux1_x86_64.whl", "astropy", "1.3"),
        (
            "astropy-1.0.1-cp27-none-macosx_10_6_intel.macosx_10_9_intel.macosx_10_9_x86_64.macosx_10_10_intel.macosx_10_10_x86_64.whl",
            "astropy",
            "1.0.1",
        ),
        ("numpy-1.6.1.zip", "numpy", "1.6.1"),
        ("numpy-1.7.2.tar.gz", "numpy", "1.7.2"),
        ("numpy-1.10.0.post2.tar.gz", "numpy", "1.10.0.post2"),
        ("pip-8.1.1-py2.py3-none-any.whl", "pip", "8.1.1"),
        ("pip-26.1.2-py3-none-any.whl", "pip", "26.1.2"),
        ("numba-0.49.1rc1.tar.gz", "numba", "0.49.1rc1"),
        ("certifi-2025.10.5.tar.gz", "certifi", "2025.10.5"),
        (
            "zope_interface-7.0.1-cp312-cp312-win_amd64.whl",
            "zope.interface",
            "7.0.1",
        ),
        ("zope_interface-7.2.tar.gz", "zope.interface", "7.2"),
        ("zope.interface-6.0.tar.gz", "zope.interface", "6.0"),
        ("zope.interface-3.6.1.tar.bz2", "zope.interface", "3.6.1"),
        ("zope_interface-3.6.1.tar.bz2", "zope.interface", "3.6.1"),
        ("ruamel.yaml-0.18.6-py3-none-any.whl", "ruamel.yaml", "0.18.6"),
        ("Django-4.2.tar.gz", "django", "4.2"),
        ("typing_extensions-4.12.2.tar.gz", "typing-extensions", "4.12.2"),
    ],
)
def test_version_from_pypi_filename(filename: str, package: str, version: str) -> None:  # ruff:ignore[D103]
    result = utils.version_from_pypi_filename(filename, package)
    expected = packaging.version.Version(version)
    assert result == expected


prerelease = packaging.version.Version("0.1.0b2")
v010 = packaging.version.Version("0.1.0")
v011 = packaging.version.Version("0.1.1")
yanked_release = packaging.version.Version("0.2.0")


def test_make_version_to_release_date_dict_skip() -> None:  # ruff:ignore[D103]
    package = "bump-minimum-dependencies"

    response = PyPIClient().get_project(package)

    result = utils.make_version_to_release_date_dict(
        response,
        skip_prerelease=True,
        skip_yanked=True,
    )

    assert v010 in result
    assert v011 in result
    assert result[v010] == dt.date(2026, 8, 19)
    assert result[v011] == dt.date(2026, 8, 19)
    assert prerelease not in result
    assert yanked_release not in result


def test_make_version_to_release_date_dict_keep() -> None:  # ruff:ignore[D103]
    package = "bump-minimum-dependencies"

    response = PyPIClient().get_project(package)

    result = utils.make_version_to_release_date_dict(
        response,
        skip_prerelease=False,
        skip_yanked=False,
    )
    assert prerelease in result
    assert yanked_release in result
    assert result[prerelease] == dt.date(2026, 8, 8)
    assert result[yanked_release] == dt.date(2026, 8, 20)


def test_make_version_to_release_date_dict_certifi() -> None:  # ruff:ignore[D103]
    package = "certifi"
    response = PyPIClient().get_project(package)

    result = utils.make_version_to_release_date_dict(
        response,
        skip_prerelease=True,
        skip_yanked=True,
    )
    ver = packaging.version.Version("2025.10.5")
    assert ver in result


def test_make_version_to_files_dict() -> None:  # ruff:ignore[D103]
    response = {
        "name": "example",
        "files": [
            {
                "filename": "example-1.0.tar.gz",
                "upload-time": "2024-01-03T00:00:00Z",
                "yanked": False,
                "requires-python": "",
            },
            {
                "filename": "example-1.0-py3-none-any.whl",
                "upload-time": "2024-01-02T00:00:00Z",
                "yanked": False,
                "requires-python": ">=3.10",
            },
            {
                "filename": "example-1.0-cp310-cp310-win_amd64.whl",
                "upload-time": "2024-01-01T00:00:00Z",
                "yanked": "broken wheel",
            },
            {
                "filename": "example-1.1rc1-py3-none-any.whl",
                "upload-time": "2024-02-01T00:00:00Z",
                "yanked": False,
            },
        ],
    }
    result = utils.make_version_to_files_dict(response)
    assert result == {
        packaging.version.Version("1.0"): [
            utils.ReleaseFile(
                "example-1.0-py3-none-any.whl", dt.date(2024, 1, 2), ">=3.10"
            ),
            utils.ReleaseFile("example-1.0.tar.gz", dt.date(2024, 1, 3)),
        ]
    }
    assert utils.make_version_to_release_date_dict(response) == {
        packaging.version.Version("1.0"): dt.date(2024, 1, 2)
    }
    all_files = utils.make_version_to_files_dict(
        response, skip_prerelease=False, skip_yanked=False
    )
    assert [f.filename for f in all_files[packaging.version.Version("1.0")]] == [
        "example-1.0-cp310-cp310-win_amd64.whl",
        "example-1.0-py3-none-any.whl",
        "example-1.0.tar.gz",
    ]
    assert packaging.version.Version("1.1rc1") in all_files
