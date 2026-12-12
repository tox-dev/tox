"""Handle the tox env info file.

This file at the root of every tox environment contains information about the status of the tox environment: python
version, installed packages, etc.

"""

from __future__ import annotations

__lazy_modules__ = [
    "json",
    "pathlib",
    "tempfile",
]

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from tox.util.typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Generator


class Info:
    """Stores metadata about the tox environment.

    :param path: the directory of the environment

    """

    def __init__(self, path: Path) -> None:
        self._path = path / ".tox-info.json"
        try:
            value = {} if self._path.is_symlink() else json.loads(self._path.read_text())
        except (ValueError, OSError):
            value = {}
        self._content = value if isinstance(value, dict) else {}

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(path={self._path})"

    def has_env_record(self, *, python: bool) -> bool:
        """Check the environment metadata written by its runner.

        :param python: whether the runner also records its Python interpreter

        :returns: whether the file identifies the runner and any required interpreter

        """
        runner = self._content.get("ToxEnv")
        interpreter = self._content.get("Python")
        return (
            isinstance(runner, dict)
            and isinstance(runner.get("name"), str)
            and isinstance(runner.get("type"), str)
            and (not python or (isinstance(interpreter, dict) and isinstance(interpreter.get("version_info"), list)))
        )

    def has(self, section: str, sub_section: str) -> bool:
        """Check for a cached entry without updating it.

        :param section: the primary key
        :param sub_section: the secondary key

        :returns: whether the entry exists

        """
        entries = self._content.get(section)
        return isinstance(entries, dict) and sub_section in entries

    @contextmanager
    def compare(
        self,
        value: Any,
        section: str,
        sub_section: str | None = None,
    ) -> Generator[
        tuple[bool, Any | None],  # simplint: ignore[imprecise-annotation]  # info values have the type of each field
        None,
        None,
    ]:
        """Compare new information with the existing one and update if differs.

        :param value: the value stored
        :param section: the primary key of the information
        :param sub_section: the secondary key of the information

        :yields: a tuple where the first value is if it differs and the second is the old value

        """
        old = self._content.get(section)
        if sub_section is not None:
            old = old.get(sub_section) if isinstance(old, dict) else None
        if isinstance(value, dict) and not isinstance(old, dict):
            old = None

        if old == value:
            yield True, old
        else:
            raised = True
            try:
                yield False, old
                raised = False
            finally:
                if not raised:  # only update when the body did not raise
                    if sub_section is None:
                        self._content[section] = value
                    elif isinstance(self._content.get(section), dict):
                        self._content[section][sub_section] = value
                    else:
                        self._content[section] = {sub_section: value}
                    self._write()

    def _write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Replace the state path itself so a link cannot redirect the write.
        file_descriptor, temporary_name = tempfile.mkstemp(
            dir=self._path.parent, prefix=f"{self._path.name}.", suffix=".tmp"
        )
        temporary_path: Final[Path] = Path(temporary_name)
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as handler:
                handler.write(json.dumps(self._content, indent=2))
            temporary_path.replace(self._path)
        finally:
            temporary_path.unlink(missing_ok=True)

    def reset(self) -> None:
        """Forget the stored information, so it is written again on the next save."""
        self._content = {}


__all__ = [
    "Info",
]
