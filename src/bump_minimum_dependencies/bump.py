"""Core functionality for bumping dependencies."""

__all__ = [
    "BumpMinimumDependencies",
    "BumpReport",
    "BumpSinglePackage",
    "Category",
    "InvalidSelectionError",
    "NoSupportedReleasesError",
    "PlannedBump",
    "SkippedRequirement",
    "UnsupportedFileError",
    "combine_requirements",
    "get_new_requirement_for_package",
    "requirement_already_included",
    "select_minimum_version",
]

import contextlib
import dataclasses
import datetime as dt
import functools
import operator
import shlex
import shutil
import subprocess
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from http import HTTPStatus
from pathlib import Path
from typing import Literal, Self, TypedDict

import click
import packaging.specifiers
import requests
from dep_logic.specifiers import parse_version_specifier
from packaging.requirements import Requirement
from packaging.utils import NormalizedName, canonicalize_name
from packaging.version import Version
from rich.markup import escape
from rich.table import Table
from uv import find_uv_bin

from bump_minimum_dependencies import utils
from bump_minimum_dependencies.config import TOOL_TABLE
from bump_minimum_dependencies.exit_status import ExitStatus
from bump_minimum_dependencies.inputs import Inputs
from bump_minimum_dependencies.logging import log_uv_command, logger, package_prefix
from bump_minimum_dependencies.pypi import PyPIClient
from bump_minimum_dependencies.pyproject import PyProject
from bump_minimum_dependencies.wheels import (
    WheelTarget,
    allows_python,
    has_only_pure_wheels,
    lowest_python_version,
    missing_wheel_targets,
    targets_for_marker,
    wheel_targets,
)


class NoReleasesError(Exception):
    """When no releases of a package can be identified."""


class NoSupportedReleasesError(Exception):
    """
    When no release of a package supports the lowest version of Python
    that the project supports.
    """


class InvalidSelectionError(ValueError):
    """
    When the selected dependency groups or extras are inconsistent
    with `pyproject.toml` or with each other.
    """


class UnsupportedFileError(ValueError):
    """When the file to update is not named ``pyproject.toml``."""


class BrokenSpecifierError(Exception):
    """
    When a specifier coming out of dep_logic is invalid.

    This is used when there is a `||` in the specifier set related to
    multiple `!=` specifiers.
    """


_MANY_MICRO_RELEASES = 25


def _minor_releases(
    versions: Iterable[Version],
    *,
    prefix: str = "",
) -> list[Version]:
    """
    Get the first release of each epoch/major/minor triple.

    A minor series whose earliest release is a post-release is skipped.

    Parameters
    ----------
    versions : iterable of `~packaging.version.Version`
        Released versions of a package.

    prefix : str, optional
        A prefix for log messages, usually from
        `~bump_minimum_dependencies.logging.package_prefix`.

    Returns
    -------
    list of `~packaging.version.Version`
        The first release of each minor series, sorted.

    Examples
    --------
    >>> versions = [Version(v) for v in ["1.0.1", "1.0.2", "1.1.0", "1.1.3"]]
    >>> _minor_releases(versions)
    [<Version('1.0.1')>, <Version('1.1.0')>]

    A version with more than three parts can be the first release of
    its minor series.

    >>> versions = [Version(v) for v in ["4.10.0.82", "4.10.0.84", "4.11.0.86"]]
    >>> _minor_releases(versions)
    [<Version('4.10.0.82')>, <Version('4.11.0.86')>]
    """
    released_versions = sorted(versions)
    epoch_major_minor_to_micros: dict[tuple[int, int, int], set[int]] = {}
    first_releases: dict[tuple[int, int, int], Version] = {}

    for version in released_versions:
        key = (version.epoch, version.major, version.minor)
        if key not in epoch_major_minor_to_micros:
            if version.post is not None:
                logger.info(f"{prefix} Skipping post release: {version!s}")
                continue
            epoch_major_minor_to_micros[key] = {version.micro}
            first_releases[key] = version
        else:
            epoch_major_minor_to_micros[key].add(version.micro)

    result: list[Version] = []
    for (epoch, major, minor), micros in epoch_major_minor_to_micros.items():
        version = Version(f"{epoch}!{major}.{minor}.{min(micros)}")
        if version in released_versions:
            result.append(version)
        else:
            # Versions with more than three parts, like 4.11.0.86, have
            # no release with just the first three.
            first_release = first_releases[(epoch, major, minor)]
            logger.debug(
                f"{prefix} Reconstructed version {version} not found in "
                f"released versions, so using {first_release}.",
            )
            result.append(first_release)

    return sorted(result)


def _last_release_before(
    releases: Mapping[Version, dt.date],
    date: dt.date,
) -> Version:
    """
    Get the newest release made on or before a date.

    Parameters
    ----------
    releases : mapping of `~packaging.version.Version` to `~datetime.date`
        The release date of each version.

    date : `~datetime.date`
        The latest allowed release date.

    Returns
    -------
    `~packaging.version.Version`
        The newest version released on or before ``date``, or ``0`` if
        there is none.

    Examples
    --------
    >>> import datetime as dt
    >>> releases = {
    ...     Version("1.0"): dt.date(2020, 1, 1),
    ...     Version("1.1"): dt.date(2021, 1, 1),
    ... }
    >>> _last_release_before(releases, dt.date(2020, 6, 1))
    <Version('1.0')>
    """
    return max(
        (version for version, release_date in releases.items() if release_date <= date),
        default=Version("0"),
    )


def _adjust_micro(
    minimum_minor_version: Version,
    releases: Mapping[Version, dt.date],
    drop_date: dt.date,
    *,
    prefix: str = "",
) -> Version:
    """
    Bump the micro version of a minimum version when appropriate.

    The minimum is raised to the last release on or before
    ``drop_date`` when that release is newer and either its micro
    version is at least 25 or the minimum version is pre-1.0 (with no
    epoch).

    Parameters
    ----------
    minimum_minor_version : `~packaging.version.Version`
        The minimum version chosen from the minor releases.

    releases : mapping of `~packaging.version.Version` to `~datetime.date`
        The release date of each version.

    drop_date : `~datetime.date`
        Releases made before this date are dropped.

    prefix : str, optional
        A prefix for log messages.

    Returns
    -------
    `~packaging.version.Version`
        The adjusted minimum version.

    Examples
    --------
    >>> import datetime as dt
    >>> releases = {
    ...     Version("0.3.0"): dt.date(2020, 1, 1),
    ...     Version("0.3.4"): dt.date(2020, 6, 1),
    ... }
    >>> _adjust_micro(Version("0.3.0"), releases, dt.date(2021, 1, 1))
    <Version('0.3.4')>
    """
    minimum_micro_version = _last_release_before(releases, drop_date)

    if minimum_minor_version >= minimum_micro_version:
        return minimum_minor_version

    def log_switch(reason: str) -> None:
        minor_date = releases[minimum_minor_version].isoformat()
        micro_date = releases[minimum_micro_version].isoformat()
        logger.info(
            f"{prefix} Bumping micro version from "
            f"{minimum_minor_version!s} ({minor_date}) to "
            f"{minimum_micro_version!s} ({micro_date}) {reason}."
        )

    if minimum_micro_version.micro >= _MANY_MICRO_RELEASES:
        log_switch("because of large number of micro releases")
        return minimum_micro_version

    if minimum_minor_version.major >= 1 or minimum_minor_version.epoch > 0:
        return minimum_minor_version

    log_switch("due to pre-1.0 release number")
    return minimum_micro_version


def _select_by_date(
    releases: Mapping[Version, dt.date],
    *,
    drop_date: dt.date,
    cooldown_date: dt.date,
    prefix: str = "",
) -> Version:
    """
    Select the new minimum version of a package from its release dates
    alone. See `select_minimum_version`.
    """
    minors = _minor_releases(releases, prefix=prefix)

    if not minors:
        if not releases:
            msg = "No releases to choose from."
        else:
            msg = (
                f"No minor series could be identified from the {len(releases)} "
                f"releases (newest {max(releases)!s})."
            )
        raise NoReleasesError(msg)

    minors_in_window: list[Version] = []
    minors_before_drop_date: list[Version] = []

    for minor_release in minors:
        release_date = releases[minor_release]
        if drop_date <= release_date < cooldown_date:
            minors_in_window.append(minor_release)
        elif release_date < drop_date:
            minors_before_drop_date.append(minor_release)

    if not minors_in_window:
        logger.debug(
            f"{prefix} No supported releases after drop date and before cooldown date.",
        )

    if not minors_before_drop_date:
        logger.debug(
            f"{prefix} No releases prior to drop date ({drop_date.isoformat()}).",
        )

    if not minors_in_window and not minors_before_drop_date:
        logger.debug(f"{prefix} First release is during the cooldown period.")
        return min(releases)

    new_minimum_version = min(
        minors_in_window,
        default=max(minors_before_drop_date, default=min(minors)),
    )
    new_minimum_version = _adjust_micro(
        new_minimum_version, releases, drop_date, prefix=prefix
    )

    logger.info(
        f"{prefix} New minimum version: {new_minimum_version!s} "
        f"({releases[new_minimum_version].isoformat()})",
    )

    return new_minimum_version


@contextlib.contextmanager
def _logging_disabled() -> Generator[None]:
    """Disable the logger temporarily."""
    disabled = logger.disabled
    logger.disabled = True
    try:
        yield
    finally:
        logger.disabled = disabled


