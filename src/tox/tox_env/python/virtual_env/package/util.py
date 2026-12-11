from __future__ import annotations  # simplint: ignore[catch-all-module]  # builder helpers

__lazy_modules__ = [
    "copy",
    "packaging.markers",
    "packaging.utils",
    "pathlib",
    "tarfile",
    "tox.tox_env.errors",
]

import os
import tarfile
from copy import copy, deepcopy
from pathlib import PurePath
from typing import TYPE_CHECKING, Final, Literal, cast

from packaging.markers import Marker
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from packaging._parser import (  # simplint: ignore[private-import-path]  # marker AST types
        MarkerAtom,
        MarkerList,
        Op,
        Value,
        Variable,
    )
    from packaging.requirements import Requirement

    from tox.tox_env.python.package import SelfRequirements


def dependencies_with_extras(
    deps: list[Requirement],
    extras: set[str],
    package_name: str,
    *,
    available_extras: set[str] | None = None,
    self_requirements: SelfRequirements | None = None,
) -> list[Requirement]:
    """Get the dependencies that apply to the requested extras of a package.

    :param deps: the dependencies of the package
    :param extras: the requested extras
    :param package_name: the name of the package the dependencies belong to
    :param available_extras: the extras the package provides, ``None`` when unknown
    :param self_requirements: collect version constraints to check when installing the local package

    :returns: the dependencies that apply

    """
    if self_requirements is not None:
        self_requirements.collect(package_name, ((req, {None}) for req in deps))
    return dependencies_with_extras_from_markers(
        [_extract_extra_markers(dependency) for dependency in deps],
        extras,
        package_name,
        available_extras=available_extras,
    )


def dependencies_with_extras_from_markers(
    deps_with_markers: list[tuple[Requirement, set[str | None]]],
    extras: set[str],
    package_name: str,
    *,
    available_extras: set[str] | None = None,
) -> list[Requirement]:
    """Get the dependencies that apply to the requested extras, from their markers.

    :param deps_with_markers: the dependencies, each with the extras its marker selects
    :param extras: the requested extras
    :param package_name: the name of the package the dependencies belong to
    :param available_extras: the extras the package provides, ``None`` when unknown

    :returns: the dependencies that apply

    :raises tox.tox_env.errors.Fail: when a requested extra is not provided by the package

    """
    normalized_extras = _check_available_extras(extras, available_extras, package_name)
    result: Final[list[Requirement]] = []
    found: Final[set[str]] = set()
    normalized_package_name: Final[str] = canonicalize_name(package_name)
    # Distinct marker paths to one extra can produce distinct requirements.
    todo: dict[tuple[str | None, frozenset[Marker]], frozenset[str | None]] = {
        (extra, frozenset()): frozenset({extra}) for extra in normalized_extras | {None}
    }
    visited: Final[set[tuple[str | None, frozenset[Marker]]]] = set()
    while todo:
        new_extras: dict[tuple[str | None, frozenset[Marker]], frozenset[str | None]] = {}
        # Set iteration order must not change dependency order.
        ordered_todo = sorted(todo, key=_by_extra_and_markers)
        for req, extra_markers in deps_with_markers:
            for extra, via in ordered_todo:
                if extra not in extra_markers:
                    continue
                if canonicalize_name(req.name) == normalized_package_name:
                    _add_nested_extras(req, via, todo[extra, via], new_extras)
                else:
                    _add_dependency(req, via, result, found)
        visited.update(todo)
        todo = {state: path for state, path in new_extras.items() if state not in visited}
    return result


def _check_available_extras(extras: set[str], available_extras: set[str] | None, package_name: str) -> set[str]:
    normalized_extras: Final[set[str]] = {canonicalize_name(extra) for extra in extras}
    if available_extras is not None and normalized_extras:
        normalized_available: Final[set[str]] = {canonicalize_name(extra) for extra in available_extras}
        if unknown := normalized_extras - normalized_available:
            available_str = ", ".join(sorted(normalized_available)) or "none"
            unknown_str = ", ".join(sorted(unknown))
            msg = f"extras not found for package {package_name}: {unknown_str} (available: {available_str})"
            raise Fail(msg)
    return normalized_extras


def _by_extra_and_markers(state: tuple[str | None, frozenset[Marker]]) -> tuple[str, tuple[str, ...]]:
    return state[0] or "", tuple(sorted(str(marker) for marker in state[1]))


def _add_nested_extras(
    req: Requirement,
    via: frozenset[Marker],
    path: frozenset[str | None],
    pending: dict[tuple[str | None, frozenset[Marker]], frozenset[str | None]],
) -> None:
    markers = via | {req.marker} if req.marker is not None else via
    for name in req.extras:
        target = canonicalize_name(name)
        # Returning to an extra only adds conditions to a path already encountered.
        if target not in path:
            pending.setdefault((target, markers), path | {target})


def _add_dependency(req: Requirement, via: frozenset[Marker], result: list[Requirement], found: set[str]) -> None:
    dep = deepcopy(req) if via else req
    if via:
        dep.marker = Marker(
            " and ".join(f"({marker})" for marker in (*sorted(via, key=str), req.marker) if marker is not None)
        )
    if (dep_str := str(dep)) not in found:
        found.add(dep_str)
        result.append(dep)


