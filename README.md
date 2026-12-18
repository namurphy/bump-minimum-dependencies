# bump-minimum-dependencies

Automatically bump the minimum allowed versions of dependencies in `pyproject.toml` based on the time since first release, with a cooldown period. ⬆️

Inspired by [SPEC 0]. 🧪

## Motivation

Determining the minimum requirements of a Python package requires balancing competing tradeoffs.
Lengthy support windows increase maintenance burden, prevent developers from using new features and assuming bugfixes, and lead to more complicated code.
Short support windows increase the risk of dependency conflicts.
Automatically bumping minimum requirements in a predictable way saves time and balances these tradeoffs.

## Usage

<!-- usage-start -->

```groff
Usage: bump-minimum-dependencies [OPTIONS]

  Bump minimum versions of dependencies in pyproject.toml.

  This tool updates pyproject.toml via `uv add --frozen` to drop support for
  minor versions of package dependencies based on the time since the minor
  version was first released, where package versions may be given by
  `<MAJOR>.<MINOR>` or `<MAJOR>.<MINOR>.<MICRO>`. Versions with more parts,
  such as `4.11.0.86`, belong to the minor series given by their first two
  parts. Exact version specifiers and upper limits are preserved.

  For pre-1.0 version numbers or when a `<MAJOR>.<MINOR>` release has numerous
  micro releases, `<MICRO>` will be bumped to the last micro release prior to
  the drop date.

  Existing requirements will not be changed when the new minimum version is
  incompatible with old requirements, a requirement has markers (unless
  --bump-markers is given), or there are multiple `!=` exclusions in the
  combined requirement. Requirements for the project itself, requirements
  given by a URL, and packages with an entry in `[tool.uv.sources]` are
  skipped.

  uv.lock is not updated unless --lock is given. Then, when the project's
  uv.lock (in the workspace root, for a workspace member) exists and is up to
  date before any changes, `uv lock` is run after the updates so that uv.lock
  stays up to date.

  The exit status is 1 when any `uv add` or `uv lock` command fails, or when a
  requirement is not updated because its package has more than one entry in
  the same category, which `uv add` cannot handle. Requirements that are
  skipped for other reasons, such as when PyPI lists no releases of their
  package, are listed as skipped in the summary table, and don't change the
  exit status.

  "Groups" refers to dependency groups while "extras" refers to categories of
  optional dependencies.

  Options can also be set in the [tool.bump-minimum-dependencies] table of
  pyproject.toml, with keys named like the options without their leading
  dashes (such as `drop-months = 36` or `skip-package = ["numpy"]`), except
  --pyproject-file, --dry-run and --lock. Options given on the command line
  take precedence over the table, and a list given on the command line
  replaces the table's list. The table can also set drop-months and cooldown-
  months for all dependency groups or extras, or for one of them, which then
  take precedence over the command line.

Options:
  --no-config                     Ignore the [tool.bump-minimum-dependencies]
                                  table in pyproject.toml.
  --pyproject-file FILE           Path to pyproject.toml.  [default:
                                  pyproject.toml]
  --drop-months FLOAT RANGE       Drop minor releases older than this many
                                  months ago.  [default: 24; x>=0]
  --cooldown-months FLOAT RANGE   Keep at least one minor release this old
                                  when possible.  [default: 21; x>=0]
  --only-package TEXT             Name of a package to update. May be provided
                                  multiple times. When this option is used,
                                  all other packages will be skipped.
  --skip-package TEXT             A package to skip when performing updates.
                                  Can be used multiple times.
  --no-extras                     Do not update extras, except if specified by
                                  --only-extra.
  --only-extra TEXT               An extra to update. Can be used multiple
                                  times. Implies --no-extras, --no-groups, and
                                  --no-core.
  --skip-extra TEXT               An extra to not be updated. Can use multiple
                                  times.
  --only-group TEXT               A dependency group to update. Can use
                                  multiple times. Implies --no-groups, --no-
                                  extras, and --no-core.
  --no-groups                     Do not update dependency groups, except if
                                  specified by --only-group.
  --skip-group TEXT               A dependency group to skip. Can use multiple
                                  times.
  --no-core                       Do not update core project dependencies.
  --dry-run                       Instead of performing updates, print the uv
                                  commands that would be run.
  --lock                          Also update uv.lock: when the project's
                                  uv.lock (in the workspace root, for a
                                  workspace member) exists and is up to date
                                  before any changes, update it with `uv lock`
                                  after the updates. `uv lock` may run code
                                  from the project, so use this only for a
                                  project you trust. Can only be given on the
                                  command line.
  --bump-markers                  Also update requirements with environment
                                  markers when the package has only one
                                  requirement in its category. uv may rewrite
                                  the markers into an equivalent form.
  --require-wheels                Only consider releases with wheels for the
                                  lowest Python version allowed by
                                  project.requires-python, on each --wheel-
                                  platform, so that the minimum versions
                                  install without being built from source.
                                  Packages whose newest release has only pure-
                                  Python wheels are bumped without checking
                                  for them, and platforms that no release of a
                                  package has wheels for are not checked for
                                  that package.
  --wheel-platform [linux-x86_64|linux-aarch64|linux-musl-x86_64|linux-musl-aarch64|macos-arm64|macos-x86_64|windows-amd64|windows-arm64]
                                  A platform to check for wheels, with
                                  --require-wheels and in the summary table's
                                  Wheels column. Can be used multiple times.
                                  Defaults to linux-x86_64, macos-arm64,
                                  windows-amd64. Linux platforms accept
                                  manylinux wheels for glibc 2.28 or older,
                                  linux-musl platforms accept musllinux wheels
                                  for musl 1.2 or older, and macOS platforms
                                  accept wheels for macOS 14 or older.
  --free-threaded                 With --require-wheels, also require wheels
                                  for the free-threaded build of CPython, on
                                  each --wheel-platform, for the lowest Python
                                  version allowed by project.requires-python
                                  that has one (3.13 or newer). The summary
                                  table's Wheels column doesn't include them.
  --verbosity [debug|info|warning|error|critical]
                                  Logging verbosity level.  [default: warning]
  --version                       Show the version and exit.
  --help                          Show this message and exit.
```

