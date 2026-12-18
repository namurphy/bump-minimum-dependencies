"""Define the command line tool."""

__all__ = ["main"]

import datetime as dt
import pathlib
import tomllib
from typing import Literal

import click
from click.core import ParameterSource
from rich.console import Console

from bump_minimum_dependencies import bump
from bump_minimum_dependencies.config import (
    TOOL_TABLE,
    ConfigError,
    category_windows_from_table,
    settings_from_table,
)
from bump_minimum_dependencies.inputs import (
    DEFAULT_COOLDOWN_MONTHS,
    DEFAULT_DROP_MONTHS,
    Inputs,
)
from bump_minimum_dependencies.logging import configure_logging, logger
from bump_minimum_dependencies.pyproject import PyProject
from bump_minimum_dependencies.wheels import DEFAULT_PLATFORMS, PLATFORMS

HELP_WIDTH = 78

_META_PREFIX = "bump_minimum_dependencies."

# The --verbosity choices, which are lower case, and the logging levels
# that they stand for.
_LOGGING_LEVELS: dict[str, Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]] = {
    "debug": "DEBUG",
    "info": "INFO",
    "warning": "WARNING",
    "error": "ERROR",
    "critical": "CRITICAL",
}


def _read_tool_table(
    ctx: click.Context, param: click.Parameter, value: object
) -> object:
    """
    Set the defaults of the other options from the
    ``[tool.bump-minimum-dependencies]`` table of ``--pyproject-file``.

    This is the callback of both ``--no-config`` and ``--pyproject-file``,
    which are eager, so that the defaults are set before the other options
    are processed. The table is read by whichever of the two comes last,
    since click processes eager options given on the command line first.
    """
    ctx.meta[f"{_META_PREFIX}{param.name}"] = value
    no_config = ctx.meta.get(f"{_META_PREFIX}no_config")
    pyproject_file = ctx.meta.get(f"{_META_PREFIX}pyproject_file")
    if no_config is None or pyproject_file is None or no_config:
        return value
    try:
        table = PyProject(pyproject_file).tool_settings
        settings = settings_from_table(
            table, command=ctx.command, ctx=ctx, pyproject_file=pyproject_file
        )
        windows = category_windows_from_table(table, pyproject_file=pyproject_file)
    except ConfigError as exc:
        raise click.ClickException(str(exc)) from exc
    except (TypeError, tomllib.TOMLDecodeError) as exc:
        msg = f"Cannot read {pyproject_file}: {exc}"
        raise click.ClickException(msg) from exc
    ctx.default_map = {**(ctx.default_map or {}), **settings}
    ctx.meta[f"{_META_PREFIX}settings"] = settings
    ctx.meta[f"{_META_PREFIX}category_windows"] = windows
    return value


def _warn_overridden_months(
    ctx: click.Context, bumper: bump.BumpMinimumDependencies
) -> None:
    """
    Warn when --drop-months or --cooldown-months is given on the command
    line for a category whose period is set in the table, which wins.
    """
    for name in ("drop_months", "cooldown_months"):
        if ctx.get_parameter_source(name) != ParameterSource.COMMANDLINE:
            continue
        option = name.replace("_", "-")
        for category, value in bumper.categories_with_own_window(name):
            logger.warning(
                f"--{option}={ctx.params[name]} does not apply to "
                f"{category.description}, which uses {option}={value} from "
                f"[tool.{TOOL_TABLE}]."
            )


def _source_description(ctx: click.Context, name: str) -> str:
    """Say where the value of an option came from, for error messages."""
    if ctx.get_parameter_source(name) == ParameterSource.DEFAULT_MAP:
        return f" (from [tool.{TOOL_TABLE}])"
    return ""


