from __future__ import annotations

__lazy_modules__ = [
    "collections.abc",
    "glob",
    "packaging.requirements",
    "pathlib",
    "tox.config.set_env",
    "tox.config.types",
    "tox.tox_env.python.pip.req_file",
    f"{__spec__.parent}.replacer",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from collections.abc import Mapping, Sequence
from glob import escape
from pathlib import Path
from typing import TYPE_CHECKING, Final

from packaging.requirements import Requirement

from tox.config.set_env import SetEnv
from tox.config.types import Command, EnvList, InstallCommandText
from tox.tox_env.python.pip.req_file import PythonConstraints, PythonDeps

from .replacer import Arguments, HostText, InstallHostText, RequirementLines, quote_args

if TYPE_CHECKING:
    from typing_extensions import TypeIs


def stringify_reference(
    value: object,  # simplint: ignore[imprecise-annotation]  # stringifies any configuration value
    *,
    constant: bool,
    glob_pattern: bool = False,
) -> str:
    """Convert a value to the text a replacement expands to.

    :param value: the value to convert
    :param constant: whether the value is a constant of the configuration
    :param glob_pattern: whether to quote glob metacharacters in a path

    :returns: the text of the value

    """
    if isinstance(value, (PythonDeps, PythonConstraints)):
        return RequirementLines(
            stringify(value)[0],
            command_text="\n".join(value.lines(for_command=True)),
            requirement_text="\n".join(value.lines(preserve_host_values=True)),
        )
    if not _is_command_argument_value(value) or (isinstance(value, str) and not constant):
        return stringify(value)[0]
    if isinstance(value, (str, Path)):
        is_path = isinstance(value, Path)
        return Arguments([escape(str(value)) if glob_pattern and is_path else str(value)], is_path=is_path)
    entries: Final[list[str]] = [str(entry) for entry in value]
    return Arguments(sorted(entries) if isinstance(value, set) else entries)


def stringify(  # ruff:ignore[too-many-return-statements]  # distinct outcomes
    value: object,  # simplint: ignore[imprecise-annotation]  # stringifies any configuration value
    *,
    env_separator: str = "\n",
) -> tuple[str, bool]:
    """Convert a value to text.

    :param value: the value to convert
    :param env_separator: separator between environment names

    :returns: the text of the value, and whether it is built from several entries

    """
    if isinstance(value, str):
        return value, False
    if isinstance(value, (Path, float, int, bool)):
        return str(value), False
    if isinstance(value, Mapping):
        return "\n".join(f"{stringify(k)[0]}={stringify(v, env_separator=', ')[0]}" for k, v in value.items()), True
    if isinstance(value, Sequence):
        return HostText.from_parts([stringify(i)[0] for i in value], separator="\n"), True
    if isinstance(value, set):
        return "\n".join(sorted(stringify(i)[0] for i in value)), True
    if isinstance(value, EnvList):
        return env_separator.join(value.envs), True
    if isinstance(value, Command):
        return HostText.from_parts(
            [
                *value.raw_args[: len(value.raw_args) - len(value.args)],
                HostText.command_argument(quote_args(value.args)),
            ],
            separator=" ",
        ), True
    if isinstance(value, SetEnv):
        return stringify({key: value.load(key) for key in sorted(value)})
    if isinstance(value, (PythonDeps, PythonConstraints)):
        return stringify(value.lines())
    return str(value), False


def _is_command_argument_value(
    value: object,
) -> TypeIs[str | Path | Sequence[str | Path | Requirement] | set[str | Path | Requirement]]:
    return isinstance(value, (str, Path)) or (
        isinstance(value, (Sequence, set)) and all(isinstance(entry, (str, Path, Requirement)) for entry in value)
    )


def stringify_install_command(command: Command) -> InstallCommandText:
    """Keep authored placeholders distinct from literal arguments across an INI reference.

    :param command: the referenced template

    :returns: the encoded template for the command parser

    """
    encoded = Command(
        [InstallCommandText.encode_fragment(arg) for arg in command.raw_args],
        parse_dash=command.ignore_exit_code,
        parse_bang=command.invert_exit_code,
    )
    text = stringify(encoded)[0]
    return InstallHostText(text, spans=text.spans) if isinstance(text, HostText) else InstallCommandText(text)


__all__ = [
    "stringify",
    "stringify_install_command",
    "stringify_reference",
]
