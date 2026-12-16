# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A CLI (`bump-minimum-dependencies`, entry point `bump_minimum_dependencies.main:main`) that raises the lower bounds of requirements in a `pyproject.toml` based on how long ago each minor release first appeared on PyPI, in the spirit of SPEC 0. It changes `pyproject.toml` only by shelling out to `uv add --frozen`; it never writes the TOML itself. It runs the uv installed with the package (from `uv.find_uv_bin()`, falling back to `uv` on `PATH`), and adds `--project=<dir>` when `--pyproject-file` is not in the current directory.

## Commands

The checks are nox sessions (the CI matrix in `.github/workflows/ci.yml` runs the same ones). `noxfile.py` carries inline script metadata, so it can run without nox installed:

```shell
uv run noxfile.py -s test-3.15          # or: nox -s test
nox -s test-3.15 -- tests/test_bump.py::test_bumping_single_package   # single test
nox -s lint                              # prek (pre-commit) on all files
nox -s ty                                # type checking (applies --fix by default)
nox -s build
nox -s run -- --dry-run                  # run the CLI on this repo's pyproject.toml
```

Without `--dry-run`, `nox -s run` really bumps this repository's own `pyproject.toml`.

To skip nox for quick iteration: `uv run pytest tests/test_bump.py -k plasmapy`.

`nox -s download_pyprojects`, followed by `nox -s bump_pyproject`, downloads `pyproject.toml` files from large public projects into `example_pyprojects/` and runs the tool on each, printing a diff. Use it for manual smoke testing, not as a pass/fail check.

## Architecture

- `main.py` defines the click command. It turns CLI options into an `Inputs` object and calls `BumpMinimumDependencies(inputs).run()`. The README's Usage section is a copy of `--help` output, so update it when options change. The summary table that `main()` prints has a "Wheels" column when `project.requires-python` is set: `BumpMinimumDependencies._missing_wheels()` records in `PlannedBump.missing_wheels` which wheel platforms the lowest release allowed by each new requirement has no wheels for, whether or not wheels are required; `PlannedBump.unavailable_wheels` and `PlannedBump.pure_python` say which of them no release has wheels for and whether the package is pure Python (`BumpMinimumDependencies._wheel_status()`). For a requirement with a marker (with `--bump-markers`), both the report and `--require-wheels` use only the targets the marker allows, each with the lowest Python version it allows there (`BumpMinimumDependencies._targets_for()`, `wheels.targets_for_marker()`).
- `inputs.py` (`Inputs`) holds the normalized options and computes `today`, `drop_date`, and `cooldown_date` (in UTC) from `--drop-months` and `--cooldown-months`. The `--only-*` options imply skipping the other categories, and that logic lives here.
- `pypi.py` (`PyPIClient`) fetches release metadata from the PyPI Simple JSON API (`https://pypi.org/simple/<normalized-name>/`, with yanked releases and prereleases excluded) through one `requests.Session`, and caches the files of each release (`utils.ReleaseFile`: filename, upload date, Requires-Python) by normalized name; `release_dates()` is derived from them. `BumpMinimumDependencies` shares one client, so each package is fetched once per run.
- `pyproject.py` (`PyProject`) is a read-only view of the TOML file that parses `project.dependencies`, `optional-dependencies`, and `dependency-groups` into `packaging` `Requirement` sets.
- `bump.py` has the core logic, in two layers:
  - `select_minimum_version()` is a pure function of a package's release dates and the drop and cooldown dates. It picks the oldest minor release between the drop date and the cooldown date, or else the newest one before the drop date. If every minor release is newer than the cooldown date, it returns the earliest release. `_adjust_micro` then bumps the micro version for pre-1.0 packages or for minors with many micro releases. Given a `missing_wheels` function (with `--require-wheels`), which returns the targets a version has no wheels for, it first drops releases without wheels and logs which targets the version it would otherwise have chosen lacks. Targets that no release has wheels for are left out of the check (`_ignoring_uncovered_targets()`), and when no release has wheels for all of the rest, wheels are not checked. It warns when requiring wheels moves the selection into the cooldown period. The date-only selection is `_select_by_date()`. `BumpSinglePackage` gets the release dates from a `PyPIClient` and calls it through `oldest_supported_release()`. Unless `--ignore-requires-python` is given, `BumpMinimumDependencies.lowest_python` is the lowest Python allowed by `project.requires-python`, and `BumpSinglePackage` first drops releases none of whose files allow it (`wheels.allows_python(..., ignore_upper_bounds=True)`, matching uv), raising `NoSupportedReleasesError` when none is left.
  - `combine_requirements` uses `dep_logic` to intersect the original specifier with `>=<new_min>`. When the intersection is empty, it keeps the original. When the result contains `||` (multiple `!=`), it raises `BrokenSpecifierError`.
  - `Category` (kind `project`, `group` or `extra`, plus a name) knows its `uv add` flags and how to read its requirements from `PyProject`. `BumpMinimumDependencies.categories_to_update` lists the categories to update (validating `--only-*`/`--skip-*` for groups and extras in one place), and `plan_category()` plans each one.
  - `BumpMinimumDependencies` decides which requirements and categories to update. It skips the project itself, URL requirements, and packages with an entry in `[tool.uv.sources]` (`PyProject.uv_source_names`). When any requirement for a package in a category has a marker, it skips every requirement for that package in that category, unless `--bump-markers` is given and that is the package's only requirement in the category; the marker is then appended to the new requirement so that `uv add` replaces the matching entry. It catches per-package failures and logs them (known failures as warnings, unexpected exceptions as errors with a traceback), so one bad package never aborts the run. Its `plan()` returns a `PlannedBump` (original requirement, new requirement, group or extra) for every update without changing anything, and `apply(plan)` runs a separate `uv add --frozen [--group=X | --optional=X] <req>` for each one, or prints the commands with `--dry-run`. When one `uv add` fails, it logs the failure, continues with the rest, and returns the failures. `run()` does both and returns a `BumpReport`, which `main()` prints as a summary table on stderr.