def _extract_extra_markers(req: Requirement) -> tuple[Requirement, set[str | None]]:
    req = deepcopy(req)
    markers: MarkerList = getattr(req.marker, "_markers", []) or []
    new_markers, extra_markers = _split_extra_markers(markers)
    if new_markers:
        cast("Marker", req.marker)._markers = new_markers  # ruff:ignore[private-member-access]  # internal access
    else:
        req.marker = None
    return req, extra_markers or {None}


def _split_extra_markers(markers: MarkerList) -> tuple[MarkerList, set[str | None]]:
    new_markers: MarkerList = []
    extra_markers: set[str | None] = set()
    while markers:
        marker = markers.pop(0)
        if (extra := _get_extra(marker)) is not None:
            extra_markers.add(canonicalize_name(extra))
            if new_markers and new_markers[-1] in {"and", "or"}:
                del new_markers[-1]
            if markers and markers[0] in {"and", "or"}:
                markers.pop(0)
        else:
            new_markers.append(marker)
    return new_markers, extra_markers


def _get_extra(
    _marker: MarkerList | tuple[Variable | Value, Op, Variable | Value] | Sequence[MarkerAtom] | Literal["and", "or"],
) -> str | None:
    # the marker tuple is (lhs, op, rhs)
    if not isinstance(_marker, tuple) or len(_marker) != 3:  # ruff:ignore[magic-value-comparison]
        return None
    left, op, right = cast("tuple[Variable | Value, Op, Variable | Value]", _marker)
    if op.value == "==":
        # Variables serialize without quotes, unlike string literals with the same value.
        if left.serialize() == "extra":
            return right.value
        if right.serialize() == "extra":
            return left.value
    return None


def safe_extractall(tar: tarfile.TarFile, path: Path) -> None:
    """Extract a tar archive, refusing members that would land outside the target directory.

    :param tar: the archive to extract
    :param path: the directory to extract into

    :raises tox.tox_env.errors.Fail: when a member of the archive cannot be extracted safely

    """
    if hasattr(tarfile, "data_filter"):
        try:
            tar.extractall(path=str(path), filter="data")
        except tarfile.FilterError as exc:
            msg = f"cannot extract tar member {exc.tarinfo.name!r} into {path}: {exc}"
            raise Fail(msg) from exc
    else:
        _safe_extractall_legacy(tar, path)


def _safe_extractall_legacy(tar: tarfile.TarFile, path: Path) -> None:
    dest = path.resolve()
    members = tar.getmembers()
    original_members = members.copy()
    # TarFile uses this list to look up the target if a link must be extracted as a copy.
    members[:] = [_safe_tar_metadata(member) for member in original_members]
    extracted: dict[str, tarfile.TarInfo] = {}
    try:
        # Extract one member at a time so each check resolves links created by earlier members.
        for original, member in zip(original_members, members, strict=True):
            if reason := _refusal(member, dest, extracted):
                msg = f"cannot extract tar member {original.name!r} into {path}: {reason}"
                raise Fail(msg)
            if member.isdir():
                (dest / member.name).mkdir(parents=True, exist_ok=True)
            else:
                tar.extract(member, path=str(dest))
            extracted[member.name] = member
    finally:
        members[:] = original_members


def _safe_tar_metadata(member: tarfile.TarInfo) -> tarfile.TarInfo:
    member = copy(member)
    # as the data filter does: the checks and tarfile's own directory creation must see the same path
    member.name = os.path.normpath(member.name)
    if member.issym() or member.islnk():
        member.linkname = os.path.normpath(member.linkname)
    # The old tarfile API cannot accept None; chown(-1, -1) leaves ownership alone.
    member.uid = member.gid = -1
    member.uname = member.gname = ""
    mode = member.mode & 0o755
    if member.isfile() or member.islnk():
        if not mode & 0o100:
            mode &= ~0o111
        mode |= 0o600
    elif member.isdir():
        mode = 0o700  # Used only if tarfile copies a directory to materialize a link.
    member.mode = mode
    return member


def _refusal(member: tarfile.TarInfo, dest: Path, extracted: dict[str, tarfile.TarInfo]) -> str | None:
    if not (member.isfile() or member.islnk() or member.isdir() or member.issym()):
        return "it is a special file"
    # a hard link to a symlink or directory gets copied to the link's place, where its target can escape
    if member.islnk() and not ((linked := extracted.get(member.linkname)) and linked.isfile()):
        return "it links to a missing or non-regular file"
    target = dest / member.name
    inside_dest = target.resolve().is_relative_to(dest)
    if inside_dest and (member.issym() or member.islnk()):
        link = PurePath(member.linkname)
        base = target.parent if member.issym() else dest
        inside_dest = not link.anchor and (base / link).resolve().is_relative_to(dest)
    return None if inside_dest else "path escapes destination"


__all__ = [
    "dependencies_with_extras",
    "dependencies_with_extras_from_markers",
    "safe_extractall",
]
