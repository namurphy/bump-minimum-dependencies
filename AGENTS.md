# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A CLI (`bump-minimum-dependencies`, entry point `bump_minimum_dependencies.main:main`) that raises the lower bounds of requirements in a `pyproject.toml` based on how long ago each minor release first appeared on PyPI, in the spirit of SPEC 0.
It changes `pyproject.toml` only by shelling out to `uv add --frozen`; it never writes the TOML itself.
With `--lock` (`Inputs.lock`), when the project's `uv.lock` exists (`BumpMinimumDependencies.lockfile`: the workspace root's for a workspace member, from `uv workspace dir`, or else the one next to `pyproject.toml`) and `uv lock --check` passes before any change, it then runs `uv lock` once.
Locking is opt-in, and `--lock` is in `config.NOT_SETTABLE` so that the `[tool.bump-minimum-dependencies]` table cannot turn it on, because `uv lock` can run the build backend chosen by the repository (for dynamic metadata), which is unsafe for a repository that isn't trusted.
It runs the uv installed with the package (from `uv.find_uv_bin()`, falling back to `uv` on `PATH`), and adds `--project=<dir>` when `--pyproject-file` is not in the current directory.

## Commands

The checks are nox sessions (the CI matrix in `.github/workflows/ci.yml` runs the same ones).
`noxfile.py` carries inline script metadata, so it can run without nox installed:

```shell
uv run noxfile.py -s test-3.15          # or: nox -s test
nox -s test-3.15 -- tests/test_bump.py::test_bumping_single_package   # single test
nox -s test_lowest                       # lowest allowed versions of direct dependencies, without uv.lock
nox -s lint                              # prek (pre-commit) on all files
nox -s ty                                # type checking (applies --fix by default)
nox -s build
nox -s run -- --dry-run                  # run the CLI on this repo's pyproject.toml
```

Without `--dry-run`, `nox -s run` really bumps this repository's own `pyproject.toml`, and with `-- --lock` also relocks its `uv.lock`.

To skip nox for quick iteration: `uv run pytest tests/test_bump.py -k plasmapy`.

For trying the CLI by hand, `tests/data/kitchen_sink_12_6/pyproject.toml` has about 85 requirements in several groups and extras, covering typical cases and the edge cases of the other tests, with a `[tool.bump-minimum-dependencies]` table.
Its comments give each expected result, and its header says how to reproduce `pyproject.expected.toml` on a copy with `--today=2026-08-18`; `test_cli_kitchen_sink` in `tests/test_main.py` checks it.
When adding an edge case to it, also add it to `pyproject.expected.toml`.

`nox -s download_pyprojects`, followed by `nox -s bump_pyproject`, downloads `pyproject.toml` files from large public projects into `example_pyprojects/` and runs the tool on each, printing a diff.
Use it for manual smoke testing, not as a pass/fail check.
To run it on only some projects, set `BUMP_PROJECTS` to their comma-separated directory names (e.g., `BUMP_PROJECTS=pallets__flask,numpy__numpy`); arguments after `--` go to the tool.
In each project's directory, `bump_pyproject` writes the tool's output (at INFO level unless the arguments set `--verbosity`) to `bump.log`, the changes to `bump.diff`, and the exit status to `bump.status`.
To compare runs before and after a change to the code without the date also changing, pass the same `-- --today=YYYY-MM-DD` to both.
`nox -s summarize_bumps` then writes `example_pyprojects/SUMMARY.md`, which gives each project's outcome, lists crashes and errors, and counts the warnings by message, with package names, requirements and versions replaced by placeholders; read it first when looking for problems.

## Architecture