def select_minimum_version(
    releases: Mapping[Version, dt.date],
    *,
    drop_date: dt.date,
    cooldown_date: dt.date,
    prefix: str = "",
    missing_wheels: Callable[[Version], Sequence[object]] | None = None,
) -> Version:
    """
    Select the new minimum version of a package from its release dates.

    The new minimum is the oldest minor release made on or after
    ``drop_date`` and before ``cooldown_date``. When there is none, it
    is the newest minor release made before ``drop_date``. When every
    minor release was made on or after ``cooldown_date``, it is the
    earliest release. Except in the last case, the micro version may
    then be raised by `_adjust_micro`.

    When ``missing_wheels`` is given, releases without the wheels
    needed are left out before selecting, so a minor series starts at
    its first release with wheels. Targets that no release has wheels
    for are not checked. When no release has wheels for all of the
    other targets, wheels are not checked at all.
    A warning is logged when this selects a release made on or after
    ``cooldown_date``, but the selection without wheels would not have.

    Parameters
    ----------
    releases : mapping of `~packaging.version.Version` to `~datetime.date`
        The release date of each version, excluding prereleases and
        yanked releases.

    drop_date : `~datetime.date`
        Minor releases made before this date are dropped when possible.

    cooldown_date : `~datetime.date`
        Minor releases made on or after this date are not chosen when
        an older one is available.

    prefix : str, optional
        A prefix for log messages.

    missing_wheels : callable, optional
        A function that returns the wheel targets, such as
        `~bump_minimum_dependencies.wheels.WheelTarget` objects, that a
        version has no wheels for; a version has the wheels needed when
        it returns an empty sequence. If not given, wheels are not
        checked.

    Returns
    -------
    `~packaging.version.Version`
        The new minimum version.

    Raises
    ------
    NoReleasesError
        If no minor releases can be identified.

    Examples
    --------
    >>> import datetime as dt
    >>> releases = {
    ...     Version("1.0"): dt.date(2020, 1, 1),
    ...     Version("1.1"): dt.date(2021, 1, 1),
    ...     Version("1.1.1"): dt.date(2021, 2, 1),
    ...     Version("1.2"): dt.date(2022, 1, 1),
    ... }
    >>> select_minimum_version(
    ...     releases,
    ...     drop_date=dt.date(2020, 6, 1),
    ...     cooldown_date=dt.date(2021, 6, 1),
    ... )
    <Version('1.1.0')>

    When only 1.1.1 and later have wheels, the 1.1 series starts at
    1.1.1:

    >>> select_minimum_version(
    ...     releases,
    ...     drop_date=dt.date(2020, 6, 1),
    ...     cooldown_date=dt.date(2021, 6, 1),
    ...     missing_wheels=lambda v: [] if v >= Version("1.1.1") else ["linux"],
    ... )
    <Version('1.1.1')>
    """
    if missing_wheels is not None:
        missing_wheels = _ignoring_uncovered_targets(
            releases, missing_wheels, prefix=prefix
        )

    if missing_wheels is not None:
        with _logging_disabled():
            unchecked = _select_by_date(
                releases,
                drop_date=drop_date,
                cooldown_date=cooldown_date,
                prefix=prefix,
            )
        if missing := missing_wheels(unchecked):
            logger.info(
                f"{prefix} Skipping {unchecked!s}, which has no wheels for "
                f"{', '.join(str(target) for target in missing)}."
            )
        with_wheels = {
            version: release_date
            for version, release_date in releases.items()
            if not missing_wheels(version)
        }
        selected = _select_by_date(
            with_wheels, drop_date=drop_date, cooldown_date=cooldown_date, prefix=prefix
        )
        if releases[unchecked] < cooldown_date <= releases[selected]:
            logger.warning(
                f"{prefix} Selecting {selected!s} ({releases[selected].isoformat()}), "
                f"which is in the cooldown period that starts on "
                f"{cooldown_date.isoformat()}, since no earlier release has wheels "
                f"for all wheel targets."
            )
        return selected

    return _select_by_date(
        releases, drop_date=drop_date, cooldown_date=cooldown_date, prefix=prefix
    )


def _ignoring_uncovered_targets(
    releases: Iterable[Version],
    missing_wheels: Callable[[Version], Sequence[object]],
    *,
    prefix: str = "",
) -> Callable[[Version], Sequence[object]] | None:
    """
    Leave out of a wheel check the targets that no release has wheels for.

    Parameters
    ----------
    releases : iterable of `~packaging.version.Version`
        The versions to check.

    missing_wheels : callable
        A function that returns the wheel targets that a version has no
        wheels for. See `select_minimum_version`.

    prefix : str, optional
        A prefix for log messages.

    Returns
    -------
    callable or `None`
        A function like ``missing_wheels`` that leaves out the targets
        that no release has wheels for, or `None` when wheels need not
        or cannot be checked: when no release has wheels for any target,
        or none has wheels for all of the remaining targets.

    Examples
    --------
    >>> releases = [Version("1.0"), Version("1.1")]
    >>> missing = {Version("1.0"): ["linux", "windows"], Version("1.1"): ["windows"]}
    >>> check = _ignoring_uncovered_targets(releases, missing.__getitem__)
    >>> check(Version("1.0"))
    ['linux']
    >>> check(Version("1.1"))
    []
    """
    missing_by_release = {version: missing_wheels(version) for version in releases}
    first_missing = next(iter(missing_by_release.values()), ())
    uncovered = [
        target
        for target in first_missing
        if all(target in missing for missing in missing_by_release.values())
    ]
    remaining = {
        version: [target for target in missing if target not in uncovered]
        for version, missing in missing_by_release.items()
    }

    names = ", ".join(str(target) for target in uncovered)
    without_check = "Selecting the minimum version without checking for wheels."
    if not any(remaining.values()):
        if uncovered:
            logger.warning(
                f"{prefix} No release has wheels for {names}. {without_check}"
            )
        return None
    if all(remaining.values()):
        logger.warning(
            f"{prefix} No release has wheels for all wheel targets. {without_check}"
        )
        return None
    if uncovered:
        logger.warning(
            f"{prefix} No release has wheels for {names}, so wheels are checked "
            f"only for the other targets."
        )
    return remaining.__getitem__


def _name_in(name: str, names: Iterable[str]) -> bool:
    """
    Return `True` if a package name matches any of ``names`` after
    normalization as in PEP 503.

    Examples
    --------
    >>> _name_in("Typing_Extensions", {"typing-extensions"})
    True
    """
    return canonicalize_name(name) in {canonicalize_name(n) for n in names}


class BumpSinglePackage:
    """
    A class used to bump minimum dependencies for a Python package.

    Parameters
    ----------
    name : str
        The name of the package.

    inputs : bump_minimum_dependencies.inputs.Inputs

    client : `~bump_minimum_dependencies.pypi.PyPIClient`, optional
        The client used to fetch release information. A new client is
        created if not provided; pass a shared one to reuse its cache.

    wheel_targets : sequence of `~bump_minimum_dependencies.wheels.WheelTarget`, optional
        The targets that a release needs wheels for. Required if
        ``inputs.require_wheels`` is `True`.

    lowest_python : tuple of int, optional
        The lowest minor version of Python that the project supports,
        such as ``(3, 11)``. If given, releases whose ``Requires-Python``
        excludes it are left out. Upper bounds in ``Requires-Python``
        are ignored, as uv does.

    Raises
    ------
    NoReleasesError
        If the package has no releases other than prereleases and yanked
        releases. The message says which of those it has.

    NoSupportedReleasesError
        If the package has releases, but none supports ``lowest_python``.
    """

    def __init__(
        self,
        name: str,
        inputs: Inputs,
        *,
        client: PyPIClient | None = None,
        wheel_targets: Sequence[WheelTarget] | None = None,
        lowest_python: tuple[int, int] | None = None,
    ) -> None:
        self.name = name
        self.client: PyPIClient = client if client is not None else PyPIClient()
        self.versions_to_release_dates: dict[Version, dt.date] = (
            self.client.release_dates(name)
        )
        if not self.versions_to_release_dates:
            raise NoReleasesError(self._no_releases_reason())
        self.inputs = inputs
        self.wheel_targets: Sequence[WheelTarget] | None = wheel_targets
        if lowest_python is not None:
            self.versions_to_release_dates = self._supporting_python(lowest_python)

    def _supporting_python(
        self, lowest_python: tuple[int, int]
    ) -> dict[Version, dt.date]:
        """
        Get the release dates of the versions with a file whose
        ``Requires-Python`` lower bounds allow ``lowest_python``.
        """
        files = self.client.release_files(self.name)
        supported = {
            version: release_date
            for version, release_date in self.versions_to_release_dates.items()
            if any(
                allows_python(
                    file.requires_python, lowest_python, ignore_upper_bounds=True
                )
                for file in files.get(version, [])
            )
        }
        excluded = sorted(set(self.versions_to_release_dates) - set(supported))
        python = ".".join(str(n) for n in lowest_python)

        if excluded and not supported:
            msg = (
                f"No release supports Python {python}, the lowest version "
                f"allowed by project.requires-python."
            )
            raise NoSupportedReleasesError(msg)

        if excluded:
            logger.info(
                f"{self.prefix} Leaving out {len(excluded)} releases whose "
                f"Requires-Python excludes Python {python} (oldest "
                f"{excluded[0]!s}, newest {excluded[-1]!s})."
            )

        return supported

    def _no_releases_reason(self) -> str:
        """Explain why the package has no releases to choose from."""
        prereleases, yanked = self.client.excluded_versions(self.name)
        if not prereleases and not yanked:
            return "PyPI lists no releases of this package."
        excluded = [
            f"{kind}: {len(versions)}, newest {versions[-1]!s}"
            for kind, versions in (("prereleases", prereleases), ("yanked", yanked))
            if versions
        ]
        return (
            "PyPI lists only prereleases and yanked releases, which are not "
            f"considered ({'; '.join(excluded)})."
        )

    @property
    def prefix(self) -> str:
        """The package prefix for log messages."""
        return package_prefix(self.name)

    @functools.cached_property
    def response_from_pypi(self) -> dict:
        """
        Representation of JSON file from PyPI.

        This makes a new request; release dates are taken from the
        client's cache instead.
        """
        return self.client.get_project(self.name)

    @functools.cached_property
    def released_versions(self) -> list[Version]:
        """The versions of all releases."""
        return sorted(self.versions_to_release_dates)

    @functools.cached_property
    def minor_releases(self) -> list[Version]:
        """The first release of each major/minor pair."""
        return _minor_releases(self.versions_to_release_dates, prefix=self.prefix)

    @functools.cached_property
    def last_release_before_drop_date(self) -> Version:
        """Get the Version for the last release prior to the drop date."""
        return _last_release_before(
            self.versions_to_release_dates, self.inputs.drop_date
        )

    def adjust_micro(self, minimum_minor_version: Version) -> Version:
        """
        Drop older micro releases when the major/minor release numbers
        are too low, in particular when there have been a large number
        of micro releases.

        See `~bump_minimum_dependencies.bump._adjust_micro`.
        """
        return _adjust_micro(
            minimum_minor_version,
            self.versions_to_release_dates,
            self.inputs.drop_date,
            prefix=self.prefix,
        )

    @functools.cached_property
    def _files(self) -> dict[Version, list[utils.ReleaseFile]]:
        """The files of each release."""
        return self.client.release_files(self.name)

    def missing_wheel_targets(self, version: Version) -> list[WheelTarget]:
        """
        Get the ``wheel_targets`` that a release has no wheel for.

        Raises
        ------
        ValueError
            If ``wheel_targets`` was not given.
        """
        if self.wheel_targets is None:
            msg = "wheel_targets is required to check for wheels."
            raise ValueError(msg)
        return missing_wheel_targets(self._files.get(version, []), self.wheel_targets)

    def has_wheels(self, version: Version) -> bool:
        """
        Return `True` if a release has a wheel for each of
        ``wheel_targets``.

        Raises
        ------
        ValueError
            If ``wheel_targets`` was not given.
        """
        return not self.missing_wheel_targets(version)

    @functools.cached_property
    def is_pure_python(self) -> bool:
        """
        `True` if the newest release has wheels, all of them pure Python
        (such as ``py3-none-any``).
        """
        if not self._files:
            return False
        return has_only_pure_wheels(self._files[max(self._files)])

    def oldest_supported_release(self) -> str:
        """
        Get the oldest supported release of the package.

        With ``inputs.require_wheels``, wheels are not checked for a
        pure-Python package (see `is_pure_python`), since building one
        from its sdist needs no compilers.

        See `~bump_minimum_dependencies.bump.select_minimum_version`.
        """
        require_wheels = self.inputs.require_wheels
        if require_wheels and self.is_pure_python:
            logger.info(
                f"{self.prefix} Not checking for wheels, since the newest "
                f"release has only pure-Python wheels."
            )
            require_wheels = False

        return utils.normalize_requirement_string(
            select_minimum_version(
                self.versions_to_release_dates,
                drop_date=self.inputs.drop_date,
                cooldown_date=self.inputs.cooldown_date,
                prefix=self.prefix,
                missing_wheels=self.missing_wheel_targets if require_wheels else None,
            )
        )


