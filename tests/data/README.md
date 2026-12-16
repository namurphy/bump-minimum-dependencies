## Adding test cases

To add a test `pyproject.toml` called `test_case_name`, start from the top-level directory of the git repository and run:

```shell
mkdir tests/data/test_case_name
cd tests/data/test_case_name
```

Create an isolated `pyproject.toml`:

```shell
uv init --bare --no-workspace
```

Add the dependencies to test:

```shell
uv add --frozen "matplotlib>=0.81"
```

Create a file for what `pyproject.toml` should change into. It must be exact.

```shell
cp pyproject.toml pyproject.expected.toml
```

Add the test case to the parametrization for `test_bumping_minimum_requirements` in `tests/test_bump.py`, including the options to pass to it.

Record the PyPI responses for any packages that don't have one in `tests/data/pypi/` yet, by listing them in `RECORD_PYPI` (here, numpy and scipy). Only the packages listed are recorded again. This needs network access:

```shell
RECORD_PYPI=numpy,scipy uv run pytest tests/test_bump.py -k test_case_name
```

Then commit the new files in `tests/data/pypi/`. To refresh every recorded response, run the whole test suite with `RECORD_PYPI=1`; expected results may change if packages were released or yanked since they were recorded. Recorded responses include every wheel that is not yanked, so refreshing a package with many wheels, such as NumPy, makes its file several hundred kilobytes.
