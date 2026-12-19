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
That workflow runs only on Ubuntu; `.github/workflows/ci-comprehensive.yml` runs the tests on macOS and Windows, but only when started by hand on `main`.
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
It first renames the files from the previous run to `bump.previous.log`, `bump.previous.diff` and `bump.previous.status`.
To compare runs before and after a change to the code without the date also changing, pass the same `-- --today=YYYY-MM-DD` to both.
`nox -s summarize_bumps` then writes `example_pyprojects/SUMMARY.md`, which gives each project's outcome, lists crashes and errors, and counts the warnings by message, with package names, requirements and versions replaced by placeholders; read it first when looking for problems.
Its "Changed since the previous run" section compares each project's outcome, changes and warnings with those of the previous run.

## Architecture

A run goes through these steps; the docstrings have the details:

1. `main.py` turns the command line options and the `[tool.bump-minimum-dependencies]` table into an `Inputs` object, and calls `BumpMinimumDependencies(inputs).run()`.
1. `plan()` returns a `PlannedBump` for every update, without changing anything.
1. `apply()` runs a separate `uv add --frozen` for each one (or prints the commands with `--dry-run`), so that when one fails, the others are still made.
1. `run()` returns a `BumpReport`, from which `main()` prints the summary table and gets the exit status.

The modules, with the constraints that are easy to miss:

- `main.py` defines the click command.
  The command line takes precedence over the table, and the table over the built-in defaults, because `_read_tool_table()` puts the table into `ctx.default_map`.
  It is the callback of both eager options, `--no-config` and `--pyproject-file`, and reads the table when the last of the two is processed, since click processes eager options given on the command line first.
  The README's Usage section, between `<!-- usage-start -->` and `<!-- usage-end -->`, is a copy of `--help` output (wrapped at `HELP_WIDTH`), so update it when options change; `test_readme_usage_matches_help` in `tests/test_main.py` checks it.
- `exit_status.py` (`ExitStatus`) defines the exit statuses, which are part of the public interface; when several apply, the lowest nonzero one is used.
  They are also listed in the "Exit codes" section of the README, and `--help` summarizes the reasons without the numbers, so update both when they change.
- `inputs.py` (`Inputs`) holds the normalized options and computes `today`, `drop_date`, and `cooldown_date` (in UTC).
  The hidden `--today=YYYY-MM-DD` option replaces today's date, to make runs reproducible.
  The `--only-*` options imply skipping the other categories, and that logic lives here.
- `config.py` checks the table and turns it into the `default_map`.
  The options it can set are read from the click command itself, so a new option can be set in the table unless it is hidden, has `expose_value=False`, or is added to `NOT_SETTABLE`.
  The `groups` and `extras` subtables are not options: they are read into `Window`s of drop and cooldown months, passed to `Inputs(category_windows=...)`.
  Unlike the rest of the table, these periods take precedence over `--drop-months` and `--cooldown-months`.
- `pyproject.py` (`PyProject`) is a read-only view of the TOML file that parses each category into a set of `packaging` `Requirement`s.
  The sets leave out entries that can't be parsed (`invalid_requirements()`) and merge identical ones (`requirement_counts()` counts them separately).
- `pypi.py` (`PyPIClient`) fetches release metadata from the PyPI Simple JSON API, excluding yanked releases and prereleases.
  `BumpMinimumDependencies` shares one client, so each package is fetched once per run.
- `bump.py` has the core logic:
  - `select_minimum_version()` is a pure function of a package's release dates and the drop and cooldown dates.
    It picks the oldest minor release between the drop date and the cooldown date, or else the newest one before the drop date, or else the earliest release.
    `_adjust_micro` then bumps the micro version for pre-1.0 packages or for minors with many micro releases.
    With `--require-wheels`, releases without wheels are dropped before selecting, except that targets no release has wheels for are not checked.
  - `BumpSinglePackage` calls it for one package, after dropping releases that don't support the lowest Python allowed by `project.requires-python`, because uv can't lock them.
    That check ignores upper bounds in Requires-Python, to match uv.
  - `combine_requirements` uses `dep_logic` to intersect the original specifier with `>=<new_min>`.
    It keeps the original when the intersection is empty, or when the original already implies the new lower bound, rather than rewriting it into an equivalent form such as `~=`.
    When the result would need multiple `!=`, it raises `BrokenSpecifierError`.
  - `Category` (kind `project`, `group` or `extra`, plus a name) knows its `uv add` flags and how to read its requirements from `PyProject`.
    `inputs_for(category)` gives the `Inputs` to plan it with, which have other dates when the table sets periods for it, so use these rather than `self.inputs` for anything that depends on the dates.
  - `BumpMinimumDependencies` decides which requirements to update.
    It skips the project itself, URL requirements, and packages with an entry in `[tool.uv.sources]`.
    When any requirement for a package in a category has a marker, it skips every requirement for that package in that category, unless `--bump-markers` is given and that is the package's only requirement there, since it would be unclear which one `uv add` would replace.
    `uv add` can't update a package with more than one entry in a category, even identical ones, so such a package gets one `PlannedBump` with a `problem`: `apply()` doesn't run `uv add` for it and reports it as failed, also for a dry run.
    One bad package never aborts the run: failures while planning are logged and recorded as `SkippedRequirement`s, which change the exit status only when PyPI can't be reached or for an unexpected exception.
    Updates are sorted, so that the summary table is the same from run to run.
    With `--lock`, `uv lock --check` runs before the `uv add` commands, also for a dry run, so that a lockfile that was already out of date doesn't get unrelated changes.
- `wheels.py` decides whether a release has wheels for a set of `WheelTarget`s (a CPython minor version, the lowest that `requires-python` allows, and a named platform from `PLATFORMS`).
  Unlike the check in `BumpSinglePackage`, it honors upper bounds in a wheel's Requires-Python.
  Pure-Python packages are not checked.
  For a requirement with a marker, only the targets that the marker allows are checked.
  The "Wheels" column of the summary table is filled in by `BumpMinimumDependencies._wheel_status()`, whether or not wheels are required, and leaves out free-threaded targets.
- `logging.py` provides a shared rich-based `logger`.
  Log messages and the summary table go to stderr, so that stdout has only the uv commands printed by `--dry-run`.
  Use `stderr_console()` for such output, since it is wide enough to keep CI logs from being wrapped at rich's default of 80 columns.
- `utils.py` handles version and requirement normalization and parses PyPI filenames into versions.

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
- Publishing a GitHub release runs `.github/workflows/publish.yml`, which uploads the package to PyPI.
  It fails unless the release's tag is `v` followed by `project.version` in `pyproject.toml`, so update the version first.
