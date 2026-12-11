from __future__ import annotations

__lazy_modules__ = [
    "collections",
    "packaging.markers",
    "packaging.requirements",
    "packaging.utils",
    "tomllib",
    "tox.tox_env.errors",
    f"{__spec__.parent}._pyproject",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import tomllib
from collections import defaultdict
from typing import TYPE_CHECKING, TypedDict

from packaging.markers import Marker
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail

from ._pyproject import mistyped_project_field

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final, NoReturn

    from packaging.utils import NormalizedName

    from ._pyproject import TomlValue

    _ProjectMetadata = TypedDict(
        "_ProjectMetadata",
        {"name": str, "dynamic": list[str], "optional-dependencies": dict[str, list[str]]},
        total=False,
    )


_IncludeGroup = TypedDict("_IncludeGroup", {"include-group": str})


def resolve(root: Path, groups: set[str]) -> set[Requirement]:
    """Resolve the requirements of dependency groups from the ``pyproject.toml`` file.

    :param root: the directory with the ``pyproject.toml`` file
    :param groups: the names of the dependency groups

    :returns: the requirements of the groups

    :raises Fail: when the file or a group does not exist

    """
    pyproject_file = root / "pyproject.toml"
    if not pyproject_file.exists():
        msg = f"no pyproject.toml found at {pyproject_file} to read dependency groups from"
        raise Fail(msg)
    try:
        pyproject = tomllib.loads(pyproject_file.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"invalid pyproject.toml at {pyproject_file}: {exc}"
        raise Fail(msg) from exc
    if "dependency-groups" not in pyproject:
        msg = f"no dependency groups defined in {pyproject_file}"
        raise Fail(msg)
    dependency_groups_raw = pyproject["dependency-groups"]
    if not isinstance(dependency_groups_raw, dict):
        msg = f"dependency-groups is {type(dependency_groups_raw).__name__} instead of table"
        raise Fail(msg)
    original_names_lookup, dependency_groups = _normalize_group_names(dependency_groups_raw)
    result: set[Requirement] = set()
    for group in groups:
        result = result.union(_resolve_dependency_group(dependency_groups, group, original_names_lookup))

    # no build backend reads dependency groups, so tox reports a mistyped field itself, and only the ones it reads
    project: Final[_ProjectMetadata] = pyproject.get("project", {})
    if isinstance(project, dict) and not project.get("name"):
        return result
    _require_shape(pyproject, pyproject_file, "name")
    normalized_name: Final[NormalizedName] = canonicalize_name(project["name"])
    if all(canonicalize_name(dep.name) != normalized_name for dep in result):
        return result
    optional_dependencies: Final[dict[str, list[str]]] = project.get("optional-dependencies", {})

    def read_extra(extra: NormalizedName) -> list[str]:
        _require_shape(pyproject, pyproject_file, "optional-dependencies", ())
        if (key := next((key for key in optional_dependencies if canonicalize_name(key) == extra), None)) is None:
            _raise_missing_extra(pyproject, pyproject_file, project, extra)
        _require_shape(pyproject, pyproject_file, "optional-dependencies", (key,))
        return optional_dependencies[key]

    return _unwrap_nested_extras(read_extra, normalized_name, result)


def _normalize_group_names(
    dependency_groups: dict[str, list[str | _IncludeGroup]],
) -> tuple[dict[str, str], dict[str, list[str | _IncludeGroup]]]:
    original_names: defaultdict[str, list[str]] = defaultdict(list)
    normalized_groups: dict[str, list[str | _IncludeGroup]] = {}

    for group_name, value in dependency_groups.items():
        normed_group_name: str = canonicalize_name(group_name)
        original_names[normed_group_name].append(group_name)
        normalized_groups[normed_group_name] = value

    errors = []
    for normed_name, names in original_names.items():
        if len(names) > 1:
            errors.append(f"{normed_name} ({', '.join(names)})")
    if errors:
        msg = f"Duplicate dependency group names: {', '.join(errors)}"
        raise Fail(msg)

    original_names_lookup = {
        normed_name: original_names[0]
        for normed_name, original_names in original_names.items()
        if len(original_names) == 1
    }

    return original_names_lookup, normalized_groups


def _resolve_dependency_group(
    dependency_groups: dict[str, list[str | _IncludeGroup]],
    group: str,
    original_names_lookup: dict[str, str],
    past_groups: tuple[str, ...] = (),
) -> set[Requirement]:
    if group in past_groups:
        original_group = original_names_lookup.get(group, group)
        original_past_groups = tuple(original_names_lookup.get(g, g) for g in past_groups)
        msg = f"Cyclic dependency group include: {original_group!r} -> {original_past_groups!r}"
        raise Fail(msg)
    if group not in dependency_groups:
        original_group = original_names_lookup.get(group, group)
        msg = f"dependency group {original_group!r} not found"
        raise Fail(msg)
    raw_group = dependency_groups[group]
    if not isinstance(raw_group, list):
        original_group = original_names_lookup.get(group, group)
        msg = f"dependency group {original_group!r} is not a list"
        raise Fail(msg)

    result = set()
    for item in raw_group:
        if isinstance(item, str):
            result.add(_parse_requirement(item))
        elif (
            isinstance(item, dict)
            and tuple(item.keys()) == ("include-group",)
            and isinstance(raw_include := item["include-group"], str)
        ):
            include_group = canonicalize_name(raw_include)
            result = result.union(
                _resolve_dependency_group(
                    dependency_groups, include_group, original_names_lookup, (*past_groups, group)
                )
            )
        else:
            msg = f"invalid dependency group item: {item!r}"
            raise Fail(msg)
    return result


def _parse_requirement(requirement: str) -> Requirement:
    try:
        return Requirement(requirement)
    except InvalidRequirement as exc:
        msg = f"{requirement!r} is not valid requirement due to {exc}"
        raise Fail(msg) from exc


def _require_shape(
    pyproject: dict[str, TomlValue], pyproject_file: Path, field: str, entries: tuple[str, ...] | None = None
) -> None:
    if (mistyped := mistyped_project_field(pyproject, field, entries)) is not None:
        msg = f"{mistyped} in {pyproject_file} does not have the shape the pyproject.toml specification gives it"
        raise Fail(msg)


def _raise_missing_extra(
    pyproject: dict[str, TomlValue], pyproject_file: Path, project: _ProjectMetadata, extra: NormalizedName
) -> NoReturn:
    _require_shape(pyproject, pyproject_file, "dynamic")
    if "optional-dependencies" in project.get("dynamic", []):
        # the build backend fills in dynamic extras, but dependency groups resolve before any build
        msg = (
            f"cannot read extra {extra!r} for a dependency group: {pyproject_file} marks optional-dependencies as"
            " dynamic, and tox reads the extras a dependency group takes from the project itself only from"
            " [project.optional-dependencies]; list the extra there or use the extras setting"
        )
    else:
        msg = f"extra {extra!r} not found in [project.optional-dependencies] of {pyproject_file}"
    raise Fail(msg)


def _unwrap_nested_extras(
    read_extra: Callable[[NormalizedName], list[str]],
    project_name: NormalizedName,
    dependencies: set[Requirement],
) -> set[Requirement]:
    seen_extras: Final[set[tuple[str, frozenset[Marker]]]] = set()
    pending: Final[list[tuple[Requirement, frozenset[Marker]]]] = [(dep, frozenset()) for dep in dependencies]
    resolved: Final[set[Requirement]] = set()
    while pending:
        dependency, markers = pending.pop()
        # a version or URL names a release of the project, not the checkout, so the installer has to provide it
        if dependency.specifier or dependency.url or canonicalize_name(dependency.name) != project_name:
            if markers:  # the self-reference this came from only applies where its own marker does
                dependency.marker = Marker(
                    " and ".join(f"({marker})" for marker in (*sorted(markers, key=str), dependency.marker) if marker)
                )
            resolved.add(dependency)
            continue
        if dependency.marker is not None:
            markers |= {dependency.marker}
        for extra in dependency.extras:
            _add_extra_to_deps(read_extra, pending, extra, markers, seen_extras)
    return resolved


def _add_extra_to_deps(
    read_extra: Callable[[NormalizedName], list[str]],
    pending: list[tuple[Requirement, frozenset[Marker]]],
    extra: str,
    markers: frozenset[Marker],
    seen_extras: set[tuple[str, frozenset[Marker]]],
) -> None:
    normalized_extra: Final[NormalizedName] = canonicalize_name(extra)
    if (normalized_extra, markers) in seen_extras:
        return
    seen_extras.add((normalized_extra, markers))
    pending.extend((_parse_requirement(requirement), markers) for requirement in read_extra(normalized_extra))


__all__ = [
    "resolve",
]
