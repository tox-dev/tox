from __future__ import annotations

__lazy_modules__ = [
    "tomllib",
    "tox.config.types",
]

import tomllib
from typing import TYPE_CHECKING

from tox.config.types import MissingRequiredConfigKeyError

from .ini import IniSource

if TYPE_CHECKING:
    from pathlib import Path


class LegacyToml(IniSource):
    """Configuration read from the ``tool.tox`` legacy ini table of a ``pyproject.toml`` file.

    :param path: the path of the ``pyproject.toml`` file

    :var FILENAME: the name of the file, ``pyproject.toml``

    """

    FILENAME = "pyproject.toml"

    def __init__(self, path: Path) -> None:
        if not path.exists():
            raise ValueError
        toml_content = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        try:
            content = toml_content["tool"]["tox"]["legacy_tox_ini"]
        except (KeyError, TypeError) as exc:  # TypeError when tool or tool.tox is not a table
            msg = f"`tool.tox.legacy_tox_ini` missing from {path}"
            raise MissingRequiredConfigKeyError(msg) from exc
        if not isinstance(content, str):
            msg = f"`tool.tox.legacy_tox_ini` must be a string, got {type(content).__name__}"
            raise ValueError(msg)  # ruff:ignore[type-check-without-type-error]  # discover catches ValueError
        super().__init__(path, content=content)


__all__ = [
    "LegacyToml",
]
