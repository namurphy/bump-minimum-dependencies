"""Test pyproject.py."""

from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from bump_minimum_dependencies.pyproject import PyProject


@pytest.fixture
def simple_pyproject() -> PyProject:  # ruff:ignore[D103]
    data_dir = Path(__file__).parent / "data"
    pyproject_file = data_dir / "simple_pyproject" / "pyproject.toml"
    return PyProject(pyproject_file)


def test_project_name(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.project_name == "simple-pyproject"


def test_requires_python(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.requires_python == SpecifierSet(">=3.13")


def test_requires_python_missing(tmp_path: Path) -> None:  # ruff:ignore[D103]
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text('[project]\nname = "a"\n')
    assert PyProject(pyproject_file).requires_python is None


def test_core_requirements(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.core_requirements == {Requirement("numpy>=2")}


def test_optionals(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    expected = {"optional": {Requirement("sunpy")}}
    assert simple_pyproject.optional_dependencies == expected


def test_groups(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    expected = {"group": {Requirement("plasmapy>=0.8.1")}}
    assert simple_pyproject.dependency_groups == expected


def test_dependency_group_names(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.dependency_group_names == ["group"]


def test_optional_category_names(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.optional_category_names == ["optional"]


def test_uv_source_names(tmp_path: Path) -> None:
    """Test that names in [tool.uv.sources] are normalized."""
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(
        '[tool.uv.sources]\nNumPy = { git = "https://github.com/numpy/numpy" }\n'
        "foo_bar = { workspace = true }\n"
    )
    assert PyProject(pyproject_file).uv_source_names == {"numpy", "foo-bar"}


def test_uv_source_names_none(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.uv_source_names == frozenset()


def test_requirement_counts(tmp_path: Path) -> None:
    """Test that identical entries are counted separately."""
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(
        "[project]\n"
        'dependencies = ["Spin", "spin", "numpy>=2", "not a requirement"]\n'
        'optional-dependencies.docs = ["sphinx", "sphinx>=8"]\n'
        "[dependency-groups]\n"
        'dev = ["pytest", {include-group = "docs"}]\n'
    )
    pyproject = PyProject(pyproject_file)
    assert pyproject.requirement_counts() == {"spin": 2, "numpy": 1}
    assert pyproject.requirement_counts("extra", "docs") == {"sphinx": 2}
    assert pyproject.requirement_counts("group", "dev") == {"pytest": 1}
    assert pyproject.requirement_counts("group", "missing") == {}


def test_invalid_requirements(tmp_path: Path) -> None:
    """Test that invalid entries are found, but not included groups."""
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(
        "[project]\n"
        'dependencies = ["numpy>>1", "spin", "not a requirement"]\n'
        'optional-dependencies.docs = ["sphinx>=8", "furo=1"]\n'
        "[dependency-groups]\n"
        'dev = ["pytest", {include-group = "docs"}]\n'
    )
    pyproject = PyProject(pyproject_file)
    assert pyproject.invalid_requirements() == ["numpy>>1", "not a requirement"]
    assert pyproject.invalid_requirements("extra", "docs") == ["furo=1"]
    assert pyproject.invalid_requirements("group", "dev") == []
    assert pyproject.invalid_requirements("group", "missing") == []


def test_tool_settings(tmp_path: Path) -> None:  # ruff:ignore[D103]
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text(
        '[project]\nname = "a"\n\n[tool.bump-minimum-dependencies]\ndrop-months = 36\n'
    )
    assert PyProject(pyproject_file).tool_settings == {"drop-months": 36}


def test_tool_settings_missing(simple_pyproject: PyProject) -> None:  # ruff:ignore[D103]
    assert simple_pyproject.tool_settings == {}


def test_tool_settings_not_a_table(tmp_path: Path) -> None:  # ruff:ignore[D103]
    pyproject_file = tmp_path / "pyproject.toml"
    pyproject_file.write_text('[tool]\nbump-minimum-dependencies = "yes"\n')
    with pytest.raises(TypeError, match="must be a table"):
        _ = PyProject(pyproject_file).tool_settings
