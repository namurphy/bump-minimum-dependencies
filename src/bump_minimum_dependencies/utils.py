"""Package utilities."""

__all__ = [
    "ReleaseFile",
    "make_version_to_files_dict",
    "make_version_to_release_date_dict",
    "normalize_requirement_string",
    "version_from_pypi_filename",
]

import datetime as dt
import re
from dataclasses import dataclass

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


@dataclass(frozen=True)
class ReleaseFile:
    """
    A file uploaded to a package index for one release.

    Parameters
    ----------
    filename : str
        The name of the file, such as a wheel or an sdist.

    upload_date : `~datetime.date`
        The date the file was uploaded, in UTC.

    requires_python : str or `None`, optional
        The ``Requires-Python`` metadata of the file as given by the
        index, or `None` if the index gives none.

    Examples
    --------
    >>> import datetime as dt
    >>> ReleaseFile("example-1.0-py3-none-any.whl", dt.date(2024, 1, 1)).is_wheel
    True
    """

    filename: str
    upload_date: dt.date
    requires_python: str | None = None

    @property
    def is_wheel(self) -> bool:
        """`True` if the file is a wheel."""
        return self.filename.endswith(".whl")


def make_version_to_files_dict(
    response: dict,
    *,
    skip_prerelease: bool = True,
    skip_yanked: bool = True,
) -> dict[Version, list[ReleaseFile]]:
    """
    Group the files on a project page of the Simple Repository API by
    the version of the release they belong to.

    Parameters
    ----------
    response : dict
        The decoded JSON project page, with ``name`` and ``files`` keys.

    skip_prerelease : bool, optional
        If `True`, leave out the files of prereleases.

    skip_yanked : bool, optional
        If `True`, leave out yanked files.

    Returns
    -------
    dict of `~packaging.version.Version` to list of `ReleaseFile`
        The files of each version, sorted by upload date. Files with
        no valid version are left out.

    Examples
    --------
    >>> response = {
    ...     "name": "example",
    ...     "files": [
    ...         {
    ...             "filename": "example-1.0.tar.gz",
    ...             "upload-time": "2024-01-02T00:00:00Z",
    ...             "yanked": False,
    ...             "requires-python": ">=3.10",
    ...         },
    ...         {
    ...             "filename": "example-1.0-py3-none-any.whl",
    ...             "upload-time": "2024-01-01T00:00:00Z",
    ...             "yanked": False,
    ...         },
    ...     ],
    ... }
    >>> [f.filename for f in make_version_to_files_dict(response)[Version("1.0")]]
    ['example-1.0-py3-none-any.whl', 'example-1.0.tar.gz']
    """
    version_to_files: dict[Version, list[ReleaseFile]] = {}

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
        upload_date: dt.date = dt.datetime.strptime(  # ruff:ignore[DTZ007]
            date_string,
            "%Y-%m-%d",
        ).date()

        version_to_files.setdefault(version, []).append(
            ReleaseFile(
                filename=file["filename"],
                upload_date=upload_date,
                requires_python=file.get("requires-python") or None,
            )
        )

    for files in version_to_files.values():
        files.sort(key=lambda f: f.upload_date)

    return version_to_files


def make_version_to_release_date_dict(
    response: dict,
    *,
    skip_prerelease: bool = True,
    skip_yanked: bool = True,
) -> dict[Version, dt.date]:
    """
    Take a response from a requests query and create a dict that maps
    Version objects to date objects for when they were released.

    The release date of a version is the date of its earliest upload.
    Prereleases and yanked releases are excluded from the lists by
    default, as well as releases that use non-standard version specifiers.
    """
    return {
        version: min(file.upload_date for file in files)
        for version, files in make_version_to_files_dict(
            response,
            skip_prerelease=skip_prerelease,
            skip_yanked=skip_yanked,
        ).items()
    }
