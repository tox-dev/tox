from __future__ import annotations

__lazy_modules__ = [
    "collections",
    "tox.execute.request",
]

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from tox.execute.request import shell_cmd
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


class CircularChainError(ValueError):
    """circular chain in config"""


class MissingRequiredConfigKeyError(ValueError):
    """missing required config key

    Used by the two toml loaders in order to identify if config keys are present.

    """


class Command:  # ruff:ignore[eq-without-hash]  # mutable value type
    """A command to execute."""

    def __init__(self, args: list[str], *, parse_dash: bool = True, parse_bang: bool = True) -> None:
        """Create a new command to execute.

        :param args: the command line arguments (first value can be ``-`` to indicate ignore the exit code)
        :param parse_dash: whether a leading dash argument is an exit-code prefix
        :param parse_bang: whether a leading bang argument is an exit-code prefix

        """
        self.ignore_exit_code: bool = parse_dash and args[0] == "-"  #: Ignore a nonzero exit code.
        self.invert_exit_code: bool = parse_bang and args[0] == "!"  #: flipped exit code (non-zero = success)
        self.args: list[str] = (
            args[1:] if self.ignore_exit_code or self.invert_exit_code else args
        )  #: the command line arguments

    @override
    def __repr__(self) -> str:
        return f"{type(self).__name__}(args={self.raw_args!r})"

    @property
    def raw_args(self) -> list[str]:
        """The arguments with the exit code prefix, ``-`` to ignore the exit code or ``!`` to invert it."""
        return (["-"] if self.ignore_exit_code else ["!"] if self.invert_exit_code else []) + self.args

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Command):
            return NotImplemented
        return (self.args, self.ignore_exit_code, self.invert_exit_code) == (
            other.args,
            other.ignore_exit_code,
            other.invert_exit_code,
        )

    @override
    def __ne__(self, other: object) -> bool:
        return not (self == other)

    @property
    def shell(self) -> str:
        """A shell representation of the command, platform dependent."""
        return shell_cmd(self.args)


class InstallCommand(Command):
    """A parsed command with slots for pip options and package arguments."""

    def __init__(self, args: list[str], *, parse_dash: bool = True, parse_bang: bool = True) -> None:
        """:param args: arguments read from an install command template
        :param parse_dash: whether a leading dash argument is an exit-code prefix
        :param parse_bang: whether a leading bang argument is an exit-code prefix

        """
        super().__init__(
            [
                InstallLiteral(arg)
                if arg in InstallPlaceholder.VALUES and not isinstance(arg, InstallPlaceholder)
                else arg
                for arg in args
            ],
            parse_dash=parse_dash,
            parse_bang=parse_bang,
        )


class InstallLiteral(str):  # ruff:ignore[subclass-builtin]  # keep literal arguments through mutable argv
    """An argument whose text matches a slot without originating in the template."""

    __slots__ = ()


class InstallPlaceholder(str):  # ruff:ignore[subclass-builtin]  # retain template identity in a command argument
    """An authored install command slot.

    :var VALUES: placeholders available in an install command

    """

    __slots__ = ()

    VALUES: Final[frozenset[str]] = frozenset({"{opts}", "{packages}"})


class InstallCommandText(str):  # ruff:ignore[subclass-builtin]  # carry the marker encoding through the loader
    """Preserve placeholder identity through command quoting."""

    __slots__ = ()

    _MARK: Final[str] = "\x00"
    _ENCODED: Final[re.Pattern[str]] = re.compile(
        f"{_MARK}({_MARK}|{'|'.join(map(re.escape, sorted(InstallPlaceholder.VALUES)))})"
    )

    @classmethod
    def encode_fragment(cls, text: str) -> str:
        """Use an escaped marker so text values cannot acquire template syntax.

        :param text: a literal fragment or an authored placeholder

        :returns: the fragment to pass to the command parser

        """
        return cls._MARK + text if isinstance(text, InstallPlaceholder) else text.replace(cls._MARK, cls._MARK * 2)

    @classmethod
    def decode_argument(cls, text: str) -> str:
        """Restore text while retaining the identity of whole placeholder arguments.

        :param text: one argument read by the command parser

        :returns: a string or a typed placeholder

        """
        if text.startswith(cls._MARK) and text[1:] in InstallPlaceholder.VALUES:
            return InstallPlaceholder(text[1:])
        return cls._ENCODED.sub(r"\1", text)


class EnvList:  # ruff:ignore[eq-without-hash]  # mutable value type
    """A tox environment list."""

    def __init__(self, envs: Sequence[str]) -> None:
        """Crate a new tox environment list.

        :param envs: the list of tox environments

        """
        self.envs = list(OrderedDict((e, None) for e in envs).keys())

    @override
    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.envs!r})"

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EnvList):
            return NotImplemented
        return self.envs == other.envs

    @override
    def __ne__(self, other: object) -> bool:
        return not (self == other)

    def __iter__(self) -> Iterator[str]:
        """:returns: iterator that goes through the defined env-list"""
        return iter(self.envs)


@dataclass(frozen=True, slots=True, kw_only=True)
class FactorGroup:
    """``default`` stands in wherever an environment name carries none of ``values``.

    :param values: the factor values of the group
    :param default: the value used when no factor is active
    :param env_values: the value the group takes in each environment its matrix generated

    """

    values: list[str]
    default: str | None = None
    env_values: dict[str, str] = field(default_factory=dict)


__all__ = [
    "CircularChainError",
    "Command",
    "EnvList",
    "FactorGroup",
    "InstallCommand",
    "InstallCommandText",
    "InstallLiteral",
    "InstallPlaceholder",
    "MissingRequiredConfigKeyError",
]