def combine_requirements(
    original: packaging.specifiers.SpecifierSet,
    new: str,
    *,
    prefix: str = "",
) -> str:
    """
    Combine two version specifiers, falling back to `original` if the
    two specifiers are mutually incompatible, or if `original` allows
    no version that `new` excludes, so that a requirement is not
    rewritten into an equivalent form.

    When the two are incompatible, a message at INFO level says that
    `original` is kept, since no update is planned for it.

    Parameters
    ----------
    original : `~packaging.specifiers.SpecifierSet`
        The specifier of the existing requirement.

    new : str
        The specifier with the new lower bound, like ``">=1.26"``.

    prefix : str, optional
        A prefix for log messages, usually from
        `~bump_minimum_dependencies.logging.package_prefix`.

    Returns
    -------
    str
        The combined specifier.

    Raises
    ------
    BrokenSpecifierError
        If the combined specifier would need more than one ``!=``
        exclusion.

    Examples
    --------
    >>> from packaging.specifiers import SpecifierSet
    >>> combine_requirements(SpecifierSet(">=1.20,<3"), ">=1.26")
    '>=1.26,<3'
    >>> combine_requirements(SpecifierSet(">=13.0.0,<13.1.0"), ">=11.1")
    '<13.1.0,>=13.0.0'
    """
    parsed_original = parse_version_specifier(str(original))
    parsed_new = parse_version_specifier(str(new))

    combined = parsed_original & parsed_new
    if combined == parsed_original:
        return str(original)

    if combined.is_empty():
        logger.info(
            f"{prefix} Keeping {original!s}, which excludes the new lower bound {new}."
        )
        new_specifier = str(original)
    else:
        new_specifier = str(combined)

    if "||" in new_specifier:
        # See https://github.com/pdm-project/dep-logic/issues/20
        msg = (
            f"Combining it with the new lower bound `{new}` would need more "
            "than one != exclusion, which this tool cannot write; raise the "
            "lower bound by hand if needed."
        )
        raise BrokenSpecifierError(msg)

    return utils.normalize_requirement_string(new_specifier)


def requirement_already_included(
    new_requirement: str,
    old_requirements: list[Requirement],
) -> bool:
    """Return `True` if the new requirement exists among the old requirements."""
    old_requirements_set: set[Requirement] = set()

    for requirement in old_requirements:
        old_requirements_set.add(
            Requirement(utils.normalize_requirement_string(requirement))
        )

    new_requirement: Requirement = Requirement(
        utils.normalize_requirement_string(new_requirement)
    )

    return new_requirement in old_requirements_set


def get_new_requirement_for_package(
    requirement: Requirement,
    inputs: Inputs,
    *,
    client: PyPIClient | None = None,
    wheel_targets: Sequence[WheelTarget] | None = None,
    lowest_python: tuple[int, int] | None = None,
) -> str | None:
    """Combine the time-based requirement with the original requirement."""
    package_bumper = BumpSinglePackage(
        requirement.name,
        inputs=inputs,
        client=client,
        wheel_targets=wheel_targets,
        lowest_python=lowest_python,
    )
    logger.debug(
        f"{package_prefix(requirement.name)} Original specifier: {requirement.specifier!s}",
    )

    calculated_minimum_version = package_bumper.oldest_supported_release()
    time_based_requirement = f">={calculated_minimum_version}"
    combined_requirement = combine_requirements(
        original=requirement.specifier,
        new=time_based_requirement,
        prefix=package_prefix(requirement.name),
    )

    if requirement.extras:
        new_requirement = f"{requirement.name}[{','.join(sorted(requirement.extras))}]{combined_requirement}"
    else:
        new_requirement = f"{requirement.name}{combined_requirement}"

    # uv add replaces the requirement with the same name and marker, so the
    # marker is kept. It is appended after normalization, which lowercases.
    if requirement.marker:
        new_requirement += f"; {requirement.marker}"

    logger.debug(
        f"{package_prefix(requirement.name)} Combined requirement: {new_requirement}",
    )

    return new_requirement


def _uv_executable() -> str:
    """
    Get the path of the uv executable to run.

    Prefer the uv installed with this package, which may not be on
    ``PATH`` (for example, after ``uv tool install``), and fall back to
    the one on ``PATH``.

    Returns
    -------
    str
        The path of the uv executable, or ``"uv"`` if none is found.
    """
    try:
        return find_uv_bin()
    except FileNotFoundError:
        return shutil.which("uv") or "uv"


def _uv_error_summary(stderr: str, returncode: int) -> str:
    r"""
    Get a one-line reason for a failed uv command from its output.

    Parameters
    ----------
    stderr : str
        What the command wrote to standard error.

    returncode : int
        The exit status of the command.

    Returns
    -------
    str
        The first line that starts with ``error:``, without that prefix,
        or else the last line of ``stderr``, or else the exit status. A
        trailing colon, which introduces details on the following lines,
        is removed.

    Examples
    --------
    >>> _uv_error_summary("Using CPython 3.14\nerror: No such group\n", 2)
    'No such group'
    >>> _uv_error_summary("error: Multiple entries for `a`:\n - `a>1`\n", 2)
    'Multiple entries for `a`'
    >>> _uv_error_summary("", 2)
    'exit status 2'
    """
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in lines:
        if line.startswith("error:"):
            return line.removeprefix("error:").strip().removesuffix(":")
    return lines[-1].removesuffix(":") if lines else f"exit status {returncode}"


def _run_uv(uv: str, command: list[str]) -> str | None:
    """
    Run a uv command, capturing what it writes.

    Parameters
    ----------
    uv : str
        The path of the uv executable.

    command : list of str
        The command, starting with ``"uv"``.

    Returns
    -------
    str or `None`
        `None` if the command succeeded, or else a one-line reason for
        the failure. The command and uv's full error output are logged
        as an error.
    """
    command_string = shlex.join(command)
    try:
        result = subprocess.run(  # ruff:ignore[S603]
            [uv, *command[1:]], capture_output=True, text=True, check=False
        )
    except FileNotFoundError as exc:
        reason = f"uv executable not found: {exc}"
        logger.error(f"Command failed: {command_string}. {reason}")
        return reason
    if result.returncode == 0:
        if result.stderr.strip():
            logger.debug(result.stderr.strip())
        return None
    output = result.stderr.strip() or result.stdout.strip()
    logger.error(
        f"Command failed with exit status {result.returncode}: "
        f"{command_string}\n{output}"
    )
    return _uv_error_summary(output, result.returncode)


_CategoryKind = Literal["project", "group", "extra"]