- `main.py` defines the click command.
  It turns CLI options into an `Inputs` object and calls `BumpMinimumDependencies(inputs).run()`.
  The eager `--no-config` and `--pyproject-file` options share the callback `_read_tool_table()`, which reads the `[tool.bump-minimum-dependencies]` table (`PyProject.tool_settings`) into `ctx.default_map`, so the command line takes precedence over the table, and the table over the built-in defaults.
  The table is read by whichever of the two options is processed last, since click processes eager options given on the command line first.
  The README's Usage section, between `<!-- usage-start -->` and `<!-- usage-end -->`, is a copy of `--help` output (wrapped at `HELP_WIDTH`), so update it when options change; `test_readme_usage_matches_help` in `tests/test_main.py` checks it.
  `--verbosity` (and the `verbosity` key of the table) takes the logging level in lower case only; `main()` turns it into the upper-case level name (`_LOGGING_LEVELS`) that `configure_logging()` and `Inputs.verbosity` take.
  The summary table that `main()` prints has a "Wheels" column when `project.requires-python` is set: `BumpMinimumDependencies._missing_wheels()` records in `PlannedBump.missing_wheels` which wheel platforms the lowest release allowed by each new requirement has no wheels for, whether or not wheels are required; `PlannedBump.unavailable_wheels` and `PlannedBump.pure_python` say which of them no release has wheels for and whether the package is pure Python, and `PlannedBump.wheel_platforms` which platforms were checked (`BumpMinimumDependencies._wheel_status()`); when no release has wheels for any of them, the cell says "no release has any" without listing them (`_wheels_cell()`).
  For a requirement with a marker (with `--bump-markers`), both the report and `--require-wheels` use only the targets the marker allows, each with the lowest Python version it allows there (`BumpMinimumDependencies._targets_for()`, `wheels.targets_for_marker()`).
- `inputs.py` (`Inputs`) holds the normalized options and computes `today`, `drop_date`, and `cooldown_date` (in UTC) from `--drop-months` and `--cooldown-months`.
  The hidden `--today=YYYY-MM-DD` option (`Inputs(today=...)`) replaces today's date, to make runs reproducible.
  The `--only-*` options imply skipping the other categories, and that logic lives here.
  `Inputs.category_window()` gives the periods set in the table for a category, falling back from its name to its kind, and `Inputs.with_months()` copies the inputs with other periods and the same `today`.
- `pypi.py` (`PyPIClient`) fetches release metadata from the PyPI Simple JSON API (`https://pypi.org/simple/<normalized-name>/`, with yanked releases and prereleases excluded) through one `requests.Session`, and caches the files of each release (`utils.ReleaseFile`: filename, upload date, Requires-Python) by normalized name; `release_dates()` is derived from them, and `excluded_versions()` lists the prereleases and yanked versions left out, which `BumpSinglePackage` uses to say why a package has no releases (`NoReleasesError`).
  `BumpMinimumDependencies` shares one client, so each package is fetched once per run.
- `config.py` checks the table and turns it into the `default_map` (`settings_from_table()`).
  Its keys are the long names of the options without dashes; the options it can set (`settable_options()`) are read from the click command itself, leaving out hidden options, options with `expose_value=False` (such as `--no-config`), and those in `NOT_SETTABLE` (`--pyproject-file`, `--dry-run`).
  It raises `ConfigError` for an unknown key (suggesting the closest one) or a value of the wrong TOML type, and checks the value with the option's click type.
  The `groups` and `extras` subtables are not options: `category_windows_from_table()` reads them into `Window`s (drop and cooldown months, either possibly `None`), keyed by category kind and normalized name, or `None` for every category of that kind, and `main()` passes them to `Inputs(category_windows=...)`.
- `pyproject.py` (`PyProject`) is a read-only view of the TOML file that parses `project.dependencies`, `optional-dependencies`, and `dependency-groups` into `packaging` `Requirement` sets.
  The sets leave out entries that can't be parsed; `invalid_requirements()` lists those of one category, and `BumpMinimumDependencies.plan_category()` logs a warning for each, without changing the exit status.
