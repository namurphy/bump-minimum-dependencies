# Changelog

This file lists the major changes to `bump-minimum-dependencies` in each release, most recent first.

## v0.6.0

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
- The minimum version of uv is now 0.13.4, since earlier versions trust a certificate authority whose revoked intermediate certificates had compromised private keys ([GHSA-hq85-5cpj-mr62](https://github.com/advisories/GHSA-hq85-5cpj-mr62)), and `charset-normalizer` is no longer pinned to 3.3.2.