@dataclasses.dataclass(frozen=True)
class Category:
    """
    A category of dependencies in ``pyproject.toml``.

    Parameters
    ----------
    kind : ``"project"``, ``"group"``, or ``"extra"``
        Whether the category is ``project.dependencies``, a dependency
        group, or an optional dependencies category (extra).

    name : str, optional
        The name of the dependency group or extra. Required for those
        kinds, and not allowed for ``"project"``.

    Raises
    ------
    ValueError
        If ``name`` is missing for a group or extra, or is given for
        project dependencies.

    Examples
    --------
    >>> Category("group", "docs").uv_flags
    ['--group=docs']
    >>> Category("extra", "test").description
    "optional dependencies category 'test'"
    """

    kind: _CategoryKind = "project"
    name: str | None = None

    def __post_init__(self) -> None:
        """Check that ``name`` is given exactly when it is needed."""
        if (self.kind == "project") != (self.name is None):
            msg = f"A {self.kind!r} category {'cannot' if self.kind == 'project' else 'must'} have a name."
            raise ValueError(msg)

    @classmethod
    def from_options(
        cls,
        *,
        group: str | None = None,
        extra: str | None = None,
    ) -> Self:
        """
        Make a category from ``--group`` or ``--optional`` style options.

        Raises
        ------
        ValueError
            If both ``group`` and ``extra`` are given.
        """
        if group and extra:
            msg = "Cannot set both group and extra."
            raise ValueError(msg)
        if group:
            return cls("group", group)
        if extra:
            return cls("extra", extra)
        return cls()

    @property
    def label(self) -> str:
        """A short label, like ``"group docs"``."""
        return self.kind if self.name is None else f"{self.kind} {self.name}"

    @property
    def description(self) -> str:
        """A description for log messages."""
        if self.kind == "group":
            return f"dependency group {self.name!r}"
        if self.kind == "extra":
            return f"optional dependencies category {self.name!r}"
        return "project dependencies"

    @property
    def uv_flags(self) -> list[str]:
        """The ``uv add`` options that select this category."""
        if self.kind == "group":
            return [f"--group={self.name}"]
        if self.kind == "extra":
            return [f"--optional={self.name}"]
        return []

    def requirements(self, pyproject: PyProject) -> set[Requirement]:
        """
        Get the requirements in this category.

        Parameters
        ----------
        pyproject : `~bump_minimum_dependencies.pyproject.PyProject`
            The ``pyproject.toml`` file to read.

        Returns
        -------
        set of `~packaging.requirements.Requirement`
            The parsed requirements.
        """
        if self.kind == "group":
            return pyproject.dependency_groups[str(self.name)]
        if self.kind == "extra":
            return pyproject.optional_dependencies[str(self.name)]
        return pyproject.core_requirements


def _combined_requirement(requirements: Sequence[Requirement]) -> Requirement:
    """
    Combine the requirements for one package into one requirement.

    Parameters
    ----------
    requirements : sequence of `~packaging.requirements.Requirement`
        The requirements, which have no environment markers.

    Returns
    -------
    `~packaging.requirements.Requirement`
        A requirement with every extra of ``requirements`` that allows
        only the versions that all of them allow.

    Examples
    --------
    >>> str(_combined_requirement([Requirement("vtk<9.8"), Requirement("vtk>=9.3")]))
    'vtk<9.8,>=9.3'
    """
    name = requirements[0].name
    extras = sorted(set().union(*(r.extras for r in requirements)))
    specifier = functools.reduce(operator.and_, (r.specifier for r in requirements))
    return Requirement(
        name + (f"[{','.join(extras)}]" if extras else "") + str(specifier)
    )


def _multiple_entries_problem(
    requirements: list[Requirement],
    *,
    count: int,
    category: Category,
    new_requirement: str | None = None,
) -> str:
    """
    Explain, and log as a warning, why a package with more than one
    entry in a category cannot be updated.

    Parameters
    ----------
    requirements : list of `~packaging.requirements.Requirement`
        The distinct requirements for the package in the category,
        without environment markers.

    count : int
        The number of entries for the package, counting identical ones
        separately.

    category : `Category`
        The category.

    new_requirement : str, optional
        The new requirement for the combined requirement (see
        `_combined_requirement`), if one was found. It is suggested
        in place of the combined requirement.

    Returns
    -------
    str
        A one-line reason for the summary table.
    """
    name = requirements[0].name
    listed = ", ".join(sorted(f"`{r}`" for r in requirements))
    combined = str(_combined_requirement(requirements))
    if new_requirement is not None and Requirement(new_requirement) == Requirement(
        combined
    ):
        new_requirement = None
    if len(requirements) == 1:
        entries = f"{count} identical entries"
        short_advice = "remove the duplicates"
        advice = "Remove the duplicates to update it"
        if new_requirement is not None:
            advice += f" to `{new_requirement}`"
            short_advice += f", then update it to `{new_requirement}`"
        advice += "."
    else:
        entries = f"{count} entries"
        suggested = new_requirement or combined
        short_advice = f"combine them into one requirement, such as `{suggested}`"
        advice = f"Combine them into one requirement, such as `{suggested}`"
        if new_requirement is not None:
            advice += f" (`{combined}` with the new lower bound)"
        advice += ", to update it."
    logger.warning(
        f"{package_prefix(name)} There are {entries} for {name} in the "
        f"{category.description} ({listed}), which uv add cannot update. {advice}"
    )
    return (
        f"{entries} in the {category.description}, which uv add cannot "
        f"update; {short_advice}"
    )


@dataclasses.dataclass(frozen=True)
class PlannedBump:
    """
    An update to one requirement, made with one ``uv add`` command.

    Parameters
    ----------
    original : `~packaging.requirements.Requirement`
        The requirement as it is in ``pyproject.toml``.

    new_requirement : str
        The requirement to replace it with.

    category : `Category`, optional
        Where the requirement is. Defaults to project dependencies.

    missing_wheels : tuple of str, optional
        The platforms that the lowest release allowed by
        ``new_requirement`` has no wheels for, or `None` if wheels were
        not checked. An empty tuple means it has wheels for every
        platform checked.

    unavailable_wheels : tuple of str, optional
        The platforms among ``missing_wheels`` that no release of the
        package has wheels for.

    pure_python : bool, optional
        Whether the newest release of the package has only pure-Python
        wheels.

    wheel_platforms : tuple of str, optional
        The platforms checked for ``missing_wheels``.

    problem : str, optional
        Why ``uv add`` cannot make this update, such as when the
        package has more than one entry in the category. When given,
        the command is not run and the update counts as failed.

    Examples
    --------
    >>> planned = PlannedBump(
    ...     Requirement("numpy>=1.25"), "numpy>=2", Category("group", "dev")
    ... )
    >>> planned.uv_command
    ['uv', 'add', '--frozen', '--group=dev', 'numpy>=2']
    """

    original: Requirement
    new_requirement: str
    category: Category = Category()
    missing_wheels: tuple[str, ...] | None = None
    unavailable_wheels: tuple[str, ...] = ()
    pure_python: bool = False
    wheel_platforms: tuple[str, ...] = ()
    problem: str | None = None

    @property
    def uv_command(self) -> list[str]:
        """The ``uv add`` command that makes this update."""
        return ["uv", "add", "--frozen", *self.category.uv_flags, self.new_requirement]


@dataclasses.dataclass(frozen=True)
class SkippedRequirement:
    """
    A requirement that was not updated because no new requirement could
    be found for it, such as when PyPI lists no releases of its package.

    Parameters
    ----------
    original : `~packaging.requirements.Requirement`
        The requirement as it is in ``pyproject.toml``.

    category : `Category`
        Where the requirement is.

    reason : str
        Why it was skipped.

    exit_status : `~bump_minimum_dependencies.exit_status.ExitStatus`, optional
        The exit status that skipping it calls for, which is
        `ExitStatus.SUCCESS` unless the requirement could not be checked.
    """

    original: Requirement
    category: Category
    reason: str
    exit_status: ExitStatus = ExitStatus.SUCCESS


class _WheelStatus(TypedDict, total=False):
    """The wheel fields of `PlannedBump`, as keyword arguments."""

    missing_wheels: tuple[str, ...] | None
    unavailable_wheels: tuple[str, ...]
    pure_python: bool
    wheel_platforms: tuple[str, ...]


LockStatus = Literal["updated", "failed", "dry run"]
"""What happened to ``uv.lock`` after the updates."""

_LOCK_CAPTIONS: dict[LockStatus | None, str] = {
    "updated": "[green]uv.lock updated[/green]",
    "failed": "[red]uv.lock not updated[/red]",
    "dry run": "uv.lock not updated (dry run)",
}


