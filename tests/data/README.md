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
