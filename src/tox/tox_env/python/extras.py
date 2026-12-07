from __future__ import annotations

__lazy_modules__ = [
    "packaging.requirements",
    "packaging.utils",
    "tomllib",
    "tox.tox_env.errors",
    f"{__spec__.parent}.virtual_env.package.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import tomllib
from typing import TYPE_CHECKING, Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail

from .virtual_env.package.util import dependencies_with_extras_from_markers

if TYPE_CHECKING:
    from pathlib import Path


def resolve_extras_static(root: Path, extras: set[str]) -> list[Requirement] | None:
    """Resolve the requirements of the extras of the project, when they are listed statically.

    :param root: the directory with the ``pyproject.toml`` file
    :param extras: the names of the extras

    :returns: the requirements, or ``None`` when they cannot be read statically, including when a dependency field has
        the wrong type or holds an invalid requirement

    :raises tox.tox_env.errors.Fail: when ``pyproject.toml`` is not valid TOML

    """
    pyproject_file = root / "pyproject.toml"
    if not pyproject_file.exists():
        return None
    try:
        pyproject = tomllib.loads(pyproject_file.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"invalid pyproject.toml at {pyproject_file}: {exc}"
        raise Fail(msg) from exc
    # the build backend reports a dependency field of the wrong type, so leave such a file to it
    if not isinstance(project := pyproject.get("project"), dict) or not _typed_as_specified(project):
        return None
    for dynamic in project.get("dynamic", []):
        if dynamic == "dependencies" or (extras and dynamic == "optional-dependencies"):
            return None
    optional_deps = project.get("optional-dependencies", {})
    try:
        deps_with_markers: list[tuple[Requirement, set[str | None]]] = [
            (Requirement(i), {None}) for i in project.get("dependencies", [])
        ]
        for extra, reqs in optional_deps.items():
            deps_with_markers.extend((Requirement(req), {canonicalize_name(extra)}) for req in reqs)
    except InvalidRequirement:
        return None
    return dependencies_with_extras_from_markers(
        deps_with_markers=deps_with_markers,
        extras=extras,
        package_name=project.get("name", "."),
        available_extras=set(optional_deps.keys()),
    )


def _typed_as_specified(project: dict[str, Any]) -> bool:  # simplint: ignore[imprecise-annotation]  # parsed TOML
    optional_deps = project.get("optional-dependencies", {})
    return (
        isinstance(project.get("name", "."), str)
        and all(_is_string_list(project.get(key, [])) for key in ("dynamic", "dependencies"))
        and isinstance(optional_deps, dict)
        and all(_is_string_list(reqs) for reqs in optional_deps.values())
    )


def _is_string_list(value: Any) -> bool:  # simplint: ignore[imprecise-annotation]  # parsed TOML
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


__all__ = [
    "resolve_extras_static",
]
