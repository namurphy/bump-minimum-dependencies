# bump-minimum-dependencies

Automatically bump the minimum allowed versions of dependencies in `pyproject.toml` based on the time since first release, with a cooldown period. ⬆️

Inspired by [SPEC 0]. 🧪

## Motivation

Determining the minimum requirements of a Python package requires balancing competing tradeoffs.
Lengthy support windows increase maintenance burden, prevent developers from using new features and assuming bugfixes, and lead to more complicated code.
Short support windows increase the risk of dependency conflicts.
Automatically bumping minimum requirements in a predictable way saves time and balances these tradeoffs.

## Installation

To run the tool without installing it, use [uv]:

```shell
uvx bump-minimum-dependencies
```

To install it as a command, run `uv tool install bump-minimum-dependencies`.

## Examples

```shell
# Bump project dependencies, extras, and dependency groups, defaulting to a drop
# period of 24 months and a cooldown period of 21 months.
bump-minimum-dependencies

# Bump only plasmapy
bump-minimum-dependencies --only-package plasmapy

# Bump everything except numpy and plasmapy
bump-minimum-dependencies --skip-package numpy --skip-package plasmapy

# Drop minor versions older than 36 months, with a cooldown of 24 months
bump-minimum-dependencies --drop-months 36 --cooldown-months 24

# Bump only project dependencies, not extras or dependency groups
bump-minimum-dependencies --no-extras --no-groups

# Bump everything except the doc dependency group
bump-minimum-dependencies --skip-group doc

# Bump only dependency groups
bump-minimum-dependencies --no-core --no-extras

# Bump only the test dependency group
bump-minimum-dependencies --only-group=test

# Require wheels for the lowest Python version allowed by project.requires-python
bump-minimum-dependencies --require-wheels
```

## Usage

<details>
<summary>Output of <code>bump-minimum-dependencies --help</code></summary>

<!-- usage-start -->

```groff
Usage: bump-minimum-dependencies [OPTIONS]

  Bump minimum versions of dependencies in pyproject.toml.

  Lower bounds are raised with `uv add --frozen`, based on the time since each
  minor release first appeared on PyPI. Versions with more than three parts,
  such as `4.11.0.86`, belong to the minor series given by their first two
  parts. Exact version specifiers and upper limits are preserved. For pre-1.0
  versions, and minor releases with numerous micro releases, the micro version
  is also bumped, to the last one before the drop date.

  Requirements are skipped if they have markers (unless --bump-markers is
  given), are given by a URL, are for the project itself or a package in
  `[tool.uv.sources]`, conflict with the new minimum version, or would have
  multiple `!=` exclusions when combined with it.

  Exits with a nonzero exit code when the options or pyproject.toml are
  invalid, `uv add` or `uv lock` fails, a package that needs updating has more
  than one entry in the same category, PyPI cannot be reached, or there is an
  unexpected error.

  "Groups" are dependency groups, and "extras" are optional dependencies.

  Options can also be set in the [tool.bump-minimum-dependencies] table of
  pyproject.toml, except --pyproject-file, --dry-run and --lock. Command line
  options take precedence over the table, except over drop-months and
  cooldown-months set there for groups or extras.

Options:
  --no-config                     Ignore the [tool.bump-minimum-dependencies]
                                  table in pyproject.toml.
  --pyproject-file FILE           Path to pyproject.toml.  [default:
                                  pyproject.toml]
  --drop-months FLOAT RANGE       Drop minor releases older than this many
                                  months ago.  [default: 24; x>=0]
  --cooldown-months FLOAT RANGE   Keep at least one minor release this old
                                  when possible.  [default: 21; x>=0]
  --only-package TEXT             Update only this package (repeatable).
  --skip-package TEXT             Do not update this package (repeatable).
  --no-extras                     Do not update extras, except if specified by
                                  --only-extra.
  --only-extra TEXT               Update this extra (repeatable). Implies
                                  --no-core, --no-extras, and --no-groups.
  --skip-extra TEXT               Do not update this extra (repeatable).
  --only-group TEXT               Update this dependency group (repeatable).
                                  Implies --no-core, --no-extras, and --no-
                                  groups.
  --no-groups                     Do not update dependency groups, except if
                                  specified by --only-group.
  --skip-group TEXT               Do not update this dependency group
                                  (repeatable).
  --no-core                       Do not update core project dependencies.
  --dry-run                       Print the uv commands instead of running
                                  them.
  --lock                          Also update uv.lock, if it was up to date
                                  before any changes. `uv lock` may run code
                                  from the project, so use this only for a
                                  project you trust.
  --bump-markers                  Also update a requirement with markers when
                                  it is its package's only requirement in the
                                  category.
  --require-wheels                Only choose releases with wheels for the
                                  lowest Python version allowed by
                                  project.requires-python, on each --wheel-
                                  platform. Pure-Python packages, and
                                  platforms that no release has wheels for,
                                  are not checked.
  --wheel-platform [linux-x86_64|linux-aarch64|linux-musl-x86_64|linux-musl-aarch64|macos-arm64|macos-x86_64|windows-amd64|windows-arm64]
                                  A platform to check for wheels (repeatable).
                                  Defaults to linux-x86_64, macos-arm64,
                                  windows-amd64.
  --free-threaded                 With --require-wheels, also require wheels
                                  for free-threaded CPython, for the lowest
                                  allowed Python version that has it (3.13 or
                                  newer).
  --verbosity [debug|info|warning|error|critical]
                                  Logging verbosity level.  [default: warning]
  --version                       Show the version and exit.
  --help                          Show this message and exit.

  For more details, see README.md:
  https://github.com/heliophysicsPy/bump-minimum-dependencies#readme
```

