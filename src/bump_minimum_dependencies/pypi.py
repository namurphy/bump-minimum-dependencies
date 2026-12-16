"""Retrieve release information from a package index."""

__all__ = ["DEFAULT_INDEX_URL", "PyPIClient"]

import datetime as dt
from typing import Any

import requests
from packaging.utils import NormalizedName, canonicalize_name
from packaging.version import Version

from bump_minimum_dependencies import utils
from bump_minimum_dependencies.logging import logger, package_prefix

DEFAULT_INDEX_URL = "https://pypi.org/simple"


class PyPIClient:
    """
    A client for the Simple Repository API of a package index.

    The client reuses one HTTP session and caches the files of each
    release of each package, so a package listed in several categories
    of dependencies is only fetched once.

    Parameters
    ----------
    index_url : str, optional
        The base URL of the Simple Repository API.

    session : `requests.Session`, optional
        The HTTP session to use. A new one is created if not provided.

    timeout : float, optional
        The timeout for each request, in seconds.

    Examples
    --------
    >>> client = PyPIClient()
    >>> client.project_url("Zope.Interface")
    'https://pypi.org/simple/zope-interface/'
    """

    def __init__(
        self,
        index_url: str = DEFAULT_INDEX_URL,
        *,
        session: requests.Session | None = None,
        timeout: float = 10,
    ) -> None:
        self.index_url: str = index_url.rstrip("/")
        self.session: requests.Session = (
            session if session is not None else requests.Session()
        )
        self.timeout: float = timeout
        self._release_files: dict[
            NormalizedName, dict[Version, list[utils.ReleaseFile]]
        ] = {}
        self._excluded_versions: dict[
            NormalizedName, tuple[list[Version], list[Version]]
        ] = {}

    def project_url(self, name: str) -> str:
        """
        Get the URL of the project page for a package.

        Parameters
        ----------
        name : str
            The name of the package.

        Returns
        -------
        str
            The URL of the project page, using the normalized name.
        """
        return f"{self.index_url}/{canonicalize_name(name)}/"

    def get_project(self, name: str) -> dict[str, Any]:
        """
        Fetch the JSON project page for a package, without caching.

        Parameters
        ----------
        name : str
            The name of the package.

        Returns
        -------
        dict
            The decoded JSON response.

        Raises
        ------
        requests.HTTPError
            If the index returns an error status, such as 404 for a
            package that does not exist.

        requests.exceptions.JSONDecodeError
            If the response is not valid JSON.
        """
        url = self.project_url(name)
        logger.debug(f"{package_prefix(name)} Retrieving package metadata from {url}")
        response = self.session.get(
            url,
            headers={"Accept": "application/vnd.pypi.simple.v1+json"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    def release_files(self, name: str) -> dict[Version, list[utils.ReleaseFile]]:
        """
        Get the files uploaded for each version of a package.

        Prereleases and yanked files are excluded. Results are cached
        by normalized package name; failed requests are not cached.

        Parameters
        ----------
        name : str
            The name of the package.

        Returns
        -------
        dict of `~packaging.version.Version` to list of `~bump_minimum_dependencies.utils.ReleaseFile`
            The files of each version, sorted by upload date. This is a
            copy, so changing it does not change the cache.

        Raises
        ------
        requests.HTTPError
            If the index returns an error status.

        requests.exceptions.JSONDecodeError
            If the response is not valid JSON.
        """
        key = canonicalize_name(name)
        if key not in self._release_files:
            response = self.get_project(name)
            release_files = utils.make_version_to_files_dict(
                response=response,
                skip_yanked=True,
                skip_prerelease=True,
            )
            every_version = utils.make_version_to_files_dict(
                response=response,
                skip_yanked=False,
                skip_prerelease=False,
            )
            self._excluded_versions[key] = (
                sorted(v for v in every_version if v.is_prerelease),
                sorted(
                    v
                    for v in every_version
                    if not v.is_prerelease and v not in release_files
                ),
            )
            self._release_files[key] = release_files
        return {
            version: list(files) for version, files in self._release_files[key].items()
        }

    def excluded_versions(self, name: str) -> tuple[list[Version], list[Version]]:
        """
        Get the versions of a package that `release_files` leaves out.

        This uses the same cache as `release_files`.

        Parameters
        ----------
        name : str
            The name of the package.

        Returns
        -------
        prereleases : list of `~packaging.version.Version`
            The prereleases, sorted, including yanked ones.

        yanked : list of `~packaging.version.Version`
            The other versions whose files are all yanked, sorted.

        Raises
        ------
        requests.HTTPError
            If the index returns an error status.

        requests.exceptions.JSONDecodeError
            If the response is not valid JSON.
        """
        self.release_files(name)
        # A subclass that overrides release_files may not fill the cache.
        prereleases, yanked = self._excluded_versions.get(
            canonicalize_name(name), ([], [])
        )
        return list(prereleases), list(yanked)

    def release_dates(self, name: str) -> dict[Version, dt.date]:
        """
        Get the release date of each version of a package.

        The release date of a version is the date of its earliest
        upload that is not yanked. Prereleases and yanked releases are
        excluded. This uses the same cache as `release_files`.

        Parameters
        ----------
        name : str
            The name of the package.

        Returns
        -------
        dict of `~packaging.version.Version` to `~datetime.date`
            The date each version was first uploaded.

        Raises
        ------
        requests.HTTPError
            If the index returns an error status.

        requests.exceptions.JSONDecodeError
            If the response is not valid JSON.
        """
        return {
            version: min(file.upload_date for file in files)
            for version, files in self.release_files(name).items()
        }