<!-- usage-end -->

## Configuration

Options can also be set in a `[tool.bump-minimum-dependencies]` table of `pyproject.toml`, so that they don't need to be given on every run. Each key is the name of a command line option without its leading dashes. Flags take `true` or `false`, options that can be given more than once take an array of strings, and the others take a number or a string:

```toml
[tool.bump-minimum-dependencies]
drop-months = 36
cooldown-months = 30
require-wheels = true
wheel-platform = ["linux-x86_64", "macos-arm64"]
skip-package = ["numpy"]
skip-group = ["docs"]
```

- Options given on the command line take precedence over the table. A list given on the command line, such as `--skip-package=scipy`, replaces the table's list instead of adding to it.
- `--pyproject-file`, `--dry-run` and `--lock` can only be given on the command line. `--lock` is left out of the table because `uv lock` can run code from the repository.
- An unknown key, or a value of the wrong type, is an error.
- The table is read only from the file given by `--pyproject-file`. For a member of a uv workspace, the table in the workspace root's `pyproject.toml` is not read.
- `--no-config` ignores the table, for example to turn off a flag that the table sets to `true`.

### Drop and cooldown periods for dependency groups and extras

The `groups` and `extras` subtables set `drop-months` and `cooldown-months` for dependency groups and extras, which otherwise use the same periods as project dependencies. Their values apply to every dependency group (or extra), and a table named after one of them applies to that one only:

```toml
[tool.bump-minimum-dependencies]
drop-months = 24
cooldown-months = 21

# Every dependency group
[tool.bump-minimum-dependencies.groups]
drop-months = 12
cooldown-months = 9

# Only the docs dependency group
[tool.bump-minimum-dependencies.groups.docs]
drop-months = 6

# Only the test extra
[tool.bump-minimum-dependencies.extras.test]
cooldown-months = 12
```

- Each category uses the most specific value set for it: the one for that dependency group or extra, then the one for every dependency group (or extra), then the top-level value or command line option. In the example, the `docs` group uses a drop period of 6 months, and a cooldown period of 6 months, since the 9 months set for every group is longer than its drop period and is shortened to it.
- These values take precedence over `--drop-months` and `--cooldown-months`, which then apply only to the other categories. A warning names each category that they don't apply to. Use `--no-config` to apply them to every category.
- A cooldown period longer than the drop period in the same table is an error. An entry for a dependency group or extra that is not defined is ignored with a warning.
- The summary table gives the drop and cooldown dates of each category whose periods differ from those of project dependencies.

## Examples

To bump core project dependencies, optional dependencies, and dependency groups with the default settings, run:

```shell
bump-minimum-dependencies
```

To bump only plasmapy, run:

```shell
bump-minimum-dependencies --only-package plasmapy
```

To skip updates for numpy and plasmapy, run:

```shell
bump-minimum-dependencies --skip-package numpy --skip-package plasmapy
```

To drop minor versions older than 36 months with a cooldown of 24 months, run:

```shell
bump-minimum-dependencies --drop-months 36 --cooldown-months 24
```

To bump core project dependencies but skip bumping optional dependencies and dependency groups, run:

```shell
bump-minimum-dependencies --no-extras --no-groups
```

To bump project dependencies, optional dependencies, and all but the `doc` dependency group, run:

```shell
bump-minimum-dependencies --skip-group doc
```

To bump only dependency groups, run:

```shell
bump-minimum-dependencies --no-core --no-extras
```

To bump only the `test` dependency group and skip updates to core project dependencies, optional dependencies, and other dependency groups, run:

```shell
bump-minimum-dependencies --only-group=test
```

To require that each new minimum version has wheels for the lowest Python version allowed by `project.requires-python` on Linux (x86-64), macOS (Apple silicon), and Windows (x86-64), run:

```shell
bump-minimum-dependencies --require-wheels
```

## Usage notes

- Please review and test all updates to `pyproject.toml` before accepting them.

  - Use uv's `lowest-direct` [resolution strategy] to run tests in an environment containing the minimum versions of direct dependencies.

- This tool invokes `uv add --frozen` to update dependencies in `pyproject.toml` without syncing virtual environments. Requirements may be normalized upon updates.

- This tool does not update `uv.lock` unless `--lock` is given. With `--lock`, when the project's `uv.lock` exists and is up to date before any changes (according to `uv lock --check`), this tool runs `uv lock` once after the updates so that `uv.lock` stays up to date. `uv lock` keeps the locked versions that still satisfy the new requirements. A `uv.lock` that was already out of date is left alone. For a member of a uv workspace, this is the `uv.lock` in the workspace root (from `uv workspace dir`).

  > [!WARNING]
  > `uv lock --check` and `uv lock` can run code from the repository. When the metadata of the project or of a local dependency (such as a path source in `[tool.uv.sources]`) is dynamic (for example, set by `setup.py`), uv runs its build backend to get it, and the repository chooses that build backend. Give `--lock` only for a repository that you trust, and not, for example, in continuous integration for pull requests from forks. The `[tool.bump-minimum-dependencies]` table cannot set `lock`, so a `pyproject.toml` that you do not trust cannot turn it on.

- Using [dep-logic] allows bump-minimum-dependencies to handle a wide variety of requirements specifiers and perform logical operations to combine multiple requirements specifiers. For example, `>=4.1,<5` and `>=4.2` will be combined into `>=4.2,<5`.

  - If the time-based requirement is mutually exclusive with the original requirement, the original requirement will be preserved.

- Requirements that cannot be updated will be skipped.

- Wheels are prebuilt packages, which install without being built from source. When a release has no wheel for a given platform and Python version, pip and uv build it from its source distribution instead. For packages with compiled code, such as NumPy or SciPy, that needs compilers and sometimes system libraries, can take many minutes, and often fails for older releases on Python versions released after them. This matters most when testing minimum versions, for example with uv's `lowest-direct` [resolution strategy] on the oldest supported Python version: if a minimum version has no wheel there, the test environment has to build it.

  `--require-wheels` raises minimum versions, when needed, to the first releases with wheels for that Python version on common platforms. A pure-Python wheel, such as `py3-none-any`, counts for every platform, while a release with only an sdist counts as having no wheels. When the first release with wheels was made during the cooldown period (see `--cooldown-months`), it is still chosen, and a warning says so. Some packages and platforms are not checked:

  - Packages whose newest release has only pure-Python wheels, since building a pure-Python package from its sdist needs no compilers. Only the newest release decides this, because the tool can't tell whether an sdist is pure Python. This assumes that old sdists still build: an old release is built with the newest version of its build backend unless its sdist pins one, so it can fail to build when the backend has since dropped a feature that its `setup.py` uses. A package whose newest release has only an sdist, while some older releases had wheels, is checked, so its minimum may be raised to a release with wheels.
  - Platforms that no release of a package has wheels for. For a package that has never published Windows wheels, only Linux and macOS are checked, and a package that has only ever published sdists is not checked at all. A warning names the platforms that are not checked.

- When `project.requires-python` is set, the summary table printed after a run has a "Wheels" column. It says whether each new minimum version has wheels for the lowest Python version allowed by `project.requires-python` on Linux (x86-64), macOS (Apple silicon), and Windows (x86-64), or on the platforms given by `--wheel-platform`, and if not, which platforms it has none for. Platforms that no release of the package has wheels for are listed separately, and a pure-Python package (whose newest release has only pure-Python wheels) is marked as not needing them. This is for information only, and doesn't change which versions are chosen.

## Limitations and caveats