@click.command(
    name="bump-minimum-dependencies",
    # Wrap help at a fixed width so that it matches the copy in README.md,
    # whatever the width of the terminal.
    context_settings={
        "show_default": True,
        "max_content_width": HELP_WIDTH,
        "terminal_width": HELP_WIDTH,
    },
)
@click.option(
    "--no-config",
    default=False,
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=_read_tool_table,
    help=f"Ignore the [tool.{TOOL_TABLE}] table in pyproject.toml.",
)
@click.option(
    "--pyproject-file",
    default="pyproject.toml",
    is_eager=True,
    callback=_read_tool_table,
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
        "Implies --no-extras, --no-groups, and --no-core."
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
        "Implies --no-groups, --no-extras, and --no-core."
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
    "--no-core",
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
    "--lock",
    default=False,
    is_flag=True,
    help=(
        "Also update uv.lock: when the project's uv.lock (in the workspace "
        "root, for a workspace member) exists and is up to date before any "
        "changes, update it with `uv lock` after the updates. `uv lock` may "
        "run code from the project, so use this only for a project you "
        "trust. Can only be given on the command line."
    ),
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
    "--require-wheels",
    default=False,
    is_flag=True,
    help=(
        "Only consider releases with wheels for the lowest Python version "
        "allowed by project.requires-python, on each --wheel-platform, so that "
        "the minimum versions install without being built from source. Packages "
        "whose newest release has only pure-Python wheels are bumped without "
        "checking for them, and platforms that no release of a package has wheels "
        "for are not checked for that package."
    ),
)
@click.option(
    "--wheel-platform",
    default=[],
    type=click.Choice(list(PLATFORMS)),
    help=(
        "A platform to check for wheels, with --require-wheels and in the summary "
        "table's Wheels column. Can be used multiple times. Defaults to "
        f"{', '.join(DEFAULT_PLATFORMS)}. Linux platforms accept manylinux wheels "
        "for glibc 2.28 or older, linux-musl platforms accept musllinux wheels for "
        "musl 1.2 or older, and macOS platforms accept wheels for macOS 14 or older."
    ),
    multiple=True,
)
@click.option(
    "--free-threaded",
    default=False,
    is_flag=True,
    help=(
        "With --require-wheels, also require wheels for the free-threaded build "
        "of CPython, on each --wheel-platform, for the lowest Python version "
        "allowed by project.requires-python that has one (3.13 or newer). The "
        "summary table's Wheels column doesn't include them."
    ),
)
@click.option(
    "--today",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    default=None,
    hidden=True,
    help=(
        "Count the drop and cooldown dates back from this date (YYYY-MM-DD) "
        "instead of today, to make runs reproducible."
    ),
)
@click.option(
    "--verbosity",
    default="warning",
    type=click.Choice(list(_LOGGING_LEVELS)),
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
    no_core: bool,
    only_extra: tuple[str, ...] | list[str],
    only_group: tuple[str, ...] | list[str],
    skip_package: tuple[str, ...] | list[str],
    only_package: tuple[str, ...] | list[str],
    skip_group: tuple[str, ...] | list[str],
    skip_extra: tuple[str, ...] | list[str],
    dry_run: bool,
    lock: bool,
    bump_markers: bool,
    require_wheels: bool,
    wheel_platform: tuple[str, ...] | list[str],
    free_threaded: bool,
    today: dt.datetime | None,
    verbosity: Literal["debug", "info", "warning", "error", "critical"],
) -> None:
    """
    Bump minimum versions of dependencies in pyproject.toml.

    This tool updates pyproject.toml via `uv add --frozen` to drop
    support for minor versions of package dependencies based on the time
    since the minor version was first released, where package versions
    may be given by `<MAJOR>.<MINOR>` or `<MAJOR>.<MINOR>.<MICRO>`.
    Versions with more parts, such as `4.11.0.86`, belong to the minor
    series given by their first two parts.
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

    uv.lock is not updated unless --lock is given. Then, when the
    project's uv.lock (in the workspace root, for a workspace member)
    exists and is up to date before any changes, `uv lock` is run after
    the updates so that uv.lock stays up to date.

    The exit status is 1 when any `uv add` or `uv lock` command fails, or
    when a requirement is not updated because its package has more than one
    entry in the same category, which `uv add` cannot handle. Requirements
    that are skipped for other reasons, such as when PyPI lists no releases
    of their package, are listed as skipped in the summary table, and don't
    change the exit status.

    "Groups" refers to dependency groups while "extras" refers to
    categories of optional dependencies.

    Options can also be set in the [tool.bump-minimum-dependencies] table
    of pyproject.toml, with keys named like the options without their
    leading dashes (such as `drop-months = 36` or `skip-package =
    ["numpy"]`), except --pyproject-file, --dry-run and --lock. Options given on
    the command line take precedence over the table, and a list given on
    the command line replaces the table's list. The table can also set
    drop-months and cooldown-months for all dependency groups or extras,
    or for one of them, which then take precedence over the command line.
    """
    level = _LOGGING_LEVELS[verbosity]
    configure_logging(level)
    if settings := ctx.meta.get(f"{_META_PREFIX}settings"):
        logger.info(
            f"Settings from [tool.{TOOL_TABLE}] in {pyproject_file}: "
            + ", ".join(f"{name}={value!r}" for name, value in settings.items())
        )

    if free_threaded and not require_wheels:
        msg = "--free-threaded needs --require-wheels."
        raise click.ClickException(msg)

    if cooldown_months > drop_months:
        cooldown_months_was_provided: bool = ctx.get_parameter_source(
            "cooldown_months"
        ) in {ParameterSource.COMMANDLINE, ParameterSource.DEFAULT_MAP}
        if cooldown_months_was_provided:
            msg = (
                f"--cooldown-months={cooldown_months}"
                f"{_source_description(ctx, 'cooldown_months')} cannot exceed "
                f"--drop-months={drop_months}"
                f"{_source_description(ctx, 'drop_months')}."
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
        no_core=no_core,
        skip_extra=skip_extra,
        skip_group=skip_group,
        skip_package=skip_package,
        verbosity=level,
        dry_run=dry_run,
        lock=lock,
        bump_markers=bump_markers,
        require_wheels=require_wheels,
        wheel_platform=wheel_platform,
        free_threaded=free_threaded,
        category_windows=ctx.meta.get(f"{_META_PREFIX}category_windows"),
        today=None if today is None else today.date(),
    )

    try:
        bump_minimum_dependencies = bump.BumpMinimumDependencies(inputs=inputs)
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    _warn_overridden_months(ctx, bump_minimum_dependencies)

    report = bump_minimum_dependencies.run()

    if report.planned or report.skipped:
        Console(stderr=True).print(report.table())
    else:
        labels = ", ".join(
            category.label
            for category in bump_minimum_dependencies.categories_to_update
        )
        click.echo(
            f"No requirements need updating (categories checked: {labels})."
            if labels
            else "No categories to update.",
            err=True,
        )

    if not report.succeeded:
        ctx.exit(1)