@dataclasses.dataclass(frozen=True)
class BumpReport:
    """
    The result of `BumpMinimumDependencies.run`.

    Parameters
    ----------
    planned : tuple of `PlannedBump`
        Every planned update.

    failed : tuple of `PlannedBump`
        The planned updates whose ``uv add`` command failed, or that
        have a `PlannedBump.problem`, also for a dry run.

    dry_run : bool
        Whether the commands were printed instead of run.

    lock_status : {"updated", "failed", "dry run"}, optional
        What happened to ``uv.lock``: whether ``uv lock`` updated it,
        failed, or was printed instead of run. `None` when ``uv.lock``
        was not to be updated, because ``--lock`` was not given, it is
        missing or was out of date before the updates, or no update was
        made.

    failure_reasons : mapping of `PlannedBump` to str, optional
        A one-line reason for each failed update that has one, such as
        uv's error message.

    skipped : tuple of `SkippedRequirement`, optional
        The requirements that were not updated because no new
        requirement could be found for them. They change `exit_status`
        only when their `SkippedRequirement.exit_status` says so, and
        don't change `succeeded`.

    category_dates : tuple of tuples, optional
        The label, drop date and cooldown date of each category whose
        drop or cooldown period was set apart from the others in the
        ``[tool.bump-minimum-dependencies]`` table.
    """

    planned: tuple[PlannedBump, ...] = ()
    failed: tuple[PlannedBump, ...] = ()
    dry_run: bool = False
    lock_status: LockStatus | None = None
    failure_reasons: Mapping[PlannedBump, str] = dataclasses.field(default_factory=dict)
    skipped: tuple[SkippedRequirement, ...] = ()
    category_dates: tuple[tuple[str, dt.date, dt.date], ...] = ()

    @property
    def succeeded(self) -> bool:
        """
        Whether every ``uv add`` and ``uv lock`` command that was run
        succeeded.

        Examples
        --------
        >>> BumpReport().succeeded
        True
        >>> BumpReport(lock_status="failed").succeeded
        False
        """
        return not self.failed and self.lock_status != "failed"

    @property
    def exit_status(self) -> ExitStatus:
        """
        The exit status for this run: the lowest one that applies, other
        than `ExitStatus.SUCCESS`.

        Examples
        --------
        >>> BumpReport().exit_status
        <ExitStatus.SUCCESS: 0>
        >>> BumpReport(lock_status="failed").exit_status
        <ExitStatus.UV_LOCK_FAILED: 5>
        """
        statuses = {
            ExitStatus.UV_ADD_FAILED
            if planned.problem is None
            else ExitStatus.MULTIPLE_ENTRIES
            for planned in self.failed
        }
        if self.lock_status == "failed":
            statuses.add(ExitStatus.UV_LOCK_FAILED)
        statuses.update(skipped.exit_status for skipped in self.skipped)
        return min(statuses - {ExitStatus.SUCCESS}, default=ExitStatus.SUCCESS)

    def _rows(self) -> list[PlannedBump | SkippedRequirement]:
        """
        Get the rows of the summary table: the planned updates and the
        skipped requirements, by category (project dependencies, then
        dependency groups, then extras), keeping the order of each
        category's planned updates, followed by its skipped
        requirements.
        """
        kinds: list[_CategoryKind] = ["project", "group", "extra"]
        rows: list[PlannedBump | SkippedRequirement] = [*self.planned, *self.skipped]
        return sorted(
            rows,
            key=lambda row: (kinds.index(row.category.kind), row.category.name or ""),
        )

    def _notes(
        self, rows: list[PlannedBump | SkippedRequirement]
    ) -> tuple[dict[str, int], dict[PlannedBump | SkippedRequirement, int]]:
        """
        Assign numbers to the reasons for the failed updates and the
        skipped requirements.

        Rows with the same package and reason share a number.

        Parameters
        ----------
        rows : list of `PlannedBump` or `SkippedRequirement`
            The rows of the table, in order.

        Returns
        -------
        notes : dict of str to int
            The number of each note, which names the package and gives
            the reason, in order.

        note_numbers : dict of `PlannedBump` or `SkippedRequirement` to int
            The number of the note for each row with a reason.
        """
        notes: dict[str, int] = {}
        note_numbers: dict[PlannedBump | SkippedRequirement, int] = {}
        for row in rows:
            if isinstance(row, SkippedRequirement):
                reason = row.reason
            elif row in self.failed and row in self.failure_reasons:
                reason = self.failure_reasons[row]
            else:
                continue
            note = f"{row.original.name}: {reason}"
            note_numbers[row] = notes.setdefault(note, len(notes) + 1)
        return notes, note_numbers

    def _cells(
        self,
        row: PlannedBump | SkippedRequirement,
        note: int | None,
        *,
        show_wheels: bool,
    ) -> list[str]:
        """
        Get the cells of one row of the summary table, with rich markup.

        Parameters
        ----------
        row : `PlannedBump` or `SkippedRequirement`
            The planned update or skipped requirement.

        note : int or `None`
            The number of the note that gives the reason for a failure
            or skip, if any.

        show_wheels : bool
            Whether the table has a "Wheels" column.

        Returns
        -------
        list of str
            The cells.
        """
        # Names of groups and extras come from pyproject.toml, so they
        # are escaped so that they are not interpreted as rich markup.
        cells = [
            escape(row.category.label),
            escape(row.original.name),
            escape(str(row.original.specifier) or "any"),
        ]
        if isinstance(row, SkippedRequirement):
            cells.append("")
            if show_wheels:
                cells.append("")
            return [*cells, f"[yellow]skipped ({note})[/yellow]"]
        cells.append(escape(str(Requirement(row.new_requirement).specifier)))
        if show_wheels:
            cells.append(
                _wheels_cell(
                    row.missing_wheels,
                    unavailable=row.unavailable_wheels,
                    pure_python=row.pure_python,
                    platforms=row.wheel_platforms,
                )
            )
        if note is not None:
            status = f"[red]failed ({note})[/red]"
        elif self.dry_run:
            status = "not run"
        elif row in self.failed:
            status = "[red]failed[/red]"
        else:
            status = "[green]updated[/green]"
        return [*cells, status]

    def table(self) -> Table:
        """
        Summarize the updates as a table.

        Returns
        -------
        `rich.table.Table`
            One row per planned update, with its old and new version
            specifiers and whether it was made, and one per skipped
            requirement. When ``uv.lock`` was to
            be updated, the caption says whether it was. When wheels were checked
            for any update, a "Wheels" column says whether the new
            minimum version has wheels, or which platforms it lacks
            them for, separating those that no release has wheels for.
            Pure-Python packages are marked as not needing wheels.
            The status of a failed update with a reason, or of a skipped
            requirement, refers to a numbered note in the caption that
            gives the reason. The caption also gives the drop and
            cooldown dates of each category whose periods differ from
            the others.
        """
        title = "Planned updates (dry run)" if self.dry_run else "Updates"
        rows = self._rows()
        notes, note_numbers = self._notes(rows)
        caption_lines = [escape(f"({number}) {note}") for note, number in notes.items()]
        caption_lines += [
            escape(
                f"{label}: drop date {drop_date.isoformat()}, "
                f"cooldown date {cooldown_date.isoformat()}"
            )
            for label, drop_date, cooldown_date in self.category_dates
        ]
        lock_caption = _LOCK_CAPTIONS.get(self.lock_status)
        if lock_caption is not None:
            caption_lines.append(lock_caption)
        table = Table(
            title=title,
            caption="\n".join(caption_lines) or None,
            caption_justify="left" if note_numbers or self.category_dates else "center",
        )
        show_wheels = any(p.missing_wheels is not None for p in self.planned)
        columns = ["Category", "Package", "Old", "New"]
        if show_wheels:
            columns.append("Wheels")
        for column in (*columns, "Status"):
            table.add_column(column)

        for row in rows:
            table.add_row(
                *self._cells(row, note_numbers.get(row), show_wheels=show_wheels)
            )
        return table


def _wheels_cell(
    missing_wheels: tuple[str, ...] | None,
    *,
    unavailable: tuple[str, ...] = (),
    pure_python: bool = False,
    platforms: tuple[str, ...] = (),
) -> str:
    """
    Describe the wheels of a new minimum version for the summary table.

    Parameters
    ----------
    missing_wheels : tuple of str or `None`
        The platforms that the new minimum version has no wheels for,
        or `None` if wheels were not checked.

    unavailable : tuple of str, optional
        The platforms among ``missing_wheels`` that no release has
        wheels for.

    pure_python : bool, optional
        Whether the newest release has only pure-Python wheels, so
        that wheels are not needed.

    platforms : tuple of str, optional
        The platforms checked. When no release has wheels for any of
        them, the cell says so without listing them, since the list
        makes the table hard to read.

    Returns
    -------
    str
        The cell, with rich markup.

    Examples
    --------
    >>> _wheels_cell(())
    'yes'
    >>> _wheels_cell(("linux-x86_64", "macos-arm64"))
    '[yellow]none for linux-x86_64, macos-arm64[/yellow]'
    >>> _wheels_cell(("linux-x86_64", "windows-amd64"), unavailable=("windows-amd64",))
    '[yellow]none for linux-x86_64[/yellow]; [dim]no release has any for windows-amd64[/dim]'
    >>> _wheels_cell(("linux-x86_64",), pure_python=True)
    '[dim]not needed (pure Python)[/dim]'
    >>> platforms = ("linux-x86_64", "windows-amd64")
    >>> _wheels_cell(platforms, unavailable=platforms, platforms=platforms)
    '[dim]no release has any[/dim]'
    """
    if missing_wheels is None:
        return ""
    if not missing_wheels:
        return "yes"
    if pure_python:
        return "[dim]not needed (pure Python)[/dim]"
    if platforms and set(unavailable) >= set(platforms):
        return "[dim]no release has any[/dim]"
    parts = []
    if available := [p for p in missing_wheels if p not in unavailable]:
        parts.append(f"[yellow]none for {', '.join(available)}[/yellow]")
    if never := [p for p in missing_wheels if p in unavailable]:
        parts.append(f"[dim]no release has any for {', '.join(never)}[/dim]")
    return "; ".join(parts)


