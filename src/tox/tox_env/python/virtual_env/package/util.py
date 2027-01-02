from __future__ import annotations  # simplint: ignore[catch-all-module]  # builder helpers

__lazy_modules__ = [
    "copy",
    "io",
    "packaging._parser",
    "packaging.markers",
    "packaging.utils",
    "pathlib",
    "tarfile",
    "tox.tox_env.errors",
    "zipfile",
]

import os
import tarfile
from copy import copy, deepcopy
from functools import cached_property, lru_cache
from importlib.metadata import Distribution
from io import TextIOWrapper
from pathlib import PurePath
from typing import TYPE_CHECKING, Final
from zipfile import ZipFile

from packaging._parser import (  # ruff:ignore[import-private-name]  # simplint: ignore[private-import-path]  # marker AST
    Variable,
)
from packaging.markers import Marker
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from importlib.metadata import PackageMetadata
    from os import PathLike
    from pathlib import Path
    from zipfile import ZipInfo

    from packaging._parser import MarkerItem, MarkerList  # simplint: ignore[private-import-path]  # marker AST types
    from packaging.requirements import Requirement

    from tox.tox_env.python.package import SelfRequirements


class WheelDistribution(Distribution):
    """The metadata of a wheel file, read without installing it.

    :param wheel: the path of the wheel

    """

    def __init__(self, wheel: Path) -> None:
        self._wheel = wheel
        self._dist_name: str | None = None

    @cached_property
    @override
    def metadata(self) -> PackageMetadata:
        return super().metadata

    @override
    def read_text(self, filename: str) -> str | None:
        member: Final[str] = f"{self.dist_name}/{filename}"
        with ZipFile(self._wheel) as zip_file:
            try:
                info: Final[ZipInfo] = zip_file.getinfo(member)
            except KeyError:
                return None
            limit: Final[int] = 8 * 1024 * 1024
            if info.file_size > limit:
                msg: Final[str] = (
                    f"{member} inside {self._wheel} is {info.file_size} bytes, exceeds the {limit} byte limit"
                )
                raise Fail(msg)
            with TextIOWrapper(zip_file.open(info), encoding="utf-8") as file_handler:
                return file_handler.read()

    @property
    def dist_name(self) -> str:
        """The name of the ``.dist-info`` directory of the wheel.

        :raises tox.tox_env.errors.Fail: when the wheel has no such directory

        """
        if self._dist_name is None:
            with ZipFile(self._wheel) as zip_file:
                for name in zip_file.namelist():
                    root = name.split("/")[0]
                    if root.endswith(".dist-info"):
                        self._dist_name = root
                        break
                else:
                    msg = f"no .dist-info inside {self._wheel}"
                    raise Fail(msg)
        return self._dist_name

    @override
    def locate_file(self, path: str | PathLike[str]) -> Path:
        return self._wheel / path  # pragma: no cover # not used by us, but part of the ABC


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
    dependencies: list[tuple[Requirement, set[str | None]]] = [(req, {None}) for req in deps]
    if self_requirements is not None:
        self_requirements.collect(package_name, dependencies)
    return deepcopy(
        dependencies_with_extras_from_markers(dependencies, extras, package_name, available_extras=available_extras)
    )


def dependencies_with_extras_from_markers(
    deps_with_markers: list[tuple[Requirement, set[str | None]]],
    extras: set[str],
    package_name: str,
    *,
    available_extras: set[str] | None = None,
) -> list[Requirement]:
    """Get the dependencies that apply to the requested extras, from their markers.

    :param deps_with_markers: the dependencies and their declaring extras, with ``None`` for base dependencies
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
        for dependency, sections in deps_with_markers:
            for extra, via in ordered_todo:
                req = _requirement_for_extra(dependency, sections, extra)
                if req is None:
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


def _requirement_for_extra(req: Requirement, sections: set[str | None], extra: str | None) -> Requirement | None:
    if extra not in sections and None not in sections:
        return None
    if req.marker is None or "extra" not in str(req.marker):
        return req if extra in sections else None
    residual = marker_for_extra(req.marker, extra or "")
    if residual is False:
        return None
    if extra not in sections:
        base = marker_for_extra(req.marker, "")
        # A dependency already active at the base needs no additional path through an extra.
        if base is True or base == residual:
            return None
    dep = copy(req)
    dep.marker = residual if isinstance(residual, Marker) else None
    return dep


def marker_for_extra(marker: Marker, extra: str) -> Marker | bool:
    """Resolve an extra while leaving target interpreter conditions for the installer or version check.

    :param marker: the dependency marker from the project
    :param extra: the normalized extra name, or the empty string for base dependencies

    :returns: the remaining marker or its truth value when it no longer depends on the target

    """
    markers = marker._markers  # ruff:ignore[private-member-access]  # no public marker tree
    residual = _simplify_marker(markers, extra)
    return Marker(residual) if isinstance(residual, str) else residual


def _simplify_marker(markers: MarkerList, extra: str) -> str | bool:
    # A marker is a disjunction of conjunctions, with nested lists for parentheses.
    groups: list[list[str | bool]] = [[]]
    for marker in markers:
        if isinstance(marker, list):
            groups[-1].append(_simplify_marker(marker, extra))
        elif isinstance(marker, tuple):
            groups[-1].append(_evaluate_extra_comparison(marker, extra))
        elif marker == "or":
            groups.append([])
    alternatives: list[str] = []
    for group in groups:
        if False in group:
            continue
        terms = [term for term in group if isinstance(term, str)]
        if not terms:
            return True
        alternatives.append(_join_marker(terms, " and "))
    return _join_marker(alternatives, " or ") if alternatives else False


def _evaluate_extra_comparison(marker: MarkerItem, extra: str) -> str | bool:
    left, operator, right = marker
    variable, value = (left, right) if isinstance(left, Variable) else (right, left)
    if variable.value == "extra" and operator.value == "==":
        return extra == canonicalize_name(value.value)
    expression = f"{left.serialize()} {operator.serialize()} {right.serialize()}"
    if variable.value == "extra":
        return _matches_extra(expression, extra)
    return expression


@lru_cache
def _matches_extra(expression: str, extra: str) -> bool:
    # Dependencies and recursive paths often repeat the same comparison.
    return Marker(expression).evaluate({"extra": extra})


def _join_marker(terms: list[str], operator: str) -> str:
    # Older packaging versions lose nested parentheses when a group contains only another group.
    return terms[0] if len(terms) == 1 else f"({operator.join(terms)})"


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
    "WheelDistribution",
    "dependencies_with_extras",
    "dependencies_with_extras_from_markers",
    "marker_for_extra",
    "safe_extractall",
]
