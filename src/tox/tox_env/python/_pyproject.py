from __future__ import annotations

__lazy_modules__ = [
    "packaging.requirements",
    "tomllib",
    "tox.tox_env.errors",
]

import tomllib
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement

from tox.tox_env.errors import Fail

if TYPE_CHECKING:
    from datetime import date, datetime, time
    from pathlib import Path
    from typing import TypeAlias

    TomlValue: TypeAlias = (
        dict[str, "TomlValue"] | list["TomlValue"] | str | int | float | bool | date | datetime | time
    )


def load_pyproject(pyproject_file: Path) -> dict[str, TomlValue]:
    try:
        return tomllib.loads(pyproject_file.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"invalid pyproject.toml at {pyproject_file}: {exc}"
        raise Fail(msg) from exc


def load_optional_dependencies(project: dict[str, TomlValue], pyproject_file: Path) -> dict[str, list[str]]:
    if "optional-dependencies" not in project:
        return {}
    raw_optional = require_table(project["optional-dependencies"], "project.optional-dependencies", pyproject_file)
    return {
        extra: require_str_list(reqs, f"project.optional-dependencies.{extra}", pyproject_file)
        for extra, reqs in raw_optional.items()
    }


def require_table(value: TomlValue, field: str, pyproject_file: Path) -> dict[str, TomlValue]:
    if not isinstance(value, dict):
        msg = f"{field} in {pyproject_file} must be a table, got {type(value).__name__}"
        raise Fail(msg)
    return value


def require_str_list(value: TomlValue, field: str, pyproject_file: Path) -> list[str]:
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


def require_str(value: TomlValue, field: str, pyproject_file: Path) -> str:
    if not isinstance(value, str):
        msg = f"{field} in {pyproject_file} must be a string, got {type(value).__name__}"
        raise Fail(msg)
    return value


def parse_requirement(requirement: str) -> Requirement:
    try:
        return Requirement(requirement)
    except InvalidRequirement as exc:
        msg = f"{requirement!r} is not valid requirement due to {exc}"
        raise Fail(msg) from exc


__all__ = [
    "load_optional_dependencies",
    "load_pyproject",
    "parse_requirement",
    "require_str",
    "require_str_list",
    "require_table",
]