<!-- usage-end -->

</details>

## Exit codes

<details>
<summary>Exit codes and their meanings</summary>

| Code | Meaning                                                 |
| ---- | ------------------------------------------------------- |
| 0    | Success, including when nothing needs to be updated     |
| 1    | Unexpected error, including for a single requirement    |
| 2    | Invalid options                                         |
| 3    | Problem in `pyproject.toml`                             |
| 4    | `uv add` failed                                         |
| 5    | `uv lock` failed                                        |
| 6    | A package has more than one entry in the same category  |
| 7    | PyPI could not be reached, or gave an unusable response |

When several apply, the lowest nonzero code is used.

</details>

## Configuration in `pyproject.toml`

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

## Usage notes

- Review and test the updates before accepting them. Minimum versions are chosen from release dates, so a project may not work with them, or they may conflict with each other. Using uv's `lowest-direct` [resolution strategy]:

  ```shell
  # After updating, check that the minimum versions can be installed together
  uv lock --resolution=lowest-direct --dry-run

  # Run the tests with the minimum versions, on the lowest supported Python version
  uv run --isolated --resolution=lowest-direct --python=3.13 --group=test pytest
  ```

- Dependencies in `pyproject.toml` are updated with `uv add --frozen`, which may normalize the requirements. Virtual environments are not synced, and `uv.lock` is updated only with `--lock`: if it is up to date before any changes, `uv lock` is run once after the updates. For a member of a uv workspace, this is the `uv.lock` in the workspace root.

  **Warning:** With `--lock`, even for a dry run, uv can run code from the repository: when the metadata of the project or of a local dependency is dynamic (for example, set by `setup.py`), uv runs its build backend. Use `--lock` only for a repository that you trust, and not, for example, in continuous integration for pull requests from forks.

- Requirements are combined using [dep-logic]. For example, `>=4.1,<5` and `>=4.2` become `>=4.2,<5`.

  - If the time-based requirement is mutually exclusive with the original requirement, the original requirement will be preserved.

## Wheels

When a release has no wheel for a platform and Python version, it has to be built from source. For packages with compiled code, that needs compilers and often fails for older releases. With `--require-wheels`, only releases that have wheels for the lowest Python version allowed by `project.requires-python`, on each `--wheel-platform`, are chosen.