- This tool does not guarantee that an environment can be created that includes the minimum allowed versions of all direct dependencies, but this can be tested with `uv lock --resolution=lowest-direct --dry-run`.

- Release dates always come from [PyPI](https://pypi.org), even when the project uses another package index, such as one given by `[tool.uv.index]` or `UV_DEFAULT_INDEX`. The names of privately hosted packages are therefore sent to PyPI, and if an unrelated package on PyPI has the same name, its releases determine the new minimum version. To prevent this, use `--skip-package` for each of these packages, or give each an entry in `[tool.uv.sources]`.

- New minimum versions are chosen from release dates, not from which versions the project works with. Those in project dependencies and extras affect the users of a package from its next release, and can cause dependency conflicts for them. A requirement without a lower bound gains one, and when a requirement has a strict upper limit, few versions may remain (for example, `asv<0.6.5` may become `asv>=0.6.4,<0.6.5`). Use `--no-core --no-extras` to update only dependency groups, which are not part of the published package.

- Minimum versions recorded elsewhere, such as in conda recipes, continuous integration workflows, or comments in `pyproject.toml`, are not updated.

- With `--require-wheels`, only wheels for CPython and the platforms given by `--wheel-platform` are checked. Wheels for the free-threaded build (such as `cp313t`) are checked only with `--free-threaded`, for the lowest Python version allowed by `project.requires-python` that has one (3.13 or newer). Linux targets accept manylinux wheels for glibc 2.28 or older, `linux-musl` targets (for Linux distributions that use musl, such as Alpine Linux) accept musllinux wheels for musl 1.2 or older, and macOS targets accept wheels for macOS 14 or older. These cutoffs are fixed, so that the minimum versions install on Linux distributions with glibc 2.28 or newer, such as RHEL 8 and its rebuilds, and on macOS 14 or newer. A release whose only wheels for a platform need a newer system, such as `macosx_15_0_arm64` wheels, counts as having no wheels for that platform, even where they could be installed.

- Releases whose `Requires-Python` excludes the lowest Python version allowed by `project.requires-python` are left out, because uv requires every dependency to support the project's whole Python range and cannot lock otherwise. As in uv, upper bounds such as `<3.13` are ignored. Packages with no release that supports that Python version are skipped with a warning.

- Requirements that use `==`, `~=`, or multiple `!=` comparisons or non-standard [version specifiers] might not be updated.

- This tool does not update `build-system.requires`. Requirements with markers (such as `'setuptools; python_version > "3.11"'`) are only updated with `--bump-markers`, and only when the package has one requirement in that category. uv may then rewrite the marker into an equivalent form, such as `platform_system == "Windows"` into `sys_platform == 'win32'`. For such a requirement, `--require-wheels` and the "Wheels" column check only the platforms that the marker allows, with the lowest Python version that it allows on each: for example, only Windows for `sys_platform == "win32"`.

## Feature requests and bug reports

To make a feature request, please [raise an issue].

If you discover a bug, please [raise an issue] with a minimal reproducible example (i.e., the `pyproject.toml` file and the `bump-minimum-dependencies` command that was used).

## Related projects

- [scientific-python/spec0-action](https://github.com/scientific-python/spec0-action) — a GitHub action to create quarterly pull requests to perform SPEC 0 updates using a published drop schedule. Unlike `bump-minimum-dependencies`, this tool distinguishes between SPEC 0 core packages and other packages.

- [cgordberg/bump-dependencies](https://github.com/cgoldberg/bump-dependencies) — updates dependency specifiers in `pyproject.toml` to latest compatible versions.

- [hmaarrfk/nep29](https://github.com/hmaarrfk/nep29) — calculator tools for [NEP 29], a precursor to SPEC 0. `nep29` can be used to check the results of `bump-minimum-dependencies`, as in the following example (if uv is installed):

  ```shell
  uvx --python=3.15 --with=setuptools nep29 --n_minor=1 --n_months=12 scipy
  ```

## Changelog

See [`CHANGELOG.md`] for the major changes in each release.

[dep-logic]: https://github.com/pdm-project/dep-logic
[nep 29]: https://github.com/hmaarrfk/nep29
[raise an issue]: https://github.com/heliophysicsPy/bump-minimum-dependencies/issues/new
[resolution strategy]: https://docs.astral.sh/uv/concepts/resolution/#resolution-strategy
[spec 0]: https://scientific-python.org/specs/spec-0000
[version specifiers]: https://packaging.python.org/en/latest/specifications/version-specifiers/#version-specifiers
[`changelog.md`]: https://github.com/heliophysicsPy/bump-minimum-dependencies/blob/main/CHANGELOG.md
