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

    The client reuses one HTTP session and caches the release dates of
    each package, so a package listed in several categories of
    dependencies is only fetched once.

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
        self._release_dates: dict[NormalizedName, dict[Version, dt.date]] = {}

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

    def release_dates(self, name: str) -> dict[Version, dt.date]:
        """
        Get the release date of each version of a package.

        Prereleases and yanked releases are excluded. Results are
        cached by normalized package name; failed requests are not
        cached.

        Parameters
        ----------
        name : str
            The name of the package.

        Returns
        -------
        dict of `~packaging.version.Version` to `~datetime.date`
            The date each version was first uploaded. This is a copy,
            so changing it does not change the cache.

        Raises
        ------
        requests.HTTPError
            If the index returns an error status.

        requests.exceptions.JSONDecodeError
            If the response is not valid JSON.
        """
        key = canonicalize_name(name)
        if key not in self._release_dates:
            self._release_dates[key] = utils.make_version_to_release_date_dict(
                response=self.get_project(name),
                skip_yanked=True,
                skip_prerelease=True,
            )
        return dict(self._release_dates[key])