- `bump.py` has the core logic, in two layers:
  - `select_minimum_version()` is a pure function of a package's release dates and the drop and cooldown dates.
    It picks the oldest minor release between the drop date and the cooldown date, or else the newest one before the drop date.
    If every minor release is newer than the cooldown date, it returns the earliest release.
    `_adjust_micro` then bumps the micro version for pre-1.0 packages or for minors with many micro releases.
    Given a `missing_wheels` function (with `--require-wheels`), which returns the targets a version has no wheels for, it first drops releases without wheels and logs which targets the version it would otherwise have chosen lacks.
    Targets that no release has wheels for are left out of the check (`_ignoring_uncovered_targets()`), and when no release has wheels for all of the rest, wheels are not checked.
    It warns when requiring wheels moves the selection into the cooldown period.
    The date-only selection is `_select_by_date()`.
    `BumpSinglePackage` gets the release dates from a `PyPIClient` and calls it through `oldest_supported_release()`.
    `BumpMinimumDependencies.lowest_python` is the lowest Python allowed by `project.requires-python`, and `BumpSinglePackage` first drops releases none of whose files allow it (`wheels.allows_python(..., ignore_upper_bounds=True)`, matching uv), raising `NoSupportedReleasesError` when none is left.
  - `combine_requirements` uses `dep_logic` to intersect the original specifier with `>=<new_min>`.
    When the intersection is empty, or equals the original (so the original already implies the new lower bound), it keeps the original, rather than rewriting it into an equivalent form such as `~=`.
    When the intersection is empty, it logs at INFO level that the original is kept.
    When the result contains `||` (multiple `!=`), it raises `BrokenSpecifierError`, whose message gives the new lower bound.
  - `Category` (kind `project`, `group` or `extra`, plus a name) knows its `uv add` flags and how to read its requirements from `PyProject`.
    `BumpMinimumDependencies.categories_to_update` lists the categories to update (validating `--only-*`/`--skip-*` for groups and extras in one place), and `plan_category()` plans each one.
  - `BumpMinimumDependencies` decides which requirements and categories to update.
    It skips the project itself, URL requirements, and packages with an entry in `[tool.uv.sources]` (`PyProject.uv_source_names`).
    When any requirement for a package in a category has a marker, it skips every requirement for that package in that category, unless `--bump-markers` is given and that is the package's only requirement in the category; the marker is then appended to the new requirement so that `uv add` replaces the matching entry.
    These skips are logged at INFO level with the reason (`_log_marker_skips()`).
    A package with more than one entry in a category (counted by `PyProject.requirement_counts()`, which, unlike the requirement sets, counts identical entries) cannot be updated by `uv add`, so when any of its entries needs updating, it gets one planned update for its entries combined, with a `PlannedBump.problem` (`_plan_multiple_entries()`): `apply()` doesn't run `uv add` for it (also for a dry run) and reports it as failed, and `_multiple_entries_problem()` logs a warning that suggests a combined requirement (`_combined_requirement()`), with the new lower bound when one can be found (`_quiet_new_requirement()`, which logs nothing), or, for identical entries, says to remove the duplicates and gives the new requirement.
    It catches per-package failures and logs them (known failures as warnings, unexpected exceptions as errors with a traceback), each naming the requirement and its category (`_cannot_update()`), so one bad package never aborts the run.
    It records each requirement skipped that way, with the reason, as a `SkippedRequirement` in `BumpMinimumDependencies.skipped` (reset by each `plan()`); `BumpReport.skipped` holds them, and the summary table lists them as "skipped" with numbered notes, by category (`BumpReport._rows()`).
    Skipping a requirement changes the exit status only when `SkippedRequirement.exit_status` is set, which it is when a request to PyPI fails other than with a 404, or for an unexpected exception.
    `inputs_for(category)` gives the `Inputs` that `plan_category()` plans a category with: `self.inputs` itself for project dependencies and for categories with no periods of their own, or else a copy with the periods from `Inputs.category_window()`, falling back to the top-level ones, with a cooldown longer than the drop period shortened to it.
    These periods take precedence over `--drop-months` and `--cooldown-months`; `main()` warns about each category they don't apply to (`categories_with_own_window()`), and `BumpReport.category_dates` gives the summary table's caption the dates of each category planned with its own periods.
    Periods set for an undefined group or extra are ignored with a warning (`_warn_undefined_windows()`).
    Its `plan()` returns a `PlannedBump` (original requirement, new requirement, group or extra) for every update without changing anything, in category order and, within a category, sorted by package name and then requirement (so that the summary table is the same from run to run), and `apply(plan)` runs a separate `uv add --frozen [--group=X | --optional=X] <req>` for each one, or prints the commands with `--dry-run`.
    When one `uv add` fails, it logs the command and uv's captured error output (without a Python traceback), continues with the rest, and returns the failures. uv commands that change files run through `_run_uv()`, which returns a one-line reason for a failure (`_uv_error_summary()`); `BumpReport.failure_reasons` holds the reason for each failed update, and the summary table shows them as numbered notes under the table.
    Before the `uv add` commands, `_should_lock()` runs `uv lock --check` (also for a dry run) when `--lock` was given and `uv.lock` exists; if it passes and at least one update succeeded, `_lock()` runs (or, with `--dry-run`, prints) `uv lock` afterwards.
    `run()` does both and returns a `BumpReport`, whose `lock_status` (`"updated"`, `"failed"`, `"dry run"`, or `None` when the lockfile wasn't to be updated, including when `--lock` wasn't given) becomes the caption of the summary table that `main()` prints on stderr.
    When nothing is to be updated or skipped, `main()` prints a line that lists the categories checked instead.
    `main()` exits with `BumpReport.exit_status`, the lowest nonzero `ExitStatus` (in `exit_status.py`) that applies: an unexpected error for a requirement (1), `uv add` failed (4), `uv lock` failed (5), a package has several entries in a category (6), or a request to PyPI failed (7).
    `main()` exits with 2, click's status for usage errors, when the options are invalid (`_InvalidOptionsError`), also when they come from the `[tool.bump-minimum-dependencies]` table.
    It exits with 3 (`_InvalidPyprojectError`) when `pyproject.toml` can't be read, has invalid settings in that table, or lacks something the options need, such as `requires-python` for `--require-wheels`.
    The exit statuses are also listed in the "Exit codes" section of the README, and `--help` summarizes the reasons without the numbers, so update both when they change.
