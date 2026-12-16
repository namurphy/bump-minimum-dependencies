"""Define the command line tool."""

__all__ = ["main"]

import pathlib
from typing import Literal

import click
from click.core import ParameterSource
from rich.console import Console

from bump_minimum_dependencies import bump
from bump_minimum_dependencies.inputs import (
    DEFAULT_COOLDOWN_MONTHS,
    DEFAULT_DROP_MONTHS,
    Inputs,
    WheelMode,
)
from bump_minimum_dependencies.logging import configure_logging
from bump_minimum_dependencies.wheels import DEFAULT_PLATFORMS, PLATFORMS


@click.command(
    name="bump-minimum-dependencies",
    context_settings={"show_default": True},
)
@click.option(
    "--pyproject-file",
    default="pyproject.toml",
    type=click.Path(
        exists=True,
        file_okay=True,
        dir_okay=False,
        writable=True,
        readable=True,
    ),
    help="Path to pyproject.toml.",
)
@click.option(
    "--drop-months",
    default=DEFAULT_DROP_MONTHS,
    type=click.FloatRange(min=0, max_open=True),
    help=("Drop minor releases older than this many months ago."),
)
@click.option(
    "--cooldown-months",
    default=DEFAULT_COOLDOWN_MONTHS,
    type=click.FloatRange(min=0, max_open=True),
    help=("Keep at least one minor release this old when possible."),
)
@click.option(
    "--only-package",
    default=[],
    type=click.STRING,
    help=(
        "Name of a package to update. May be provided multiple times. "
        "When this option is used, all other packages will be skipped."
    ),
    multiple=True,
)
@click.option(
    "--skip-package",
    default=[],
    type=click.STRING,
    help="A package to skip when performing updates. Can be used multiple times.",
    multiple=True,
)
@click.option(
    "--no-extras",
    default=False,
    is_flag=True,
    help="Do not update extras, except if specified by --only-extra.",
)
@click.option(
    "--only-extra",
    default=[],
    type=click.STRING,
    help=(
        "An extra to update. Can be used multiple times. "
        "Implies --no-extras, --no-groups, and --skip-core."
    ),
    multiple=True,
)
@click.option(
    "--skip-extra",
    default=[],
    type=click.STRING,
    help="An extra to not be updated. Can use multiple times.",
    multiple=True,
)
@click.option(
    "--only-group",
    default=[],
    type=click.STRING,
    help=(
        "A dependency group to update. Can use multiple times. "
        "Implies --no-groups, --no-extras, and --skip-core."
    ),
    multiple=True,
)
@click.option(
    "--no-groups",
    default=False,
    is_flag=True,
    help="Do not update dependency groups, except if specified by --only-group.",
)
@click.option(
    "--skip-group",
    default=[],
    type=click.STRING,
    help="A dependency group to skip. Can use multiple times.",
    multiple=True,
)
@click.option(
    "--skip-core",
    default=False,
    is_flag=True,
    help="Do not update core project dependencies.",
)
@click.option(
    "--dry-run",
    default=False,
    is_flag=True,
    help="Instead of performing updates, print the uv commands that would be run.",
)
@click.option(
    "--bump-markers",
    default=False,
    is_flag=True,
    help=(
        "Also update requirements with environment markers when the package "
        "has only one requirement in its category. uv may rewrite the markers "
        "into an equivalent form."
    ),
)
@click.option(
    "--wheels",
    default="ignore",
    type=click.Choice(["ignore", "prefer", "require"]),
    help=(
        "Whether the new minimum version needs wheels for the lowest Python "
        "version allowed by project.requires-python, on each --wheel-platform. "
        "With 'prefer', a minimum version without wheels is raised to the first "
        "micro release with wheels, if one was made before the cooldown date. "
        "With 'require', releases without wheels are not considered. Packages "
        "that never published such wheels are bumped without checking for them."
    ),
)
@click.option(
    "--wheel-platform",
    default=[],
    type=click.Choice(list(PLATFORMS)),
    help=(
        "A platform to check for wheels with --wheels. Can be used multiple "
        f"times. Defaults to {', '.join(DEFAULT_PLATFORMS)}. Linux platforms "
        "accept manylinux wheels for glibc 2.28 or older, and macOS platforms "
        "accept wheels for macOS 14 or older."
    ),
    multiple=True,
)
@click.option(
    "--ignore-requires-python",
    default=False,
    is_flag=True,
    help=(
        "Also consider releases whose Requires-Python excludes the lowest "
        "Python version allowed by project.requires-python. By default they "
        "are left out, because uv cannot lock a project with them. Upper "
        "bounds in Requires-Python are ignored, as uv does."
    ),
)
@click.option(
    "--verbosity",
    default="WARNING",
    type=click.Choice(
        ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NOTSET"],
    ),
    help="Logging verbosity level.",
)
@click.version_option(package_name="bump_minimum_dependencies")
@click.pass_context
def main(  # ruff:ignore[PLR0913]
    ctx: click.Context,
    *,
    pyproject_file: str | pathlib.Path,
    drop_months: float,
    cooldown_months: float,
    no_extras: bool,
    no_groups: bool,
    skip_core: bool,
    only_extra: tuple[str, ...] | list[str],
    only_group: tuple[str, ...] | list[str],
    skip_package: tuple[str, ...] | list[str],
    only_package: tuple[str, ...] | list[str],
    skip_group: tuple[str, ...] | list[str],
    skip_extra: tuple[str, ...] | list[str],
    dry_run: bool,
    bump_markers: bool,
    wheels: WheelMode,
    wheel_platform: tuple[str, ...] | list[str],
    ignore_requires_python: bool,
    verbosity: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NOTSET"],
) -> None:
    """
    Bump minimum versions of dependencies in pyproject.toml.

    This tool updates pyproject.toml via `uv add --frozen` to drop
    support for minor versions of package dependencies based on the time
    since the minor version was first released, where package versions
    may be given by `<MAJOR>.<MINOR>` or `<MAJOR>.<MINOR>.<MICRO>`.
    Exact version specifiers and upper limits are preserved.

    For pre-1.0 version numbers or when a `<MAJOR>.<MINOR>` release has
    numerous micro releases, `<MICRO>` will be bumped to the last
    micro release prior to the drop date.

    Existing requirements will not be changed when the new minimum
    version is incompatible with old requirements, a requirement has
    markers (unless --bump-markers is given), or there are multiple `!=`
    exclusions in the combined requirement. Requirements for the project itself, requirements given
    by a URL, and packages with an entry in `[tool.uv.sources]` are
    skipped.

    "Groups" refers to dependency groups while "extras" refers to
    categories of optional dependencies.
    """
    configure_logging(verbosity)

    if wheel_platform and wheels == "ignore":
        msg = "--wheel-platform needs --wheels=prefer or --wheels=require."
        raise click.ClickException(msg)

    if cooldown_months > drop_months:
        cooldown_months_was_provided: bool = (
            ctx.get_parameter_source("cooldown_months") == ParameterSource.COMMANDLINE
        )
        if cooldown_months_was_provided:
            msg = (
                f"--cooldown-months={cooldown_months} cannot "
                f"exceed --drop-months={drop_months}."
            )
            raise click.ClickException(msg)
        cooldown_months = min(cooldown_months, drop_months)

    inputs = Inputs(
        no_extras=no_extras,
        no_groups=no_groups,
        cooldown_months=cooldown_months,
        drop_months=drop_months,
        only_extra=only_extra,
        only_group=only_group,
        only_package=only_package,
        pyproject_file=pyproject_file,
        skip_core=skip_core,
        skip_extra=skip_extra,
        skip_group=skip_group,
        skip_package=skip_package,
        verbosity=verbosity,
        dry_run=dry_run,
        bump_markers=bump_markers,
        wheels=wheels,
        wheel_platform=wheel_platform,
        ignore_requires_python=ignore_requires_python,
    )

    try:
        bump_minimum_dependencies = bump.BumpMinimumDependencies(inputs=inputs)
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    report = bump_minimum_dependencies.run()

    if report.planned:
        Console(stderr=True).print(report.table())