- `wheels.py` decides whether a release has wheels for a set of `WheelTarget`s (a CPython minor version and a named platform from `PLATFORMS`). `wheel_targets()` pairs the lowest Python allowed by `requires-python` (`PyProject.requires_python`) with each platform; `has_compatible_wheel()` and `missing_wheel_targets()` compare wheel filenames with the tags from `packaging.tags`; given `ReleaseFile`s, a wheel also counts only if its own Requires-Python allows the target's Python (`allows_python()`, which, unlike uv's resolver, honors upper bounds). Linux targets accept manylinux wheels for glibc ≤ 2.28 and macOS targets accept wheels for macOS ≤ 14. `BumpMinimumDependencies` builds the targets from `--require-wheels` and `--wheel-platform` (`Inputs.require_wheels`, `Inputs.wheel_platforms`), raising `ValueError` when `requires-python` is missing, and `BumpSinglePackage.missing_wheel_targets()` and `has_wheels()` check a version against them. `BumpSinglePackage.oldest_supported_release()` skips the check for pure-Python packages, whose newest release has only `none-any` wheels (`is_pure_python`, `wheels.has_only_pure_wheels()`).
- `logging.py` provides a shared rich-based `logger` and the `package_prefix()` helper used in messages. `utils.py` handles version and requirement normalization and parses PyPI filenames into versions.

## Testing notes

- Tests don't make live requests to PyPI. An autouse fixture in `tests/conftest.py` answers PyPI Simple API requests from trimmed responses recorded in `tests/data/pypi/<normalized-name>.json` (for each version, every non-yanked wheel plus the earliest other file and the earliest yanked file; files recorded before wheels were kept have only the earliest files); run the tests with `RECORD_PYPI=<name>,<name>` to record new or updated responses for those packages, or `RECORD_PYPI=1` for every package the tests request (this needs network access). Tests marked `network` make live requests; deselect them with `-m "not network"`. Time is pinned with `pytest-freezer` (`freezer.move_to(...)`), and the expected results depend on that date and on the recorded responses.
- `test_bumping_minimum_requirements` in `tests/test_bump.py` is parametrized over an explicit list of subdirectories of `tests/data/`, and each entry sets its own frozen date and `Inputs` keyword arguments. Each subdirectory has a `pyproject.toml` and a `pyproject.expected.toml` that must match exactly after the run, including any normalization by uv. By convention, the directory suffix is `<drop>_<cooldown>` months. The steps for adding a case are in `tests/data/README.md`. `tests/data/simple_pyproject/` is used by `tests/test_pyproject.py` instead.
- pytest runs with `--doctest-modules` (set by `tool.pytest.ini_options.addopts` in `pyproject.toml`), so docstring examples in `src/` are executed, by `nox -s test` and by plain `uv run pytest` alike.

## Conventions

- `requires-python >= 3.13`. Ruff enables a large rule set with numpy-style docstrings (see `pyproject.toml`). Inline suppressions use the `# ruff:ignore[CODE]` form rather than `# noqa`.
- Pre-commit hooks (run by prek) include `pyproject-fmt`, `uv-lock`, `mdformat`, `codespell`, and `typos`, so edits to `pyproject.toml` or Markdown may be reformatted automatically.