- `wheels.py` decides whether a release has wheels for a set of `WheelTarget`s (a CPython minor version and a named platform from `PLATFORMS`).
  `wheel_targets()` pairs the lowest Python allowed by `requires-python` (`PyProject.requires_python`) with each platform; `has_compatible_wheel()` and `missing_wheel_targets()` compare wheel filenames with the tags from `packaging.tags`; given `ReleaseFile`s, a wheel also counts only if its own Requires-Python allows the target's Python (`allows_python()`, which, unlike uv's resolver, honors upper bounds).
  Linux targets accept manylinux wheels for glibc ≤ 2.28 and macOS targets accept wheels for macOS ≤ 14.
  A target can be the free-threaded build (`WheelTarget.free_threaded`, ABI `cp3XYt`, which can't use `abi3` wheels); `--free-threaded` (`Inputs.free_threaded`) makes `wheel_targets(..., free_threaded=True)` add one on each platform, for the lowest Python ≥ 3.13 allowed by `requires-python`.
  The Wheels column of the summary table doesn't include them.
  `BumpMinimumDependencies` builds the targets from `--require-wheels` and `--wheel-platform` (`Inputs.require_wheels`, `Inputs.wheel_platforms`), raising `ValueError` when `requires-python` is missing, and `BumpSinglePackage.missing_wheel_targets()` and `has_wheels()` check a version against them.
  `BumpSinglePackage.oldest_supported_release()` skips the check for pure-Python packages, whose newest release has only `none-any` wheels (`is_pure_python`, `wheels.has_only_pure_wheels()`).
- `logging.py` provides a shared rich-based `logger`, which `configure_logging()` sends to stderr so that stdout has only the uv commands printed by `--dry-run`, and the `package_prefix()` helper used in messages.
  Log messages and the summary table use the console from `stderr_console()`, which is 160 columns wide when stderr is not a terminal and `COLUMNS` is not set, so that CI logs aren't wrapped at rich's default of 80 columns.
  `utils.py` handles version and requirement normalization and parses PyPI filenames into versions.

## Testing notes

- Tests don't make live requests to PyPI.
  An autouse fixture in `tests/conftest.py` answers PyPI Simple API requests from trimmed responses recorded in `tests/data/pypi/<normalized-name>.json` (for each version, every non-yanked wheel plus the earliest other file and the earliest yanked file; files recorded before wheels were kept have only the earliest files); run the tests with `RECORD_PYPI=<name>,<name>` to record new or updated responses for those packages, or `RECORD_PYPI=1` for every package the tests request (this needs network access).
  Tests marked `network` make live requests; deselect them with `-m "not network"`.
  Time is pinned with `pytest-freezer` (`freezer.move_to(...)`), and the expected results depend on that date and on the recorded responses.
- `test_bumping_minimum_requirements` in `tests/test_bump.py` is parametrized over an explicit list of subdirectories of `tests/data/`, each made by `case(subdir, date, note=None, **kwargs)`, which sets the frozen date and `Inputs` keyword arguments (with `verbosity` defaulting to `DEFAULT_TEST_VERBOSITY`) and uses the subdirectory as the test ID; `note` explains a non-obvious result and is shown when the case fails.
  Each subdirectory has a `pyproject.toml` and a `pyproject.expected.toml` that must match exactly after the run, including any normalization by uv.
  Running with `UPDATE_EXPECTED=1` writes the actual result to `pyproject.expected.toml` instead of failing; review the result with `git diff tests/data/`.
  By convention, the directory suffix is `<drop>_<cooldown>` months.
  The steps for adding a case are in `tests/data/README.md`.
  A case that only checks which requirements are updated, and to what, belongs instead in `test_planned_updates`, which plans the updates for an inline `pyproject.toml` without running uv.
  `tests/data/simple_pyproject/` is used by `tests/test_pyproject.py` instead.
- Tests that run `BumpMinimumDependencies.run()` or `apply()` without real uv replace `subprocess.run`.
  The replacement must return a `subprocess.CompletedProcess`, because finding the lockfile (`BumpMinimumDependencies.lockfile`) runs `uv workspace dir` and reads its output.
  The `fake_uv` fixture in `tests/test_bump.py` (`FakeUv`) records the commands, except `uv workspace dir`, and can make `uv lock --check`, `uv lock` or `uv add` fail.
  The `locking_bumper` fixture is like `basic_bumper` but with `Inputs(lock=True)`.
  The `tests/data/` cases have no `uv.lock` and don't give `lock`, so `uv lock` never runs there.
- pytest runs with `--doctest-modules` (set by `tool.pytest.ini_options.addopts` in `pyproject.toml`), so docstring examples in `src/` are executed, by `nox -s test` and by plain `uv run pytest` alike.

## Conventions

- `requires-python >= 3.13`.
  Ruff enables a large rule set with numpy-style docstrings (see `pyproject.toml`).
  Inline suppressions use the `# ruff:ignore[CODE]` form rather than `# noqa`.
- Pre-commit hooks (run by prek) include `pyproject-fmt`, `uv-lock`, `mdformat`, `codespell`, and `typos`, so edits to `pyproject.toml` or Markdown may be reformatted automatically.
- In this file, put each sentence on its own line, so that pull requests that change different sentences of a paragraph don't conflict.
  mdformat keeps these line breaks.
- Update `CHANGELOG.md` in pull requests that change the API (such as command line options or `[tool.bump-minimum-dependencies]` settings) or make other major changes that end users would care about, but not for minor changes.
  Add a succinct bullet point to the section for the upcoming release.