- Packages whose newest release has only pure-Python wheels are not checked, nor are platforms that no release of a package has wheels for. A warning names those platforms.
- When the first release with wheels was made during the cooldown period, it is still chosen, with a warning.
- Pure-Python wheels count for every platform. Other wheels count only if they are for CPython, and Linux and macOS wheels only if they are for glibc 2.28 or older, musl 1.2 or older, or macOS 14 or older. For example, a release with only `macosx_15_0_arm64` wheels for macOS counts as having none.
- Wheels for the free-threaded build are checked only with `--free-threaded`.
- For a requirement with a marker, only the platforms and Python versions that the marker allows are checked.

When `project.requires-python` is set, the summary table has a "Wheels" column that says which platforms each new minimum version has no wheels for, even without `--require-wheels`. It doesn't cover free-threaded builds.

## Limitations and caveats

- Release dates always come from [PyPI](https://pypi.org), even when the project uses another package index, such as one given by `[tool.uv.index]` or `UV_DEFAULT_INDEX`. The names of privately hosted packages are therefore sent to PyPI, and if an unrelated package on PyPI has the same name, its releases determine the new minimum version. To prevent this, use `--skip-package` for each of these packages, or give each an entry in `[tool.uv.sources]`.

- New minimum versions are chosen from release dates, not from which versions the project works with. Those in project dependencies and extras affect the users of a package from its next release, and can cause dependency conflicts for them. A requirement without a lower bound gains one, and when a requirement has a strict upper limit, few versions may remain (for example, `asv<0.6.5` may become `asv>=0.6.4,<0.6.5`). Use `--no-core --no-extras` to update only dependency groups, which are not part of the published package.

- Minimum versions recorded elsewhere, such as in conda recipes, continuous integration workflows, or comments in `pyproject.toml`, are not updated.

- Releases that don't support the lowest Python version allowed by `project.requires-python` are left out, because uv cannot lock them. As in uv, upper bounds such as `<3.13` are ignored. Packages with no release left are skipped with a warning.

- Requirements that use `==`, `~=`, or multiple `!=` comparisons or non-standard [version specifiers] might not be updated.

- This tool does not update `build-system.requires`. Requirements with markers (such as `'setuptools; python_version > "3.11"'`) are only updated with `--bump-markers`, and only when the package has one requirement in that category. uv may then rewrite the marker into an equivalent form, such as `platform_system == "Windows"` into `sys_platform == 'win32'`.

## Related projects

- [scientific-python/spec0-action](https://github.com/scientific-python/spec0-action) — a GitHub action to create quarterly pull requests to perform SPEC 0 updates using a published drop schedule. Unlike `bump-minimum-dependencies`, this tool distinguishes between SPEC 0 core packages and other packages.

- [cgoldberg/bump-dependencies](https://github.com/cgoldberg/bump-dependencies) — updates dependency specifiers in `pyproject.toml` to latest compatible versions.

- [hmaarrfk/nep29](https://github.com/hmaarrfk/nep29) — calculator tools for [NEP 29], a precursor to SPEC 0. `nep29` can be used to check the results of `bump-minimum-dependencies`, as in the following example (if uv is installed):

  ```shell
  uvx --python=3.15 --with=setuptools nep29 --n_minor=1 --n_months=12 scipy
  ```

## Changelog

See [`CHANGELOG.md`] for the major changes in each release.

## Feature requests and bug reports

To make a feature request, please [raise an issue].

If you discover a bug, please [raise an issue] with a minimal reproducible example (i.e., the `pyproject.toml` file and the `bump-minimum-dependencies` command that was used).

[dep-logic]: https://github.com/pdm-project/dep-logic
[nep 29]: https://numpy.org/neps/nep-0029-deprecation_policy.html
[raise an issue]: https://github.com/heliophysicsPy/bump-minimum-dependencies/issues/new
[resolution strategy]: https://docs.astral.sh/uv/concepts/resolution/#resolution-strategy
[spec 0]: https://scientific-python.org/specs/spec-0000
[uv]: https://docs.astral.sh/uv/
[version specifiers]: https://packaging.python.org/en/latest/specifications/version-specifiers/#version-specifiers
[`changelog.md`]: https://github.com/heliophysicsPy/bump-minimum-dependencies/blob/main/CHANGELOG.md
