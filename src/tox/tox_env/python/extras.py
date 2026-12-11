from __future__ import annotations

__lazy_modules__ = [
    "packaging.requirements",
    "packaging.utils",
    "tomllib",
    "tox.tox_env.errors",
    f"{__spec__.parent}._pyproject",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.virtual_env.package.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import tomllib
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail

from ._pyproject import mistyped_project_field
from .virtual_env.package.util import dependencies_with_extras_from_markers

if TYPE_CHECKING:
    from pathlib import Path

    from .package import SelfRequirements


def resolve_extras_static(
    root: Path, extras: set[str], *, self_requirements: SelfRequirements | None = None
) -> list[Requirement] | None:
    """Resolve the requirements of the extras of the project, when they are listed statically.

    :param root: the directory with the ``pyproject.toml`` file
    :param extras: the names of the extras
    :param self_requirements: collect version constraints to check when installing the local package

    :returns: the requirements, or ``None`` when they cannot be read statically, including when a ``[project]`` field
        does not have the shape the ``pyproject.toml`` specification gives it or holds an invalid requirement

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
    # the build backend reports a field of the wrong shape, so leave such a file to it
    fields = ("name", "dynamic", "dependencies", "optional-dependencies")
    if "project" not in pyproject or any(mistyped_project_field(pyproject, field) for field in fields):
        return None
    project = pyproject["project"]
    dynamic = project.get("dynamic", [])
    if "dependencies" in dynamic:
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
    package_name = project.get("name", ".")
    if "optional-dependencies" in dynamic and (
        extras
        or any(
            req.extras and canonicalize_name(req.name) == canonicalize_name(package_name)
            for req, _ in deps_with_markers
        )
    ):
        return None
    if self_requirements is not None:
        self_requirements.collect(package_name, deps_with_markers)
    return dependencies_with_extras_from_markers(
        deps_with_markers=deps_with_markers,
        extras=extras,
        package_name=package_name,
        available_extras=set(optional_deps.keys()),
    )


__all__ = [
    "resolve_extras_static",
]
