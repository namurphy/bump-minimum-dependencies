# Changelog

This file lists the major changes to `bump-minimum-dependencies` in each release, most recent first.

## v0.6.0 (2026-12-18)

### New features

- Added a `[tool.bump-minimum-dependencies]` table in `pyproject.toml` for configuring settings, including separate drop and cooldown periods for dependency groups and extras. Use `--no-config` to ignore it.
- Added `--lock` to update `uv.lock` after bumping requirements, when it is present and up to date. It is off by default, and the `[tool.bump-minimum-dependencies]` table cannot set it, because `uv lock` can run code from the repository being updated.
- Added `--bump-markers` to also update requirements with environment markers.
- Added `--require-wheels` to only choose minimum versions that have wheels for the lowest supported version of Python. Use `--wheel-platform` to choose the platforms to check, and `--free-threaded` to also check for free-threaded wheels.
- Print a summary table of updated and skipped requirements.

### Breaking changes

- Renamed the `--skip-core` flag to `--no-core`.
- The `--verbosity` levels now must be lower case (such as `--verbosity=info`), and the `NOTSET` verbosity level has been removed.
- `bump-minimum-dependencies` now exits with status 1 when an update or `uv lock` fails.

### Other changes

- `bump-minimum-dependencies` now leaves out releases that do not support the lowest version of Python allowed by `project.requires-python`.
- Packages that have an entry in `[tool.uv.sources]` are now skipped.
- A requirement that already implies the new lower bound is now kept as written, instead of being rewritten into an equivalent form.
- A package with more than one entry in a category is now reported, with a suggested combined requirement, instead of being passed to `uv add`.
- Minor series whose first release has four version parts are now handled.
- When `uv add` fails, uv's error message is now shown instead of a traceback, and network errors are now one-line warnings.
- The output now says why a package has no releases to choose from, and says so when `project.dependencies` is dynamic.
- Names of dependency groups and extras are now normalized.
- Fixed `--pyproject-file` so that `uv add` updates that project rather than the one in the current directory. Files not named `pyproject.toml` are now rejected.
- `bump-minimum-dependencies` now runs the uv installed with it, rather than the first uv on `PATH`.
- Added support for Python 3.15.
- The minimum version of uv is now 0.13.4, since earlier versions trust a certificate authority whose revoked intermediate certificates had compromised private keys ([GHSA-hq85-5cpj-mr62](https://github.com/advisories/GHSA-hq85-5cpj-mr62)). `charset-normalizer` is no longer pinned to 3.3.2, and its minimum version is now 3.4.
