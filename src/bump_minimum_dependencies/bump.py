"""Core functionality for bumping dependencies."""

__all__ = [
    "BumpMinimumDependencies",
    "BumpReport",
    "BumpSinglePackage",
    "InvalidSelectionError",
    "PlannedBump",
    "combine_requirements",
    "get_new_requirement_for_package",
    "requirement_already_included",
    "select_minimum_version",
]

import dataclasses
import datetime as dt
import functools
import shlex
import subprocess
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

import click
import packaging.specifiers
import requests
from dep_logic.specifiers import parse_version_specifier
from packaging.requirements import Requirement
from packaging.utils import NormalizedName, canonicalize_name
from packaging.version import Version
from rich.markup import escape
from rich.table import Table

from bump_minimum_dependencies import utils
from bump_minimum_dependencies.inputs import Inputs
from bump_minimum_dependencies.logging import log_uv_command, logger, package_prefix
from bump_minimum_dependencies.pypi import PyPIClient
from bump_minimum_dependencies.pyproject import PyProject

if TYPE_CHECKING:
    import pathlib


class NoReleasesError(Exception):
    """When no releases of a package can be identified."""


class InvalidSelectionError(ValueError):
    """
    When the selected dependency groups or extras are inconsistent
    with `pyproject.toml` or with each other.
    """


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
    """
    released_versions = sorted(versions)
    epoch_major_minor_to_micros: dict[tuple[int, int, int], set[int]] = {}

    for version in released_versions:
        key = (version.epoch, version.major, version.minor)
        if key not in epoch_major_minor_to_micros:
            if version.post is not None:
                logger.info(f"{prefix} Skipping post release: {version!s}")
                continue
            epoch_major_minor_to_micros[key] = {version.micro}
        else:
            epoch_major_minor_to_micros[key].add(version.micro)

    result: list[Version] = []
    for (epoch, major, minor), micros in epoch_major_minor_to_micros.items():
        version = Version(f"{epoch}!{major}.{minor}.{min(micros)}")
        if version in released_versions:
            result.append(version)
        else:
            logger.debug(
                f"{prefix} Reconstructed version {version} not found "
                f"in released versions. Skipping.",
            )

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


def select_minimum_version(
    releases: Mapping[Version, dt.date],
    *,
    drop_date: dt.date,
    cooldown_date: dt.date,
    prefix: str = "",
) -> Version:
    """
    Select the new minimum version of a package from its release dates.

    The new minimum is the oldest minor release made on or after
    ``drop_date`` and before ``cooldown_date``. When there is none, it
    is the newest minor release made before ``drop_date``. When every
    minor release was made on or after ``cooldown_date``, it is the
    earliest release. Except in the last case, the micro version may
    then be raised by `_adjust_micro`.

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
    ...     Version("1.2"): dt.date(2022, 1, 1),
    ... }
    >>> select_minimum_version(
    ...     releases,
    ...     drop_date=dt.date(2020, 6, 1),
    ...     cooldown_date=dt.date(2021, 6, 1),
    ... )
    <Version('1.1.0')>
    """
    minors = _minor_releases(releases, prefix=prefix)

    if not minors:
        msg = "No minor releases identified."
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
    """

    def __init__(
        self,
        name: str,
        inputs: Inputs,
        *,
        client: PyPIClient | None = None,
    ) -> None:
        self.name = name
        self.client: PyPIClient = client if client is not None else PyPIClient()
        self.versions_to_release_dates: dict[Version, dt.date] = (
            self.client.release_dates(name)
        )
        self.inputs = inputs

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

    def oldest_supported_release(self) -> str:
        """
        Get the oldest supported release of the package.

        See `~bump_minimum_dependencies.bump.select_minimum_version`.
        """
        return utils.normalize_requirement_string(
            select_minimum_version(
                self.versions_to_release_dates,
                drop_date=self.inputs.drop_date,
                cooldown_date=self.inputs.cooldown_date,
                prefix=self.prefix,
            )
        )


