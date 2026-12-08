from __future__ import annotations

from types import GenericAlias, MappingProxyType
from typing import TYPE_CHECKING, Final, get_args

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date, datetime, time
    from typing import TypeAlias

    TomlValue: TypeAlias = (
        dict[str, "TomlValue"] | list["TomlValue"] | str | int | float | bool | date | datetime | time
    )

# the [project] fields tox reads without asking the build backend, with the TOML shape the pyproject.toml specification
# gives each
_PROJECT_FIELDS: Final[MappingProxyType[str, type | GenericAlias]] = MappingProxyType({
    "name": str,
    "dynamic": list[str],
    "dependencies": list[str],
    "optional-dependencies": dict[str, list[str]],
})


def mistyped_project_field(
    pyproject: dict[str, TomlValue], field: str, entries: Iterable[str] | None = None
) -> str | None:
    if not isinstance(project := pyproject.get("project", {}), dict):
        return "project"
    if field not in project:
        return None
    value, shape = project[field], _PROJECT_FIELDS[field]
    if entries is None:
        return None if _matches(value, shape) else f"project.{field}"
    # a caller that reads only some entries of a table field checks the table and those entries alone
    if not isinstance(value, dict):
        return f"project.{field}"
    entry_shape = get_args(shape)[1]
    return next((f"project.{field}.{entry}" for entry in entries if not _matches(value[entry], entry_shape)), None)


def _matches(value: TomlValue, shape: type | GenericAlias) -> bool:
    if isinstance(shape, GenericAlias):
        if shape.__origin__ is list:
            return isinstance(value, list) and all(_matches(item, shape.__args__[0]) for item in value)
        return isinstance(value, dict) and all(_matches(item, shape.__args__[1]) for item in value.values())
    return isinstance(value, shape)


__all__ = [
    "mistyped_project_field",
]