class BumpMinimumDependencies:
    """
    Bump the minimum core dependencies in `pyproject.toml`.

    Parameters
    ----------
    inputs : bump_minimum_dependencies.inputs.Inputs
        Representation of the inputs provided to the CLI tool.

    Notes
    -----
    This function does not yet work when the combined requirements
    include a `!=` dependency or multiple ranges of dependencies.
    """

    def __init__(self, inputs: Inputs | None = None) -> None:

        if inputs is None:
            inputs = Inputs()

        logger.setLevel(inputs.verbosity)
        logger.debug(f"inputs = {inputs!s}")

        self.pyproject_file: str | Path = inputs.pyproject_file

        self.inputs: Inputs = inputs

        self.client: PyPIClient = PyPIClient()

        self.skipped: list[SkippedRequirement] = []
        """The requirements skipped while planning, with the reasons."""

        self._category_inputs: dict[Category, Inputs] = {}

        if inputs.pyproject_file.name != "pyproject.toml":
            msg = (
                f"Cannot update {inputs.pyproject_file}: uv add can only "
                f"change a file named pyproject.toml."
            )
            raise UnsupportedFileError(msg)

        try:
            self.pyproject: PyProject = PyProject(inputs.pyproject_file)
        except FileNotFoundError as exc:
            msg = f"Cannot load {inputs.pyproject_file}. Stopping."
            raise FileNotFoundError(msg) from exc

        # Validate the selected groups and extras before making changes.
        _ = self.categories_to_update

        self.wheel_targets: list[WheelTarget] | None = self._wheel_targets()
        self.lowest_python: tuple[int, int] | None = self._lowest_python()

        first_message = (
            f"Bumping minimum dependencies for {inputs.pyproject_file.resolve()}"
        )
        second_message = (
            f"Dropping minor releases made before {inputs.drop_date} "
            f"with a cooldown date of {inputs.cooldown_date}."
        )

        logger.info(first_message)
        logger.info(second_message)
        self._warn_undefined_windows()

    def _lowest_python(self) -> tuple[int, int] | None:
        """
        Get the lowest minor version of Python that the project supports,
        or `None` if releases should not be checked against it.
        """
        try:
            requires_python = self.pyproject.requires_python
            if requires_python is None:
                logger.debug(
                    "project.requires-python is not given, so the "
                    "Requires-Python of releases is not checked."
                )
                return None
            lowest_python = lowest_python_version(requires_python)
        except ValueError as exc:
            logger.warning(
                f"Not checking the Requires-Python of releases, because "
                f"project.requires-python cannot be used: {exc}"
            )
            return None

        logger.info(
            f"Leaving out releases whose Requires-Python excludes Python "
            f"{lowest_python[0]}.{lowest_python[1]}, the lowest version "
            f"allowed by project.requires-python."
        )
        return lowest_python

    def _wheel_targets(self) -> list[WheelTarget] | None:
        """
        Get the targets that releases need wheels for, or `None` when
        wheels are not required.

        Raises
        ------
        ValueError
            If wheels are required and ``project.requires-python`` is
            missing, invalid, or allows no version of Python 3, or, with
            ``inputs.free_threaded``, no version with a free-threaded
            build.
        """
        if not self.inputs.require_wheels:
            return None

        requires_python = self.pyproject.requires_python
        if requires_python is None:
            msg = (
                f"--require-wheels needs project.requires-python "
                f"in {self.inputs.pyproject_file}, to know which version of "
                f"Python to check wheels for."
            )
            raise ValueError(msg)

        targets = wheel_targets(
            requires_python,
            self.inputs.wheel_platforms,
            free_threaded=self.inputs.free_threaded,
        )
        logger.info(
            f"Checking for wheels for {', '.join(str(target) for target in targets)}."
        )
        return targets

    @property
    def project_name(self) -> str | None:
        """The name of the project, if available."""
        return self.pyproject.project_name

    @property
    def project_dependencies_to_update(self) -> set[Requirement]:
        """Core project dependencies to be updated if necessary."""
        if self.inputs.skip_project_dependencies:
            return set()

        try:
            all_requirements = self.pyproject.core_requirements
        except (TypeError, AttributeError, KeyError):
            msg = (
                f"project.dependencies not found in "
                f"{self.pyproject_file!r}; no updates to core project"
                f"dependencies made."
            )
            logger.warning(msg)
            all_requirements = set()

        core_requirements_to_update: set[Requirement] = set()
        for requirement in all_requirements:
            name = canonicalize_name(requirement.name)
            if _name_in(name, self.inputs.packages_to_skip):
                continue

            if self.project_name and _name_in(name, [self.project_name]):
                continue

            if (
                self.inputs.packages_to_update
                and name not in self.inputs.packages_to_update
            ):
                continue
            core_requirements_to_update.add(requirement)

        return core_requirements_to_update

    def _select_names(self, kind: Literal["group", "extra"]) -> list[str]:
        """
        Get the names of the dependency groups or extras to update.

        Names given as options are compared with the names in
        ``pyproject.toml`` after normalization as in PEP 685 and PEP 735,
        so ``--only-extra test-all`` selects an extra named ``test_all``.

        Returns
        -------
        list of str
            The names as written in ``pyproject.toml``, sorted.

        Raises
        ------
        InvalidSelectionError
            If a name given to ``--only-<kind>`` is not defined, or is
            also given to ``--skip-<kind>``.
        """
        if kind == "group":
            defined = self.pyproject.dependency_group_names
            selected = self.inputs.groups_to_update
            skipped = self.inputs.groups_to_skip
            update_all = self.inputs.update_all_groups
            plural = "dependency groups"
        else:
            defined = self.pyproject.optional_category_names
            selected = self.inputs.extras_to_update
            skipped = self.inputs.extras_to_skip
            update_all = self.inputs.update_all_extras
            plural = "extras"

        normalized_to_defined: dict[str, str] = {
            canonicalize_name(name): name for name in defined
        }

        if undefined := selected - normalized_to_defined.keys():
            msg = f"The following {plural} are not defined: {', '.join(sorted(undefined))}"
            raise InvalidSelectionError(msg)

        if duplicated := selected & skipped:
            msg = (
                f"The following {plural} cannot be given to both "
                f"--only-{kind} and --skip-{kind}: {', '.join(sorted(duplicated))}"
            )
            raise InvalidSelectionError(msg)

        if update_all:
            return sorted(
                name
                for normalized, name in normalized_to_defined.items()
                if normalized not in skipped
            )
        return sorted(normalized_to_defined[normalized] for normalized in selected)

    @functools.cached_property
    def groups_to_update(self) -> list[str]:
        """Names of dependency groups to be updated if necessary."""
        return self._select_names("group")

    @functools.cached_property
    def extras_to_update(self) -> list[str]:
        """Names of categories of optional dependencies to be updated if necessary."""
        return self._select_names("extra")

    @functools.cached_property
    def categories_to_update(self) -> list[Category]:
        """
        The categories of dependencies to update: project dependencies,
        then dependency groups, then extras.

        Raises
        ------
        InvalidSelectionError
            If the selected groups or extras are invalid.
        """
        categories = [] if self.inputs.skip_project_dependencies else [Category()]
        categories += [Category("group", group) for group in self.groups_to_update]
        categories += [Category("extra", extra) for extra in self.extras_to_update]
        return categories

    def _requirements_for(self, category: Category) -> set[Requirement]:
        """Get the requirements in a category, or none if they cannot be read."""
        try:
            return category.requirements(self.pyproject)
        except (TypeError, AttributeError, KeyError):
            msg = (
                f"Cannot read the {category.description} in "
                f"{self.pyproject_file!s}; no updates made to them."
            )
            logger.warning(msg)
            return set()

    def _should_update(self, requirement: Requirement) -> bool:
        """
        Return `False` for a requirement that is skipped, is a URL, has
        an entry in ``[tool.uv.sources]``, is the project itself, or is
        not among the packages to update.
        """
        name = canonicalize_name(requirement.name)
        if _name_in(name, self.inputs.packages_to_skip):
            return False

        # Skip bumping requirements like git+https://github.com/python-poetry/poetry-core.git"
        if requirement.url:
            return False

        # Release dates on PyPI don't apply to packages from another source,
        # and a PyPI package with the same name may be unrelated.
        if name in self.pyproject.uv_source_names:
            logger.debug(
                f"{package_prefix(requirement.name)} Skipping package with an "
                f"entry in [tool.uv.sources]."
            )
            return False

        if self.project_name and _name_in(name, [self.project_name]):
            return False

        return not (
            self.inputs.packages_to_update
            and name not in self.inputs.packages_to_update
        )

    def _new_requirement_or_none(
        self,
        requirement: Requirement,
        inputs: Inputs,
        category: Category | None = None,
    ) -> str | None:
        """
        Get the new requirement for a package, or log why it cannot be
        updated and return `None`.

        The warning names the requirement and its category, since a
        package can have requirements in several categories.
        """
        if category is None:
            category = Category()
        exit_status = ExitStatus.SUCCESS
        try:
            return get_new_requirement_for_package(
                requirement=requirement,
                inputs=inputs,
                client=self.client,
                wheel_targets=self._targets_for(requirement, self.wheel_targets),
                lowest_python=self.lowest_python,
            )
        except (NoReleasesError, NoSupportedReleasesError, BrokenSpecifierError) as exc:
            reason = str(exc)
        except requests.HTTPError as exc:
            reason = f"Cannot retrieve metadata from PyPI ({exc})."
            # A package that is not on PyPI is not a problem with PyPI.
            if exc.response is None or exc.response.status_code != HTTPStatus.NOT_FOUND:
                exit_status = ExitStatus.PYPI_UNAVAILABLE
        except requests.exceptions.JSONDecodeError:
            reason = "Cannot decode JSON metadata from PyPI."
            exit_status = ExitStatus.PYPI_UNAVAILABLE
        except requests.RequestException as exc:
            # Connection errors and timeouts, for example when offline. Their
            # messages and tracebacks are long and the same for every package.
            reason = f"Cannot reach PyPI ({type(exc).__name__})."
            exit_status = ExitStatus.PYPI_UNAVAILABLE
        # Catch all other exceptions since if a package cannot be updated
        # for whatever reason, it should be skipped with a warning issued.
        except Exception as exc_info:  # ruff:ignore[BLE001]
            logger.error(
                f"{self._cannot_update(requirement, category)} Unexpected "
                f"error. Skipping.",
                exc_info=exc_info,
            )
            reason = f"Unexpected error ({type(exc_info).__name__}); see the log."
            self.skipped.append(
                SkippedRequirement(
                    requirement, category, reason, ExitStatus.UNEXPECTED_ERROR
                )
            )
            return None
        logger.warning(
            f"{self._cannot_update(requirement, category)} {reason} Skipping."
        )
        self.skipped.append(
            SkippedRequirement(requirement, category, reason, exit_status)
        )
        return None

    def _quiet_new_requirement(
        self, requirement: Requirement, inputs: Inputs
    ) -> str | None:
        """
        Get the new requirement for a requirement that is not in
        ``pyproject.toml``, such as one combined from several entries,
        or `None` if it cannot be found. Nothing is logged, since the
        entries it comes from are reported on their own.
        """
        logging_disabled = logger.disabled
        logger.disabled = True
        try:
            return get_new_requirement_for_package(
                requirement=requirement,
                inputs=inputs,
                client=self.client,
                wheel_targets=self._targets_for(requirement, self.wheel_targets),
                lowest_python=self.lowest_python,
            )
        except Exception:  # ruff:ignore[BLE001]
            return None
        finally:
            logger.disabled = logging_disabled

    @staticmethod
    def _cannot_update(requirement: Requirement, category: Category) -> str:
        """
        Start a message about a requirement that cannot be updated.

        Examples
        --------
        >>> BumpMinimumDependencies._cannot_update(
        ...     Requirement("numpy>=1.22"), Category("group", "docs")
        ... )
        "[numpy] Cannot update `numpy>=1.22` in the dependency group 'docs':"
        """
        return (
            f"{package_prefix(requirement.name)} Cannot update `{requirement}` in "
            f"the {category.description}:"
        )

    @staticmethod
    def _targets_for(
        requirement: Requirement, targets: list[WheelTarget] | None
    ) -> list[WheelTarget] | None:
        """
        Get the wheel targets for a requirement: those that its marker, if
        any, allows, with the lowest Python version it allows on each.
        """
        if targets is None or requirement.marker is None:
            return targets
        kept = targets_for_marker(targets, requirement.marker)
        if kept != targets:
            described = ", ".join(str(target) for target in kept) or "no target"
            logger.debug(
                f"{package_prefix(requirement.name)} The marker "
                f"{requirement.marker!s} limits wheel targets to {described}."
            )
        return kept

    def _plan_requirements(
        self,
        requirements: set[Requirement],
        inputs: Inputs,
        *,
        category: Category | None = None,
        entry_counts: Mapping[NormalizedName, int] | None = None,
    ) -> list[PlannedBump]:
        """
        Plan the updates for the requirements of one category.

        ``entry_counts`` gives the number of entries for each package in
        the category, counting identical ones separately. A package with
        more than one entry is planned with a `PlannedBump.problem`,
        because ``uv add`` cannot update it. When not given, it is
        counted from ``requirements``.
        """
        if category is None:
            category = Category()
        # Sort, since the order of a set of requirements changes from one run
        # to the next, and it sets the order of the summary table.
        dependencies_to_update = sorted(
            (r for r in requirements if self._should_update(r)),
            key=lambda r: (canonicalize_name(r.name), str(r)),
        )

        if dependencies_to_update:
            logger.debug(
                "Requirements to update: "
                f"{', '.join([str(requirement) for requirement in dependencies_to_update])}",
            )

        if entry_counts is None:
            entry_counts = Counter(canonicalize_name(r.name) for r in requirements)

        packages_with_markers: set[NormalizedName] = {
            canonicalize_name(requirement.name)
            for requirement in dependencies_to_update
            if requirement.marker
        }
        if inputs.bump_markers:
            # Only skip packages with more than one requirement, since it is
            # unclear which of them uv add would replace.
            packages_with_markers = {
                name for name in packages_with_markers if entry_counts[name] > 1
            }
        self._log_marker_skips(
            packages_with_markers,
            dependencies_to_update,
            inputs=inputs,
            category=category,
            entry_counts=entry_counts,
        )

        planned: list[PlannedBump] = []
        reported: set[NormalizedName] = set()
        for requirement in dependencies_to_update:
            name = canonicalize_name(requirement.name)
            if name in packages_with_markers or name in reported:
                continue

            new_requirement = self._new_requirement_or_none(
                requirement, inputs, category
            )

            if not new_requirement or requirement_already_included(
                new_requirement=new_requirement,
                old_requirements=dependencies_to_update,
            ):
                continue

            if entry_counts[name] > 1:
                # One row for all the entries, since uv add cannot update them.
                reported.add(name)
                planned.append(
                    self._plan_multiple_entries(
                        [
                            r
                            for r in dependencies_to_update
                            if canonicalize_name(r.name) == name
                        ],
                        count=entry_counts[name],
                        category=category,
                        inputs=inputs,
                    )
                )
                continue

            planned.append(
                PlannedBump(
                    original=requirement,
                    new_requirement=new_requirement,
                    category=category,
                    **self._wheel_status(new_requirement),
                )
            )

        return planned

    def _plan_multiple_entries(
        self,
        entries: list[Requirement],
        *,
        count: int,
        category: Category,
        inputs: Inputs,
    ) -> PlannedBump:
        """
        Plan the update of a package with more than one entry in a
        category, which ``uv add`` cannot make, and log why.

        Parameters
        ----------
        entries : list of `~packaging.requirements.Requirement`
            The distinct requirements for the package in the category.

        count : int
            The number of entries, counting identical ones separately.

        category : `Category`
            The category.

        inputs : `~bump_minimum_dependencies.inputs.Inputs`
            The options.

        Returns
        -------
        `PlannedBump`
            The update of the combined requirement (see
            `_combined_requirement`), with a `PlannedBump.problem`. Its new
            requirement is the combined requirement itself when no new
            requirement can be found for it.
        """
        combined = _combined_requirement(entries)
        new_requirement = self._quiet_new_requirement(combined, inputs)
        problem = _multiple_entries_problem(
            entries,
            count=count,
            category=category,
            new_requirement=new_requirement,
        )
        return PlannedBump(
            original=combined,
            new_requirement=new_requirement or str(combined),
            category=category,
            problem=problem,
            **(self._wheel_status(new_requirement) if new_requirement else {}),
        )

    @staticmethod
    def _log_marker_skips(
        packages: set[NormalizedName],
        requirements: list[Requirement],
        *,
        inputs: Inputs,
        category: Category,
        entry_counts: Mapping[NormalizedName, int],
    ) -> None:
        """Log each package skipped because of environment markers, once."""
        for name in sorted(packages):
            skipped = sorted(
                str(r) for r in requirements if canonicalize_name(r.name) == name
            )
            if inputs.bump_markers:
                reason = (
                    f"there are {entry_counts[name]} entries for this package in "
                    f"the {category.description}, at least one with an "
                    "environment marker, so it is unclear which one uv add "
                    "would replace."
                )
            else:
                reason = (
                    "requirements with environment markers are updated only "
                    "with --bump-markers."
                )
            logger.info(
                f"{package_prefix(name)} Skipping {', '.join(skipped)}: {reason}"
            )

    @functools.cached_property
    def _report_wheel_targets(self) -> list[WheelTarget] | None:
        """
        The targets to report wheels for in the summary table: the lowest
        Python allowed by ``project.requires-python`` on each wheel
        platform, or `None` if it is missing or cannot be used.
        """
        try:
            requires_python = self.pyproject.requires_python
            if requires_python is None:
                return None
            return wheel_targets(requires_python, self.inputs.wheel_platforms)
        except ValueError:
            return None

    def _wheel_status(self, new_requirement: str) -> _WheelStatus:
        """
        Describe the wheels of the lowest release allowed by a new
        requirement, as keyword arguments for `PlannedBump`.

        ``missing_wheels`` is the platforms that release has no wheels
        for, or `None` if this is not known. ``unavailable_wheels`` is
        those of them that no release has wheels for, and
        ``pure_python`` says whether the newest release has only
        pure-Python wheels. Only the targets that the requirement's
        marker allows are checked.
        """
        requirement = Requirement(new_requirement)
        targets = self._targets_for(requirement, self._report_wheel_targets)
        if not targets:
            return {}
        try:
            files = self.client.release_files(requirement.name)
        except (requests.RequestException, ValueError):
            return {}
        allowed = sorted(v for v in files if requirement.specifier.contains(v))
        if not allowed:
            return {}
        missing = missing_wheel_targets(files[allowed[0]], targets)
        with_wheels: set[WheelTarget] = set()
        for release_files in files.values():
            with_wheels.update(
                set(targets) - set(missing_wheel_targets(release_files, targets))
            )
        unavailable = [target for target in missing if target not in with_wheels]
        return {
            "missing_wheels": tuple(target.platform for target in missing),
            "unavailable_wheels": tuple(target.platform for target in unavailable),
            "pure_python": has_only_pure_wheels(files[max(files)]),
            "wheel_platforms": tuple(target.platform for target in targets),
        }

    def get_new_requirements(
        self,
        requirements: set[Requirement],
        inputs: Inputs,
    ) -> list[str]:
        """Get the new requirements for a particular category."""
        return [
            planned.new_requirement
            for planned in self._plan_requirements(requirements, inputs)
        ]

    def _warn_undefined_windows(self) -> None:
        """
        Warn about periods set in the table for a dependency group or
        extra that ``pyproject.toml`` does not define.
        """
        defined = {
            "group": {
                canonicalize_name(n) for n in self.pyproject.dependency_group_names
            },
            "extra": {
                canonicalize_name(n) for n in self.pyproject.optional_category_names
            },
        }
        tables = {"group": "groups", "extra": "extras"}
        for (kind, name), _ in self.inputs.category_windows:
            if name is not None and name not in defined.get(kind, set()):
                logger.warning(
                    f"[tool.{TOOL_TABLE}.{tables[kind]}.{name}] sets periods for "
                    f"{Category(kind, name).description}, which is not defined "
                    f"in {self.pyproject_file}. Ignoring it."
                )

    def inputs_for(self, category: Category) -> Inputs:
        """
        Get the inputs to plan the updates to a category with.

        Parameters
        ----------
        category : `Category`
            The category.

        Returns
        -------
        `~bump_minimum_dependencies.inputs.Inputs`
            `inputs`, with the drop and cooldown periods set for the
            category in the ``[tool.bump-minimum-dependencies]`` table, if
            any (see `~bump_minimum_dependencies.inputs.Inputs.category_window`).
            Periods not set for it come from `inputs`. A cooldown period
            longer than the drop period is shortened to it, since it can
            only come from a less specific setting.
        """
        if category in self._category_inputs:
            return self._category_inputs[category]
        inputs = self.inputs
        if category.kind != "project":
            window = self.inputs.category_window(category.kind, category.name)
            drop_months = (
                self.inputs.drop_months
                if window.drop_months is None
                else window.drop_months
            )
            cooldown_months = (
                self.inputs.cooldown_months
                if window.cooldown_months is None
                else window.cooldown_months
            )
            if cooldown_months > drop_months:
                logger.info(
                    f"Shortening the cooldown period for {category.description} "
                    f"from {cooldown_months} to its drop period of "
                    f"{drop_months} months."
                )
                cooldown_months = drop_months
            if (drop_months, cooldown_months) != (
                self.inputs.drop_months,
                self.inputs.cooldown_months,
            ):
                inputs = self.inputs.with_months(drop_months, cooldown_months)
        self._category_inputs[category] = inputs
        return inputs

    def categories_with_own_window(self, field: str) -> list[tuple[Category, float]]:
        """
        Get the categories to update whose drop or cooldown period is
        set in the ``[tool.bump-minimum-dependencies]`` table.

        Parameters
        ----------
        field : {"drop_months", "cooldown_months"}
            The period.

        Returns
        -------
        list of tuple of `Category` and float
            The categories, each with the value set for it.
        """
        categories: list[tuple[Category, float]] = []
        for category in self.categories_to_update:
            if category.kind == "project":
                continue
            window = self.inputs.category_window(category.kind, category.name)
            value = getattr(window, field)
            if value is not None:
                categories.append((category, value))
        return categories

    def plan_category(self, category: Category) -> list[PlannedBump]:
        """
        Plan the updates to one category of dependencies.

        Parameters
        ----------
        category : `Category`
            The category to plan updates for.

        Returns
        -------
        list of `PlannedBump`
            The planned updates.
        """
        logger.info(f"Planning updates for {category.description}.")
        inputs = self.inputs_for(category)
        if inputs is not self.inputs:
            logger.info(
                f"Dropping minor releases made before {inputs.drop_date} with a "
                f"cooldown date of {inputs.cooldown_date} for {category.description}."
            )
        dynamic = self.pyproject.project.get("dynamic", [])
        if category.kind == "project" and "dependencies" in dynamic:
            logger.info(
                "Project dependencies are listed in project.dynamic, so they "
                "are not in pyproject.toml and cannot be updated."
            )
        for entry in self.pyproject.invalid_requirements(category.kind, category.name):
            logger.warning(
                f"Cannot parse the requirement `{entry}` in the "
                f"{category.description}. Skipping."
            )
        planned = self._plan_requirements(
            self._requirements_for(category),
            inputs,
            category=category,
            entry_counts=self.pyproject.requirement_counts(
                category.kind, category.name
            ),
        )
        if not planned:
            logger.info(f"No updates for {category.description}.")
        return planned

    def plan(self) -> list[PlannedBump]:
        """
        Plan every requested update, without changing ``pyproject.toml``.

        Returns
        -------
        list of `PlannedBump`
            The updates for project dependencies, then dependency
            groups, then extras. The requirements skipped because
            no new requirement could be found for them are in
            `skipped`.
        """
        self.skipped = []
        labels = ", ".join(c.label for c in self.categories_to_update) or "none"
        logger.info(f"Categories to update: {labels}")
        return [
            planned
            for category in self.categories_to_update
            for planned in self.plan_category(category)
        ]

    def uv_command(self, planned: PlannedBump) -> list[str]:
        """
        Get the ``uv add`` command for a planned update to this project.

        This is `PlannedBump.uv_command`, plus a ``--project`` option
        when ``pyproject.toml`` is not in the current directory, so that
        uv changes that file rather than one found from the current
        directory.

        Parameters
        ----------
        planned : `PlannedBump`
            The planned update.

        Returns
        -------
        list of str
            The command, starting with ``uv``.
        """
        uv, add, *options = planned.uv_command
        return [uv, add, *self._project_options(), *options]

    def _project_options(self) -> list[str]:
        """
        Get the uv option that selects this project.

        Returns
        -------
        list of str
            ``--project=<dir>`` when ``pyproject.toml`` is not in the
            current directory, or else nothing.
        """
        project_dir = self.inputs.pyproject_file.parent
        if project_dir.resolve() != Path.cwd().resolve():
            return [f"--project={project_dir}"]
        return []

    @functools.cached_property
    def lockfile(self) -> Path:
        """
        The path of the ``uv.lock`` that uv uses for this project.

        For a member of a uv workspace, this is the lockfile in the
        workspace root, which ``uv workspace dir`` gives. When that
        command fails, such as when ``pyproject.toml`` has no
        ``[project]`` table, it is the ``uv.lock`` next to
        ``pyproject.toml``.
        """
        fallback = self.inputs.pyproject_file.parent / "uv.lock"
        command = ["uv", "workspace", "dir", *self._project_options()]
        try:
            result = subprocess.run(  # ruff:ignore[S603]
                [_uv_executable(), *command[1:]],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            return fallback
        workspace_dir = result.stdout.strip()
        if result.returncode != 0 or not workspace_dir:
            logger.debug(
                f"Could not find the workspace root with {shlex.join(command)}, "
                f"so using {fallback}: {result.stderr.strip()}"
            )
            return fallback
        return Path(workspace_dir) / "uv.lock"

    @property
    def lock_command(self) -> list[str]:
        """The ``uv lock`` command that updates this project's lockfile."""
        return ["uv", "lock", *self._project_options()]

    def _should_lock(self, uv: str) -> bool:
        """
        Decide whether to update ``uv.lock`` after the updates.

        ``uv.lock`` is updated only when ``--lock`` was given, it exists
        (see `lockfile`), and
        ``uv lock --check`` says that it is up to date before any
        changes, so that a lockfile that was already
        out of date does not get unrelated changes.

        Parameters
        ----------
        uv : str
            The path of the uv executable.

        Returns
        -------
        bool
            Whether to run ``uv lock`` after the updates.
        """
        if not self.inputs.lock or not self.lockfile.is_file():
            return False
        command = [*self.lock_command, "--check"]
        log_uv_command(command)
        try:
            result = subprocess.run(  # ruff:ignore[S603]
                [uv, *command[1:]], capture_output=True, text=True, check=False
            )
        except FileNotFoundError as exc_info:
            logger.warning(
                f"Could not check whether {self.lockfile} is up to date, so it "
                f"will not be updated: {exc_info}"
            )
            return False
        if result.returncode != 0:
            logger.warning(
                f"{self.lockfile} is out of date with {self.inputs.pyproject_file}, "
                "so it will not be updated."
            )
            logger.debug(result.stderr)
            return False
        return True

    def _lock(self, uv: str | None) -> LockStatus:
        """
        Run ``uv lock``, or print it for a dry run.

        Parameters
        ----------
        uv : str or `None`
            The path of the uv executable, or `None` for a dry run.

        Returns
        -------
        LockStatus
            What happened to ``uv.lock``.
        """
        command = self.lock_command
        if uv is None:
            click.echo(shlex.join(command))
            return "dry run"
        log_uv_command(command)
        if _run_uv(uv, command) is not None:
            logger.error(
                f"{self.inputs.pyproject_file} was updated, but {self.lockfile} "
                "was not."
            )
            return "failed"
        return "updated"

    def apply(self, plan: list[PlannedBump]) -> list[PlannedBump]:
        """
        Run ``uv add`` for each planned update, or print the commands
        for a dry run.

        A separate command is run for each update so that when one
        fails, the others are still made. This is necessary, for
        example, when a single package has multiple requirements spread
        out over multiple lines.

        When ``--lock`` was given and ``uv.lock`` (next to
        ``pyproject.toml``, or in the workspace root for a workspace
        member) is up to date before the updates (checked with
        ``uv lock --check``, even for a dry run), ``uv lock`` is run once
        after them, unless every update failed.

        Parameters
        ----------
        plan : list of `PlannedBump`
            The updates to make, usually from `plan`.

        Returns
        -------
        list of `PlannedBump`
            The updates whose ``uv add`` command failed, or that were
            not attempted because of a `PlannedBump.problem`.
        """
        failures, _ = self._apply(plan)
        return list(failures)

    def _apply(
        self, plan: list[PlannedBump]
    ) -> tuple[dict[PlannedBump, str], LockStatus | None]:
        """
        Make the planned updates, then update ``uv.lock`` if needed.

        Parameters
        ----------
        plan : list of `PlannedBump`
            The updates to make.

        Returns
        -------
        failures : dict of `PlannedBump` to str
            The updates that failed, in order, each with a one-line
            reason: its `PlannedBump.problem`, for which ``uv add`` is
            not run (also for a dry run), or else uv's error message.

        lock_status : LockStatus or `None`
            What happened to ``uv.lock``, or `None` if it was not to be
            updated.
        """
        failures: dict[PlannedBump, str] = {}
        uv_executable = _uv_executable()
        uv = None if self.inputs.dry_run else uv_executable
        # Check the lockfile before pyproject.toml changes.
        lock = bool(plan) and self._should_lock(uv_executable)
        for planned in plan:
            if planned.problem is not None:
                # Already logged when planning; uv add would fail.
                failures[planned] = planned.problem
                continue

            command = self.uv_command(planned)
            command_string = shlex.join(command)

            if uv is None:
                click.echo(command_string)
                continue

            log_uv_command(command)

            reason = _run_uv(uv, command)
            if reason is not None:
                logger.warning(
                    f"{package_prefix(planned.original.name)} Update not "
                    f"performed: {planned.new_requirement}. "
                    f"{self.inputs.pyproject_file} was not changed for this "
                    "requirement. Continuing."
                )
                failures[planned] = reason
        if not lock or len(failures) == len(plan):
            return failures, None
        return failures, self._lock(uv)

    def run_uv_commands(
        self,
        new_requirements: list[str],
        *,
        group: str | None = None,
        extra: str | None = None,
    ) -> None:
        """Run the uv add commands for bumping dependencies."""
        category = Category.from_options(group=group, extra=extra)
        self.apply(
            [
                PlannedBump(
                    original=Requirement(new_requirement),
                    new_requirement=new_requirement,
                    category=category,
                )
                for new_requirement in new_requirements
            ]
        )

    def _bump_kind(self, kind: _CategoryKind) -> None:
        """Plan and make the updates to every category of one kind."""
        self.apply(
            [
                planned
                for category in self.categories_to_update
                if category.kind == kind
                for planned in self.plan_category(category)
            ]
        )

    def bump_project_dependencies(self) -> None:
        """Bump requirements in project.dependencies."""
        self._bump_kind("project")

    def bump_groups(self) -> None:
        """Bump requirements in dependency groups."""
        self._bump_kind("group")

    def bump_extras(self) -> None:
        """Bump requirements in optional dependencies (extras)."""
        self._bump_kind("extra")

    def run(self) -> BumpReport:
        """
        Plan all the requested updates, then make them.

        Returns
        -------
        BumpReport
            The planned updates, those that failed, and what happened
            to ``uv.lock``.
        """
        plan = self.plan()
        failures, lock_status = self._apply(plan)
        return BumpReport(
            planned=tuple(plan),
            failed=tuple(failures),
            failure_reasons=failures,
            dry_run=self.inputs.dry_run,
            lock_status=lock_status,
            skipped=tuple(self.skipped),
            category_dates=tuple(
                (category.label, inputs.drop_date, inputs.cooldown_date)
                for category in self.categories_to_update
                if (inputs := self.inputs_for(category)) is not self.inputs
            ),
        )