def combine_requirements(
    original: packaging.specifiers.SpecifierSet,
    new: str,
) -> str:
    """
    Combine two version specifiers, falling back to `original` if the
    two specifiers are mutually incompatible.
    """
    parsed_original = parse_version_specifier(str(original))
    parsed_new = parse_version_specifier(str(new))

    if parsed_new == parsed_original:
        return str(original)

    combined = parsed_original & parsed_new
    new_specifier = str(original) if combined.is_empty() else str(combined)

    if "||" in new_specifier:
        msg = (
            "Cannot update versions with multiple != specifiers in "
            "the combined requirement due to limitations in dep_logic."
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
) -> str | None:
    """Combine the time-based requirement with the original requirement."""
    package_bumper = BumpSinglePackage(requirement.name, inputs=inputs, client=client)
    logger.debug(
        f"{package_prefix(requirement.name)} Original specifier: {requirement.specifier!s}",
    )

    calculated_minimum_version = package_bumper.oldest_supported_release()
    time_based_requirement = f">={calculated_minimum_version}"
    combined_requirement = combine_requirements(
        original=requirement.specifier,
        new=time_based_requirement,
    )

    if requirement.extras:
        new_requirement = f"{requirement.name}[{','.join(sorted(requirement.extras))}]{combined_requirement}"
    else:
        new_requirement = f"{requirement.name}{combined_requirement}"

    logger.debug(
        f"{package_prefix(requirement.name)} Combined requirement: {new_requirement}",
    )

    return new_requirement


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

    group : str, optional
        The dependency group of the requirement.

    extra : str, optional
        The optional dependencies category (extra) of the requirement.

    Raises
    ------
    ValueError
        If both ``group`` and ``extra`` are given.

    Examples
    --------
    >>> planned = PlannedBump(Requirement("numpy>=1.25"), "numpy>=2", group="dev")
    >>> planned.uv_command
    ['uv', 'add', '--frozen', '--group=dev', 'numpy>=2']
    """

    original: Requirement
    new_requirement: str
    group: str | None = None
    extra: str | None = None

    def __post_init__(self) -> None:
        """Check that at most one of ``group`` and ``extra`` is given."""
        if self.group and self.extra:
            msg = "Cannot set both group and extra in PlannedBump."
            raise ValueError(msg)

    @property
    def category(self) -> str:
        """A short description of where the requirement is."""
        if self.group:
            return f"group {self.group}"
        if self.extra:
            return f"extra {self.extra}"
        return "project"

    @property
    def uv_command(self) -> list[str]:
        """The ``uv add`` command that makes this update."""
        if self.group:
            flag = [f"--group={self.group}"]
        elif self.extra:
            flag = [f"--optional={self.extra}"]
        else:
            flag = []
        return ["uv", "add", "--frozen", *flag, self.new_requirement]


@dataclasses.dataclass(frozen=True)
class BumpReport:
    """
    The result of `BumpMinimumDependencies.run`.

    Parameters
    ----------
    planned : tuple of `PlannedBump`
        Every planned update.

    failed : tuple of `PlannedBump`
        The planned updates whose ``uv add`` command failed.

    dry_run : bool
        Whether the commands were printed instead of run.
    """

    planned: tuple[PlannedBump, ...] = ()
    failed: tuple[PlannedBump, ...] = ()
    dry_run: bool = False

    def table(self) -> Table:
        """
        Summarize the updates as a table.

        Returns
        -------
        `rich.table.Table`
            One row per planned update, with its old and new version
            specifiers and whether it was made.
        """
        title = "Planned updates (dry run)" if self.dry_run else "Updates"
        table = Table(title=title)
        for column in ("Category", "Package", "Old", "New", "Status"):
            table.add_column(column)

        for planned in self.planned:
            if self.dry_run:
                status = "not run"
            elif planned in self.failed:
                status = "[red]failed[/red]"
            else:
                status = "[green]updated[/green]"
            table.add_row(
                planned.category,
                planned.original.name,
                escape(str(planned.original.specifier) or "any"),
                escape(str(Requirement(planned.new_requirement).specifier)),
                status,
            )
        return table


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

        self.pyproject_file: str | pathlib.Path = inputs.pyproject_file

        self.inputs: Inputs = inputs

        self.client: PyPIClient = PyPIClient()

        try:
            self.pyproject: PyProject = PyProject(inputs.pyproject_file)
        except FileNotFoundError as exc:
            msg = f"Cannot load {inputs.pyproject_file}. Stopping."
            raise FileNotFoundError(msg) from exc

        # Validate the selected groups and extras before making changes.
        _ = self.groups_to_update
        _ = self.extras_to_update

        first_message = (
            f"Bumping minimum dependencies for {inputs.pyproject_file.resolve()}"
        )
        second_message = (
            f"Dropping minor releases made before {inputs.drop_date} "
            f"with a cooldown date of {inputs.cooldown_date}."
        )

        logger.info(first_message)
        logger.info(second_message)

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

    @functools.cached_property
    def groups_to_update(self) -> list[str]:
        """Names of dependency groups to be updated if necessary."""
        if not self.pyproject.dependency_groups:
            return []

        all_groups: set[str] = set(self.pyproject.dependency_group_names)

        if undefined := self.inputs.groups_to_update - all_groups:
            msg = (
                f"The following dependency groups are undefined: {', '.join(undefined)}"
            )
            raise InvalidSelectionError(msg)

        if duplicated := self.inputs.groups_to_update & self.inputs.groups_to_skip:
            msg = (
                f"The following dependency groups cannot be provided "
                f"to both --group and --skip-group: {', '.join(duplicated)}"
            )
            raise InvalidSelectionError(msg)

        if self.inputs.update_all_groups:
            groups_to_update = sorted(all_groups - self.inputs.groups_to_skip)
        else:
            groups_to_update = sorted(self.inputs.groups_to_update)

        return groups_to_update

    @functools.cached_property
    def extras_to_update(self) -> list[str]:
        """Names of categories of optional dependencies to be updated if necessary."""
        all_extras: set[str] = set(self.pyproject.optional_category_names)
        if undefined := self.inputs.extras_to_update - all_extras:
            msg = f"The following extras are not defined: {', '.join(undefined)}"
            raise InvalidSelectionError(msg)

        if duplicated := self.inputs.extras_to_update & self.inputs.extras_to_skip:
            msg = (
                "The following extras cannot be provided to both "
                f"--extra and --skip-extra: {', '.join(duplicated)}"
            )
            raise InvalidSelectionError(msg)

        if self.inputs.update_all_extras:
            extras_to_update = sorted(all_extras - self.inputs.extras_to_skip)
        else:
            extras_to_update = sorted(self.inputs.extras_to_update)

        if extras_to_update:
            logger.debug(f"Extras to update: {', '.join(extras_to_update)}")

        return extras_to_update

    def _should_update(self, requirement: Requirement) -> bool:
        """
        Return `False` for a requirement that is skipped, is a URL, is
        the project itself, or is not among the packages to update.
        """
        name = canonicalize_name(requirement.name)
        if _name_in(name, self.inputs.packages_to_skip):
            return False

        # Skip bumping requirements like git+https://github.com/python-poetry/poetry-core.git"
        if requirement.url:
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
    ) -> str | None:
        """
        Get the new requirement for a package, or log why it cannot be
        updated and return `None`.
        """
        prefix = package_prefix(requirement.name)
        try:
            return get_new_requirement_for_package(
                requirement=requirement,
                inputs=inputs,
                client=self.client,
            )
        except NoReleasesError:
            msg = f"{prefix} No releases identified from PyPI. Skipping."
            logger.warning(msg)
        except requests.HTTPError as exc:
            msg = f"{prefix} Cannot retrieve metadata from PyPI ({exc}). Skipping."
            logger.warning(msg)
        except requests.exceptions.JSONDecodeError:
            msg = f"{prefix} Cannot decode JSON metadata from PyPI. Skipping."
            logger.warning(msg)
        except BrokenSpecifierError:
            # See https://github.com/pdm-project/dep-logic/issues/20
            msg = (
                f"{prefix} Unable to update requirements with multiple != "
                f"specifiers. Skipping."
            )
            logger.warning(msg)
        # Catch all other exceptions since if a package cannot be updated
        # for whatever reason, it should be skipped with a warning issued.
        except Exception as exc_info:  # ruff:ignore[BLE001]
            msg = f"{prefix} Unable to update requirement. Skipping."
            logger.error(msg, exc_info=exc_info)
        return None

    def _plan_requirements(
        self,
        requirements: set[Requirement],
        inputs: Inputs,
        *,
        group: str | None = None,
        extra: str | None = None,
    ) -> list[PlannedBump]:
        """Plan the updates for the requirements of one category."""
        dependencies_to_update = [r for r in requirements if self._should_update(r)]

        if dependencies_to_update:
            logger.debug(
                "Requirements to update: "
                f"{', '.join([str(requirement) for requirement in dependencies_to_update])}",
            )

        packages_with_markers: set[NormalizedName] = {
            canonicalize_name(requirement.name)
            for requirement in dependencies_to_update
            if requirement.marker
        }

        planned: list[PlannedBump] = []
        for requirement in dependencies_to_update:
            if canonicalize_name(requirement.name) in packages_with_markers:
                logger.debug(str(requirement))
                continue

            new_requirement = self._new_requirement_or_none(requirement, inputs)

            if not new_requirement or requirement_already_included(
                new_requirement=new_requirement,
                old_requirements=dependencies_to_update,
            ):
                continue

            planned.append(
                PlannedBump(
                    original=requirement,
                    new_requirement=new_requirement,
                    group=group,
                    extra=extra,
                )
            )

        return planned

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

    def plan_project_dependencies(self) -> list[PlannedBump]:
        """Plan the updates to ``project.dependencies``."""
        planned = self._plan_requirements(
            self.project_dependencies_to_update, self.inputs
        )
        if not planned:
            logger.info("No updates for project dependencies.")
        return planned

    def plan_groups(self) -> list[PlannedBump]:
        """Plan the updates to dependency groups."""
        msg = (
            "No dependency groups to update."
            if not self.groups_to_update
            else f"Dependency groups slated for updates: {shlex.join(self.groups_to_update)}"
        )
        logger.info(msg)

        planned: list[PlannedBump] = []
        for group in self.groups_to_update:
            logger.info(f"Planning updates for dependency group {group!r}.")
            planned_for_group = self._plan_requirements(
                self.pyproject.dependency_groups[group], self.inputs, group=group
            )
            if not planned_for_group:
                logger.info(f"No updates for dependency group {group!r}.")
            planned.extend(planned_for_group)
        return planned

    def plan_extras(self) -> list[PlannedBump]:
        """Plan the updates to optional dependencies (extras)."""
        planned: list[PlannedBump] = []
        for extra in self.extras_to_update:
            planned_for_extra = self._plan_requirements(
                self.pyproject.optional_dependencies[extra], self.inputs, extra=extra
            )
            if not planned_for_extra:
                logger.info(f"No updates for optional dependencies category {extra!r}.")
            planned.extend(planned_for_extra)
        return planned

    def plan(self) -> list[PlannedBump]:
        """
        Plan every requested update, without changing ``pyproject.toml``.

        Returns
        -------
        list of `PlannedBump`
            The updates for project dependencies, then dependency
            groups, then extras.
        """
        return [
            *self.plan_project_dependencies(),
            *self.plan_groups(),
            *self.plan_extras(),
        ]

    def apply(self, plan: list[PlannedBump]) -> list[PlannedBump]:
        """
        Run ``uv add`` for each planned update, or print the commands
        for a dry run.

        A separate command is run for each update so that when one
        fails, the others are still made. This is necessary, for
        example, when a single package has multiple requirements spread
        out over multiple lines.

        Parameters
        ----------
        plan : list of `PlannedBump`
            The updates to make, usually from `plan`.

        Returns
        -------
        list of `PlannedBump`
            The updates whose ``uv add`` command failed.
        """
        failed: list[PlannedBump] = []
        for planned in plan:
            command = planned.uv_command
            command_string = shlex.join(command)

            if self.inputs.dry_run:
                click.echo(command_string)
                continue

            log_uv_command(command)

            try:
                subprocess.run(command, check=True)  # ruff:ignore[S603]
            except subprocess.CalledProcessError as exc_info:
                logger.error(f"Command failed: {command_string}", exc_info=exc_info)
                logger.warning(
                    f"Update not performed: {planned.new_requirement}. Continuing."
                )
                failed.append(planned)
        return failed

    def run_uv_commands(
        self,
        new_requirements: list[str],
        *,
        group: str | None = None,
        extra: str | None = None,
    ) -> None:
        """Run the uv add commands for bumping dependencies."""
        if group and extra:
            msg = "Cannot set both group and extra in run_uv_commands."
            raise ValueError(msg)
        self.apply(
            [
                PlannedBump(
                    original=Requirement(new_requirement),
                    new_requirement=new_requirement,
                    group=group,
                    extra=extra,
                )
                for new_requirement in new_requirements
            ]
        )

    def bump_project_dependencies(self) -> None:
        """Bump requirements in project.dependencies."""
        self.apply(self.plan_project_dependencies())

    def bump_groups(self) -> None:
        """Bump requirements in dependency groups."""
        self.apply(self.plan_groups())

    def bump_extras(self) -> None:
        """Bump requirements in optional dependencies (extras)."""
        self.apply(self.plan_extras())

    def run(self) -> BumpReport:
        """
        Plan all the requested updates, then make them.

        Returns
        -------
        BumpReport
            The planned updates and those that failed.
        """
        plan = self.plan()
        failed = self.apply(plan)
        return BumpReport(
            planned=tuple(plan),
            failed=tuple(failed),
            dry_run=self.inputs.dry_run,
        )
