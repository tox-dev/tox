from __future__ import annotations

__lazy_modules__ = [
    "packaging.requirements",
    "packaging.utils",
    "tomllib",
    "tox.tox_env.errors",
    f"{__spec__.parent}.virtual_env.package.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import tomllib
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail

from .virtual_env.package.util import dependencies_with_extras_from_markers

if TYPE_CHECKING:
    from datetime import date, datetime, time
    from pathlib import Path
    from typing import TypeAlias

    _TomlValue: TypeAlias = (
        dict[str, "_TomlValue"] | list["_TomlValue"] | str | int | float | bool | date | datetime | time
    )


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
    if (project := _load_project_table(pyproject_file)) is None:
        return None
    for dynamic in _string_list(project.get("dynamic", []), "project.dynamic", pyproject_file):
        if dynamic == "dependencies" or (extras and dynamic == "optional-dependencies"):
            return None
    package_name = project.get("name", ".")
    if not isinstance(package_name, str):
        msg = f"project.name in {pyproject_file} must be a string, got {type(package_name).__name__}"
        raise Fail(msg)
    raw_deps = _string_list(project.get("dependencies", []), "project.dependencies", pyproject_file)
    deps_with_markers: list[tuple[Requirement, set[str | None]]] = [
        (_parse_requirement(req), {None}) for req in raw_deps
    ]
    optional_deps = project.get("optional-dependencies", {})
    if not isinstance(optional_deps, dict):
        msg = f"project.optional-dependencies in {pyproject_file} must be a table, got {type(optional_deps).__name__}"
        raise Fail(msg)
    for extra, reqs in optional_deps.items():
        extra_reqs = _string_list(reqs, f"project.optional-dependencies.{extra}", pyproject_file)
        deps_with_markers.extend((_parse_requirement(req), {canonicalize_name(extra)}) for req in extra_reqs)
    return dependencies_with_extras_from_markers(
        deps_with_markers=deps_with_markers,
        extras=extras,
        package_name=package_name,
        available_extras=set(optional_deps.keys()),
    )


def _load_project_table(pyproject_file: Path) -> dict[str, _TomlValue] | None:
    try:
        pyproject = tomllib.loads(pyproject_file.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"invalid pyproject.toml at {pyproject_file}: {exc}"
        raise Fail(msg) from exc
    if "project" not in pyproject:
        return None
    project = pyproject["project"]
    if not isinstance(project, dict):
        msg = f"project in {pyproject_file} is {type(project).__name__} instead of table"
        raise Fail(msg)
    return project


def _string_list(value: _TomlValue, field: str, pyproject_file: Path) -> list[str]:
    if not isinstance(value, list):
        msg = f"{field} in {pyproject_file} must be a list, got {type(value).__name__}"
        raise Fail(msg)
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            msg = f"{field} items in {pyproject_file} must be strings, got {type(item).__name__}"
            raise Fail(msg)
        result.append(item)
    return result


def _parse_requirement(requirement: str) -> Requirement:
    try:
        return Requirement(requirement)
    except InvalidRequirement as exc:
        msg = f"{requirement!r} is not valid requirement due to {exc}"
        raise Fail(msg) from exc


__all__ = [
    "resolve_extras_static",
]
