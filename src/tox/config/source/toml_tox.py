"""Load from a tox.toml file."""

from __future__ import annotations

from .toml_pyproject import TomlPyProject, TomlSection


class _TomlToxSection(TomlSection):
    PREFIX = ()


class TomlTox(TomlPyProject):
    """Configuration sourced from a pyproject.toml files.

    :var FILENAME: the name of the configuration file, ``tox.toml``

    """

    FILENAME = "tox.toml"
    # a ``tox.toml`` passed with ``-c`` under another name, such as ``tox-local.toml``, holds the same content
    _NAME_REQUIRED = False
    _Section = _TomlToxSection


__all__ = [
    "TomlTox",
]
