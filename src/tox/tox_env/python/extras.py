from __future__ import annotations

__lazy_modules__ = [
    "packaging.utils",
    f"{__spec__.parent}._pyproject",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.virtual_env.package.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from typing import TYPE_CHECKING

from packaging.utils import canonicalize_name

from ._pyproject import (
    load_optional_dependencies,
    load_pyproject,
    parse_requirement,
    require_str,
    require_str_list,
    require_table,
)
from .virtual_env.package.util import dependencies_with_extras_from_markers

if TYPE_CHECKING:
    from pathlib import Path

    from packaging.requirements import Requirement


def resolve_extras_static(root: Path, extras: set[str]) -> list[Requirement] | None:
    """Resolve the requirements of the extras of the project, when they are listed statically.

    :param root: the directory with the ``pyproject.toml`` file
    :param extras: the names of the extras

    :returns: the requirements, or ``None`` when they cannot be read statically

    :raises tox.tox_env.errors.Fail: when ``pyproject.toml`` cannot be parsed or has invalid fields

    """
    pyproject_file = root / "pyproject.toml"
    if not pyproject_file.exists():
        return None
    pyproject = load_pyproject(pyproject_file)
    if "project" not in pyproject:
        return None
    project = require_table(pyproject["project"], "project", pyproject_file)
    for dynamic in require_str_list(project.get("dynamic", []), "project.dynamic", pyproject_file):
        if dynamic == "dependencies" or (extras and dynamic == "optional-dependencies"):
            return None
    package_name = require_str(project.get("name", "."), "project.name", pyproject_file)
    raw_deps = require_str_list(project.get("dependencies", []), "project.dependencies", pyproject_file)
    deps_with_markers: list[tuple[Requirement, set[str | None]]] = [
        (parse_requirement(req), {None}) for req in raw_deps
    ]
    optional_deps = load_optional_dependencies(project, pyproject_file)
    for extra, extra_reqs in optional_deps.items():
        deps_with_markers.extend((parse_requirement(req), {canonicalize_name(extra)}) for req in extra_reqs)
    return dependencies_with_extras_from_markers(
        deps_with_markers=deps_with_markers,
        extras=extras,
        package_name=package_name,
        available_extras=set(optional_deps.keys()),
    )


__all__ = [
    "resolve_extras_static",
]
