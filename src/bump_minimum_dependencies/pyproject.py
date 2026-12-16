"""Contains a class to access requirement information in pyproject.toml."""

__all__ = ["PyProject"]


import contextlib
import functools
import tomllib
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import NormalizedName, canonicalize_name


class PyProject:
    """A class to access requirements information in pyproject.toml."""

    def __init__(self, pyproject_file: Path | str) -> None:
        self.pyproject_file = Path(pyproject_file)

        with self.pyproject_file.open("rb") as f:
            self.pyproject = tomllib.load(f)

    @property
    def project(self) -> dict[str, Any]:
        """The project table in pyproject.toml."""
        return self.pyproject.get("project", {})

    @property
    def project_name(self) -> str | None:
        """Get project.name from pyproject.toml."""
        return self.project.get("name", None)

    @functools.cached_property
    def requires_python(self) -> SpecifierSet | None:
        """
        Get project.requires-python from pyproject.toml, or `None` if it
        is not given.

        Raises
        ------
        packaging.specifiers.InvalidSpecifier
            If project.requires-python is not a valid specifier.
        """
        requires_python = self.project.get("requires-python")
        if requires_python is None:
            return None
        return SpecifierSet(requires_python)

    @functools.cached_property
    def core_requirements(self) -> set[Requirement]:
        """
        Get project.dependencies from pyproject.toml, converting them
        into `packaging.requirements.Requirement` objects.
        """
        core_requirements: set[Requirement] = set()
        for requirement in self.project.get("dependencies", set()):
            with contextlib.suppress(InvalidRequirement, TypeError):
                core_requirements.add(Requirement(requirement))
        return core_requirements

    @functools.cached_property
    def optional_dependencies(self) -> dict[str, set[Requirement]]:
        """
        Get project.optional-dependencies from pyproject.toml, converting
        them into `packaging.requirements.Requirement` objects.
        """
        optional_dependencies: dict[str, set[Requirement]] = {}
        original_extras: dict[str, str] = self.project.get("optional-dependencies", {})
        for extra in original_extras:  # ruff:ignore[PLC0206]
            optional_dependencies[extra] = set()
            for dependency in original_extras[extra]:
                with contextlib.suppress(InvalidRequirement, TypeError):
                    optional_dependencies[extra].add(
                        Requirement(dependency),
                    )
        return optional_dependencies

    @functools.cached_property
    def optional_category_names(self) -> list[str]:
        """The category names for optional dependencies."""
        return sorted(self.optional_dependencies.keys())

    @functools.cached_property
    def dependency_group_names(self) -> list[str]:
        """The names of dependency groups."""
        return sorted(self.dependency_groups.keys())

    @functools.cached_property
    def dependency_groups(self) -> dict[str, set[Requirement]]:
        """
        Get dependency-groups from pyproject.toml, converting them into
        `packaging.requirements.Requirement` objects.
        """
        dependency_groups: dict[str, set[Requirement]] = {}
        original_groups: dict[str, list[str]] = self.pyproject.get(
            "dependency-groups", {}
        )

        for group in original_groups:  # ruff:ignore[PLC0206]
            dependency_groups[group] = set()
            for dependency in original_groups[group]:
                with contextlib.suppress(InvalidRequirement, TypeError):
                    dependency_groups[group].add(Requirement(dependency))

        return dependency_groups

    @functools.cached_property
    def uv_source_names(self) -> frozenset[NormalizedName]:
        """
        Normalized names of the packages with an entry in
        ``[tool.uv.sources]``, such as a git repository, a local path, a
        workspace member, or a package index.
        """
        sources = self.pyproject.get("tool", {}).get("uv", {}).get("sources", {})
        if not isinstance(sources, dict):
            return frozenset()
        return frozenset(canonicalize_name(name) for name in sources)
