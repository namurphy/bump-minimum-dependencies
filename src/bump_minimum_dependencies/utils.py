"""Package utilities."""

__all__ = [
    "make_version_to_release_date_dict",
    "normalize_requirement_string",
    "version_from_pypi_filename",
]

import datetime as dt
import re

from packaging.requirements import Requirement
from packaging.utils import (
    InvalidSdistFilename,
    InvalidWheelFilename,
    parse_sdist_filename,
    parse_wheel_filename,
)
from packaging.version import InvalidVersion, Version

_pypi_upload_suffixes = (".bz2", ".tar", ".tar.bz2", ".tar.gz", ".tar.vz2", ".zip")


def normalize_requirement_string(
    v: str | Version | Requirement,
) -> str:
    """Remove trailing .0 suffixes and make package name lower-case."""
    v = str(v).strip().lower()

    if "~=" in v:  # since .0 suffixes matter for ~= specifiers
        return v

    while ".0," in v:
        v = v.replace(".0,", ",")

    while v.endswith(".0"):
        v = v.removesuffix(".0")

    return v


def _version_from_legacy_filename(
    filename: str,
    package_name: str,
) -> Version | None:
    """
    Get the version from the filename of an upload that is neither a
    wheel nor a standard sdist, such as a ``.tar.bz2`` file.
    """
    package_name = package_name.lower()
    ver = filename.lower().strip()
    for prefix in (package_name, re.sub(r"[-_.]+", "_", package_name)):
        if ver.startswith(prefix):
            ver = ver.removeprefix(prefix)
            break
    ver = ver.removeprefix("-")

    for suffix in _pypi_upload_suffixes:
        ver = ver.removesuffix(suffix)
    ver = ver.split("-")[0]
    try:
        return Version(ver)
    except InvalidVersion:
        return None


def version_from_pypi_filename(
    filename: str,
    package_name: str,
) -> Version | None:
    """
    Get the version of a release from the filename associated with a
    PyPI upload.

    Wheels and sdists are parsed with `packaging.utils`, which handles
    normalized project names like ``zope_interface`` for
    ``zope.interface``. Other filenames, and filenames that
    `packaging.utils` rejects, are parsed by stripping the package name
    and file extension.

    Parameters
    ----------
    filename : str
        The name of the file uploaded to PyPI.

    package_name : str
        The name of the package.

    Returns
    -------
    `~packaging.version.Version` or `None`
        The version of the release, or `None` if no valid version can
        be found.

    Examples
    --------
    >>> version_from_pypi_filename(
    ...     "zope_interface-7.0.1-cp312-cp312-win_amd64.whl", "zope.interface"
    ... )
    <Version('7.0.1')>
    """
    filename = filename.strip()
    try:
        if filename.endswith(".whl"):
            return parse_wheel_filename(filename)[1]
        if filename.endswith((".tar.gz", ".zip")):
            return parse_sdist_filename(filename)[1]
    except (InvalidSdistFilename, InvalidVersion, InvalidWheelFilename):
        pass

    return _version_from_legacy_filename(filename, package_name)


def make_version_to_release_date_dict(
    response: dict,
    *,
    skip_prerelease: bool = True,
    skip_yanked: bool = True,
) -> dict[Version, dt.date]:
    """
    Take a response from a requests query and create a dict that maps
    Version objects to date objects for when they were released.

    Prereleases and yanked releases are excluded from the lists by
    default, as well as releases that use non-standard version specifiers.
    """
    version_to_release_dates: dict[Version, dt.date] = {}

    for file in response["files"]:
        version = version_from_pypi_filename(
            filename=file["filename"],
            package_name=response["name"],
        )

        if version is None:
            continue

        if skip_prerelease and version.is_prerelease:
            continue

        if skip_yanked and file["yanked"]:
            continue

        date_string: str = file["upload-time"].split("T")[0]
        release_date: dt.date = dt.datetime.strptime(  # ruff:ignore[DTZ007]
            date_string,
            "%Y-%m-%d",
        ).date()

        if version not in version_to_release_dates:
            version_to_release_dates[version] = release_date
        else:
            version_to_release_dates[version] = min(
                version_to_release_dates[version], release_date
            )

    return version_to_release_dates
