"""Define storage of the inputs."""

import datetime as dt

__all__ = [
    "DAYS_PER_MONTH",
    "DEFAULT_COOLDOWN_MONTHS",
    "DEFAULT_DROP_MONTHS",
    "Inputs",
]

import dataclasses
import functools
import math
from pathlib import Path
from typing import Literal

from packaging.utils import canonicalize_name

from bump_minimum_dependencies.wheels import DEFAULT_PLATFORMS

DEFAULT_DROP_MONTHS = 24
DEFAULT_COOLDOWN_MONTHS = 21

DAYS_PER_MONTH = 30.44


def _make_normalized_name_set(iterable: tuple[str, ...]) -> frozenset[str]:
    return frozenset(canonicalize_name(s) for s in iterable)


_VerbosityLiteral = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


@dataclasses.dataclass(frozen=True, init=False)
class Inputs:
    """
    Inputs provided to bump-minimum-dependencies.

    The parameters match the options of the command line tool (see
    ``main.py`` for their meanings). Inputs are immutable once created;
    the properties give them in the form used by
    `~bump_minimum_dependencies.bump.BumpMinimumDependencies`.

    ``today`` sets the date from which the drop and cooldown dates are
    counted, instead of today's date in UTC; it is stored as ``_today``.
    """

    pyproject_file: Path
    drop_months: float
    cooldown_months: float
    no_extras: bool
    no_groups: bool
    no_core: bool
    only_extra: tuple[str, ...]
    only_group: tuple[str, ...]
    skip_package: tuple[str, ...]
    only_package: tuple[str, ...]
    skip_group: tuple[str, ...]
    skip_extra: tuple[str, ...]
    dry_run: bool
    no_lock: bool
    bump_markers: bool
    require_wheels: bool
    wheel_platform: tuple[str, ...]
    free_threaded: bool
    verbosity: _VerbosityLiteral
    _today: dt.date | None

    def __init__(  # ruff:ignore[PLR0913]
        self,
        *,
        pyproject_file: str | Path = Path("pyproject.toml"),
        drop_months: float = DEFAULT_DROP_MONTHS,
        cooldown_months: float = DEFAULT_COOLDOWN_MONTHS,
        no_extras: bool = False,
        no_groups: bool = False,
        no_core: bool = False,
        only_extra: tuple[str, ...] | list[str] = (),
        only_group: tuple[str, ...] | list[str] = (),
        skip_package: tuple[str, ...] | list[str] = (),
        only_package: tuple[str, ...] | list[str] = (),
        skip_group: tuple[str, ...] | list[str] = (),
        skip_extra: tuple[str, ...] | list[str] = (),
        dry_run: bool = False,
        no_lock: bool = False,
        bump_markers: bool = False,
        require_wheels: bool = False,
        wheel_platform: tuple[str, ...] | list[str] = (),
        free_threaded: bool = False,
        verbosity: _VerbosityLiteral = "WARNING",
        today: dt.date | None = None,
    ) -> None:
        values = {
            "pyproject_file": Path(pyproject_file),
            "drop_months": drop_months,
            "cooldown_months": cooldown_months,
            "no_extras": no_extras,
            "no_groups": no_groups,
            "no_core": no_core,
            "only_extra": tuple(only_extra),
            "only_group": tuple(only_group),
            "skip_package": tuple(skip_package),
            "only_package": tuple(only_package),
            "skip_group": tuple(skip_group),
            "skip_extra": tuple(skip_extra),
            "dry_run": dry_run,
            "no_lock": no_lock,
            "bump_markers": bump_markers,
            "require_wheels": require_wheels,
            "wheel_platform": tuple(wheel_platform),
            "free_threaded": free_threaded,
            "verbosity": verbosity,
            "_today": today,
        }
        # The dataclass is frozen, so attributes are set this way once.
        for name, value in values.items():
            object.__setattr__(self, name, value)

    @property
    def update_all_groups(self) -> bool:
        """Whether to update every dependency group not skipped."""
        return not (self.no_groups or self.only_group or self.only_extra)

    @property
    def update_all_extras(self) -> bool:
        """Whether to update every extra not skipped."""
        return not (self.no_extras or self.only_group or self.only_extra)

    @property
    def skip_project_dependencies(self) -> bool:
        """Whether to leave ``project.dependencies`` unchanged."""
        return bool(self.no_core or self.only_extra or self.only_group)

    @property
    def packages_to_skip(self) -> frozenset[str]:
        """Normalized names of packages to skip."""
        return _make_normalized_name_set(self.skip_package)

    @property
    def packages_to_update(self) -> frozenset[str]:
        """Normalized names of the only packages to update, if any."""
        return _make_normalized_name_set(self.only_package)

    @property
    def extras_to_update(self) -> frozenset[str]:
        """Normalized names of the only extras to update, if any."""
        return _make_normalized_name_set(self.only_extra)

    @property
    def extras_to_skip(self) -> frozenset[str]:
        """Normalized names of extras to skip."""
        return _make_normalized_name_set(self.skip_extra)

    @property
    def groups_to_update(self) -> frozenset[str]:
        """Normalized names of the only dependency groups to update, if any."""
        return _make_normalized_name_set(self.only_group)

    @property
    def groups_to_skip(self) -> frozenset[str]:
        """Normalized names of dependency groups to skip."""
        return _make_normalized_name_set(self.skip_group)

    @property
    def wheel_platforms(self) -> tuple[str, ...]:
        """
        The platforms to check for wheels: those given, or else
        `~bump_minimum_dependencies.wheels.DEFAULT_PLATFORMS`.
        """
        return self.wheel_platform or DEFAULT_PLATFORMS

    @functools.cached_property
    def today(self) -> dt.date:
        """The date given as ``today``, or else today's date in UTC."""
        if self._today is not None:
            return self._today
        return dt.datetime.now(tz=dt.UTC).date()

    @functools.cached_property
    def drop_date(self) -> dt.date:
        """The date drop_months before today."""
        support_window = dt.timedelta(days=math.ceil(self.drop_months * DAYS_PER_MONTH))
        return self.today - support_window

    @functools.cached_property
    def cooldown_date(self) -> dt.date:
        """The date cooldown_months before today."""
        cooldown_period = dt.timedelta(
            days=math.ceil(self.cooldown_months * DAYS_PER_MONTH)
        )
        return self.today - cooldown_period
