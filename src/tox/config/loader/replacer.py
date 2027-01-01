"""Apply value substitution (replacement) on tox strings."""

from __future__ import annotations

__lazy_modules__ = [
    "bisect",
    "copy",
    "functools",
    "glob",
    "itertools",
    "operator",
    "pathlib",
    "shlex",
]

import dataclasses
import glob
import logging
import os
import re
import shlex
import sys
from abc import ABC, abstractmethod
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from copy import copy
from functools import partial
from itertools import starmap
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, TypeVar, Union, get_args, get_origin

from tox.config.types import CircularChainError, Command, EnvList, InstallCommandText, InstallPlaceholder
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from types import UnionType
    from typing import Self

    from tox.config.main import Config
    from tox.config.set_env import SetEnv

    from .api import ConfigLoadArgs


_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

# split alongside :, unless it is preceded by a single capital letter (Windows drive letters in paths)
_ARG_DELIMITER: Final[str] = ":"
_REPLACE_START: Final[str] = "{"
_REPLACE_END: Final[str] = "}"
_BACKSLASH_ESCAPE_CHARS: Final[tuple[str, ...]] = (
    _ARG_DELIMITER,
    _REPLACE_START,
    _REPLACE_END,
    "[",
    "]",
)
MAX_REPLACE_DEPTH: Final[int] = 100
"""Maximum depth of nested replacements, deeper ones are not expanded."""
_REQUIREMENT_LINE_BREAKS: Final[str] = r"[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]"


class RawText(str):  # ruff:ignore[subclass-builtin] # keep the origin through the str replacement interface
    """Text that is not subject to replacement, as it came from the configuration itself."""

    __slots__ = ()


class ReplaceReference(ABC):
    """A reference to a replacement, which knows how to resolve the names it is given."""

    @abstractmethod
    def __call__(self, value: str, conf_args: ConfigLoadArgs) -> str | ConfigDefault | None:
        """Perform a reference replacement.

        :param value: the raw value
        :param conf_args: the configuration loads argument object

        :returns: replacement text, an authored fallback, or None if no reference matches

        """
        raise NotImplementedError


MatchArg = Sequence[Union[str, "MatchExpression"]]
"""The arguments of a replacement, as plain text or as nested replacement expressions."""
_OtherFragment = TypeVar("_OtherFragment")


def replace_command_lines(
    conf: Config,
    reference: ReplaceReference,
    value: str | MatchExpression,
    args: ConfigLoadArgs,
    *,
    single_command: bool = False,
) -> str:
    """Replace all active tokens within value, where each line of value is one command.

    :param conf: the configuration to resolve the tokens against
    :param reference: the configuration key the value belongs to
    :param value: the command lines to expand
    :param args: the loader arguments that scope the lookup
    :param single_command: whether the whole value is one command, so its quoted arguments may span lines

    :returns: the value with every active token replaced

    """
    replacer: Final[_CommandLinesReplacer] = _CommandLinesReplacer(
        conf, reference, conf_args=args, single_command=single_command
    )
    replacer.program = True
    return replacer.expand(value)


def replace_program(conf: Config, reference: ReplaceReference, value: str, args: ConfigLoadArgs) -> str:
    """Replace the tokens of a value that names a program to run.

    :param conf: the global config
    :param reference: the reference the value comes from
    :param value: the value to replace
    :param args: env args

    :returns: the value with its replacements resolved

    """
    replacer: Final[Replacer] = Replacer(conf, reference, conf_args=args)
    replacer.program = True
    return replacer.expand(value)


def replace_requirement_lines(
    conf: Config,
    reference: ReplaceReference,
    value: str | MatchExpression,
    args: ConfigLoadArgs,
    *,
    callbacks: RequirementLineCallbacks,
) -> str:
    """Replace the tokens of a requirements value, line by line.

    :param conf: the global config
    :param reference: the reference the value comes from
    :param value: the value to replace
    :param args: env args
    :param callbacks: the validation and protection callbacks for requirement lines

    :returns: the value with its replacements resolved

    """
    return _RequirementLinesReplacer(conf, reference, conf_args=args, callbacks=callbacks).expand(value)


def replace_for(
    of_type: type[object]  # simplint: ignore[imprecise-annotation]  # replacement values have no single type
    | UnionType,
) -> Callable[[Config, ReplaceReference, str | MatchExpression, ConfigLoadArgs], str]:
    """Get the replacement function for a value type.

    :param of_type: the type of the value to replace

    :returns: the function that replaces the tokens of a value of that type

    """
    kinds: Final[set[type | UnionType]] = {get_origin(kind) or kind for kind in (of_type, *get_args(of_type))}
    if of_type == list[Command]:
        return replace
    if dict in kinds:
        separators = ",\n{}" if EnvList in kinds else "\n"
        return lambda conf, reference, value, args: _MappingReplacer(
            conf, reference, conf_args=args, separators=separators
        ).expand(value)
    if EnvList in kinds:
        return partial(replace_entries, separators=",\n{}")
    if kinds & {list, set}:
        return replace_entries
    return replace


def replace(
    conf: Config, reference: ReplaceReference, value: str | MatchExpression, args: ConfigLoadArgs, depth: int = 0
) -> str:
    """Replace all active tokens within value according to the config.

    :param conf: the configuration to resolve the tokens against
    :param reference: the configuration key the value belongs to
    :param value: the text or expression to expand
    :param args: the loader arguments that scope the lookup
    :param depth: the current nesting depth, which stops runaway recursive references

    :returns: the value with every active token replaced

    :raises MatchError: if an environment variable supplies a parent component in a directory tox clears

    """
    result = Replacer(conf, reference, conf_args=args, depth=depth).expand(value)
    if args.cleanup_dir and isinstance(result, HostText):
        offset = 0
        for part in result.replace(os.sep, "/").split("/"):
            if part == ".." and any(start < offset + 2 and end > offset for start, end in result.spans):
                msg = "substitution introduced a parent directory (..) in a directory tox empties"
                raise MatchError(msg)
            offset += len(part) + 1
    return result


def replace_entries(
    conf: Config,
    reference: ReplaceReference,
    value: str | MatchExpression,
    args: ConfigLoadArgs,
    *,
    separators: str = ",\n",
) -> str:
    """Replace the tokens of a value that holds a list of entries.

    :param conf: the global config
    :param reference: the reference the value comes from
    :param value: the value to replace
    :param args: env args
    :param separators: the characters that separate the entries

    :returns: the value with its replacements resolved

    """
    return _EntriesReplacer(conf, reference, conf_args=args, separators=separators).expand(value)


def replace_once(conf: Config, reference: ReplaceReference, value: str | MatchExpression, args: ConfigLoadArgs) -> str:
    """Replace the active tokens within value, but not the tokens within the text they are replaced with.

    :param conf: the configuration to resolve the tokens against
    :param reference: the configuration key the value belongs to
    :param value: the text or expression whose tokens are replaced once
    :param args: the loader arguments that scope the lookup

    :returns: the value with its active tokens replaced, without expanding the replacements

    """
    parts: Final[Sequence[str]] = Replacer(conf, reference, conf_args=args, recursive=False)(find_replace_expr(value))
    return parts[0] if len(parts) == 1 and isinstance(parts[0], LoadedText) else HostText.from_parts(parts)


def find_replace_expr(value: str | MatchExpression) -> MatchArg:
    """Find all replaceable tokens within value.

    :param value: the text or expression to scan for replaceable tokens

    :returns: the replaceable tokens found, in order

    """
    if isinstance(value, MatchExpression):
        return [value]
    return MatchExpression.parse_and_split_to_terminator(value)[0][0]


class LoadedText(str):  # ruff:ignore[subclass-builtin]  # keep loaded values through the str replacement interface
    """Text written from values a setting already loaded, passed on as is when a replacement is only this text."""

    __slots__ = ()


class MatchExpression:  # ruff:ignore[eq-without-hash]  # mutable value type
    """An expression that is handled specially by the Replacer.

    :param expr: the parsed parts of the expression
    :param term_pos: the position in the source text where the expression ends
    :param host: whether the expression comes from a host variable
    :param literal: whether the expression is kept as written

    """

    def __init__(
        self, expr: Sequence[MatchArg], term_pos: int | None = None, *, host: bool = False, literal: bool = False
    ) -> None:
        self.expr = expr
        self.term_pos = term_pos
        self.host = host
        self.literal = literal

    @override
    def __repr__(self) -> str:
        return f"MatchExpression(expr={self.expr!r}, term_pos={self.term_pos!r})"

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, type(self)):
            return self.expr == other.expr
        return NotImplemented

    @classmethod
    def _next_replace_expression(cls, value: str) -> MatchExpression | None:
        # Process a curly brace replacement expression.
        if value.startswith("[]"):
            # `[]` is shorthand for `{posargs}`
            return MatchExpression(expr=[["posargs"]], term_pos=1)
        if not value.startswith(_REPLACE_START):
            return None
        try:
            # recursively handle inner expression
            rec_expr, term_pos = cls.parse_and_split_to_terminator(
                cls._fragment(value, 1),
                terminator=_REPLACE_END,
                split=_ARG_DELIMITER,
            )
        except MatchError:
            # didn't find the expected terminator character, so treat `{` as if escaped.
            pass
        else:
            return MatchExpression(
                expr=rec_expr,
                term_pos=term_pos,
                host=isinstance(value, HostText) and value.covers(term_pos + 1),
                literal=isinstance(value, HostText) and value.covers_literal(term_pos + 1),
            )
        return None

    @classmethod
    def parse_and_split_to_terminator(
        cls,
        value: str,
        terminator: str = "",
        split: str | None = None,
    ) -> tuple[Sequence[MatchArg], int]:
        """Tokenize `value` to up `terminator` character.

        If `split` is given, multiple arguments will be returned.

        Returns list of arguments (list of str or MatchExpression) and final character position examined in value.

        This function recursively calls itself via `_next_replace_expression`.

        :param value: the text to tokenize
        :param terminator: the character that ends the tokenized text
        :param split: the character that separates multiple arguments

        :returns: the parsed arguments and the position where tokenizing stopped

        :raises MatchError: when the text does not form a valid expression

        """
        args = []
        last_arg: list[str | MatchExpression] = []
        pos = 0

        while pos < len(value):
            if (escaped := cls._escaped_fragment(value, pos)) is not None:
                last_arg.append(escaped)
                pos += 2
                continue
            if terminator and value.startswith(terminator, pos):
                pos += len(terminator)
                break
            if split and value.startswith(split, pos):
                # found a new argument
                args.append(last_arg)
                last_arg = []
                pos += len(split)
                continue
            if (value[pos] == _REPLACE_START or value.startswith("[]", pos)) and (
                expr := cls._next_replace_expression(cls._fragment(value, pos))
            ) is not None:
                pos += (expr.term_pos or 0) + 1
                last_arg.append(expr)
                continue
            next_pos = cls._next_special_position(value, pos, terminator, split)
            last_arg.append(cls._fragment(value, pos, next_pos))
            pos = next_pos
        else:  # fell out of the loop
            if terminator:
                msg = f"{terminator!r} remains unmatched in {value!r}"
                raise MatchError(msg)
        args.append(last_arg)
        return [_flatten_string_fragments(a) for a in args], pos

    @classmethod
    def _escaped_fragment(cls, value: str, pos: int) -> str | None:
        if len(value) > pos + 1 and value[pos] == "\\":
            if value[pos + 1] in _BACKSLASH_ESCAPE_CHARS:
                return cls._fragment(value, pos + 1, pos + 2)
            if value[pos + 1] == "\\":
                # Keep both backslashes for the later shlex pass.
                return cls._fragment(value, pos, pos + 2)
        return None

    @staticmethod
    def _next_special_position(value: str, pos: int, terminator: str, split: str | None) -> int:
        # Group plain text to avoid rebuilding origin spans per character.
        return min(
            (
                at
                for char in ("\\", _REPLACE_START, "[", terminator, split)
                if char and (at := value.find(char, pos + 1)) >= 0
            ),
            default=len(value),
        )

    @staticmethod
    def _fragment(value: str, start: int, end: int | None = None) -> str:
        return value.fragment(start, end) if isinstance(value, HostText) else value[start:end]


class MatchError(Exception):
    """Couldn't find end terminator in MatchExpression."""


def _flatten_string_fragments(fragments: Sequence[str | _OtherFragment]) -> list[str | _OtherFragment]:
    result: list[str | _OtherFragment] = []
    last_str: list[str] = []
    for obj in fragments:
        if isinstance(obj, str):
            last_str.append(obj)
        else:
            if last_str:
                result.append(HostText.from_parts(last_str))
                last_str = []
            result.append(obj)
    if last_str:
        result.append(HostText.from_parts(last_str))
    return result


class HostText(str):  # ruff:ignore[subclass-builtin]  # keep the host spans through the str replacement interface
    """Text that keeps track of the spans that came from the configuration and of its literal spans.

    :var spans: the spans of the text that came from the configuration
    :var literal_spans: the spans of the text that is taken literally

    """

    __slots__ = ("literal_spans", "spans")
    spans: tuple[tuple[int, int], ...]
    literal_spans: tuple[tuple[int, int], ...]

    def __new__(
        cls,
        value: str,
        *,
        spans: tuple[tuple[int, int], ...] | None = None,
        literal_spans: tuple[tuple[int, int], ...] = (),
        literal: bool = False,
    ) -> Self:
        result: Final[Self] = super().__new__(cls, value)
        result.spans = ((0, len(value)),) if spans is None else spans
        result.literal_spans = ((0, len(value)),) if literal else literal_spans
        return result

    @override
    def splitlines(self, keepends: bool = False) -> list[str]:
        lines: Final[list[str]] = []
        offset = 0
        for line in super().splitlines(keepends=True):
            line_length: int = len(line) if keepends else len(line.rstrip("\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"))
            lines.append(self.fragment(offset, offset + line_length))
            offset += len(line)
        return lines

    def fragment(self, start: int, end: int | None = None) -> str:
        """Get a part of the text, keeping the spans that fall within it.

        :param start: the start index of the part
        :param end: the end index of the part, the end of the text when ``None``

        :returns: the part of the text

        """
        stop: Final[int] = len(self) if end is None else end
        spans: Final[tuple[tuple[int, int], ...]] = self._fragment_spans(self.spans, start, stop)
        value: Final[str] = super().__getitem__(slice(start, stop))
        return (
            HostText(value, spans=spans, literal_spans=self._fragment_spans(self.literal_spans, start, stop))
            if spans
            else value
        )

    @staticmethod
    def _fragment_spans(spans: tuple[tuple[int, int], ...], start: int, stop: int) -> tuple[tuple[int, int], ...]:
        first = bisect_right(spans, start, key=itemgetter(1))
        last = bisect_left(spans, stop, key=itemgetter(0))
        return tuple(
            (max(span_start, start) - start, min(span_end, stop) - start) for span_start, span_end in spans[first:last]
        )

    @override
    def strip(self, chars: str | None = None) -> str:
        return self.fragment(len(self) - len(super().lstrip(chars)), len(super().rstrip(chars)))

    def covers(self, end: int) -> bool:
        """Check whether the first span covers the text up to an index.

        :param end: the index to check up to

        :returns: whether the first span covers the text up to that index

        """
        return self.spans[0][0] == 0 and self.spans[0][1] >= end

    def covers_literal(self, end: int) -> bool:
        """Check whether the first literal span covers the text up to an index.

        :param end: the index to check up to

        :returns: whether the first literal span covers the text up to that index

        """
        return bool(self.literal_spans) and self.literal_spans[0][0] == 0 and self.literal_spans[0][1] >= end

    def find_config(self, char: str, start: int) -> int:
        """Find the first occurrence of a character that the configuration wrote rather than a host value.

        :param char: the character to find
        :param start: the index to search from

        :returns: the index of that occurrence, ``-1`` when there is none

        """
        at = self.find(char, start)
        while at != -1 and self.is_host_at(at):
            at = self.find(char, at + 1)
        return at

    def is_host_at(self, position: int) -> bool:
        """Check whether a character came from a host value.

        :param position: the character offset

        :returns: whether a host span contains the character

        """
        index = bisect_right(self.spans, position, key=itemgetter(0))
        return bool(index) and position < self.spans[index - 1][1]

    @classmethod
    def command_argument(cls, text: str) -> str:
        """Keep substituted dashes distinct from exit-code prefixes.

        :param text: the rendered command argument

        :returns: the text with its dashes marked as data

        """
        spans = tuple((at, at + 1) for at, char in enumerate(text) if char == "-")
        return cls(text, spans=spans) if spans else str(text)

    def protect(self, protector: _HostValueProtector) -> str:
        """Protect the spans of the text that came from the configuration, so they are not replaced again.

        :param protector: the protector that escapes the text

        :returns: the protected text

        """
        parts: Final[list[str]] = []
        offset = 0
        for start, end in self.spans:
            literal_spans = tuple(
                (len(protector(self[start:literal_start])), len(protector(self[start:literal_end])))
                for literal_start, literal_end in self.literal_spans
                if start <= literal_start and literal_end <= end
            )
            parts.extend((self[offset:start], HostText(protector(self[start:end]), literal_spans=literal_spans)))
            offset = end
        parts.append(self[offset:])
        return type(self).from_parts(parts)

    @classmethod
    def from_parts(cls, parts: Sequence[str], *, separator: str = "") -> str:
        """Join parts into one text, keeping the spans of the parts that are host text.

        :param parts: the parts to join
        :param separator: the text placed between two parts

        :returns: the joined text

        """
        spans: list[tuple[int, int]] = []
        literal_spans: list[tuple[int, int]] = []
        offset = 0
        for index, part in enumerate(parts):
            if isinstance(part, HostText):
                for part_spans, joined_spans in ((part.spans, spans), (part.literal_spans, literal_spans)):
                    for start, end in part_spans:
                        absolute_start, absolute_end = offset + start, offset + end
                        if joined_spans and joined_spans[-1][1] == absolute_start:
                            joined_spans[-1] = joined_spans[-1][0], absolute_end
                        else:
                            joined_spans.append((absolute_start, absolute_end))
            offset += len(part) + (len(separator) if index + 1 < len(parts) else 0)
        joined: Final[str] = separator.join(parts)
        return cls(joined, spans=tuple(spans), literal_spans=tuple(literal_spans)) if spans else joined


class Replacer:  # simplint: ignore[unexported-public-name] internal replacer
    """Expand the replacement expressions of a value against the configuration.

    :param conf: the configuration the replacements read from
    :param reference: the reference used to resolve the replacement names
    :param conf_args: the arguments of the configuration load
    :param depth: how many replacements deep this replacer runs
    :param recursive: whether the replacements of replacements are expanded

    :var program: whether the value is a command line, where positional arguments resolve first
    :var root: the replacer the nested replacers report to
    :var depth_exhausted: whether a replacement hit the maximum depth

    """  # simplint: ignore[function-docstring] existing replacer docs

    # Recursively expand MatchExpression against the config and loader.
    def __init__(
        self,
        conf: Config,
        reference: ReplaceReference,
        conf_args: ConfigLoadArgs,
        depth: int = 0,
        *,
        recursive: bool = True,
    ) -> None:
        self.conf = conf
        self.reference = reference
        self.conf_args = conf_args
        self.depth = depth
        self.recursive = recursive
        self.program = False
        self.root: Replacer = self
        self.depth_exhausted: bool = False

    def __call__(self, value: MatchArg) -> Sequence[str]:
        result: Final[list[str]] = []
        for part in value:
            if isinstance(part, MatchExpression):
                if part.literal or self.root.depth_exhausted:
                    literal = self._literal_match(part)
                    result.append(HostText(literal, literal=part.literal) if part.host else literal)
                else:
                    result.append(self._replace_match(part)[0])
            else:
                result.append(part)
        return result

    @classmethod
    def _literal_match(cls, value: MatchExpression) -> str:
        args: Final[Iterator[str]] = (
            "".join(cls._literal_match(part) if isinstance(part, MatchExpression) else part for part in arg)
            for arg in value.expr
        )
        return f"{{{_ARG_DELIMITER.join(args)}}}"

    def _replace_match(self, value: MatchExpression) -> tuple[str, bool]:
        replaced: Final[list[Sequence[str]]] = [
            self._argument_replacer(value.expr, at)(arg) for at, arg in enumerate(value.expr)
        ]
        flattened_args: Final[list[str]] = list(starmap(self._flatten_arg, zip(value.expr, replaced, strict=True)))
        replace_value: Final[str | ConfigDefault | None] = self._replace_args(flattened_args)
        if replace_value is not None:
            return self._resolved(replace_value, value, replaced), True
        return self._unresolved(value, flattened_args), False

    def _argument_replacer(self, expr: Sequence[MatchArg], at: int) -> Self:
        if expr[0] != ["glob"] or at != 1 or self.conf_args.glob_pattern:
            return self
        replacement = copy(self)
        replacement.conf_args = self.conf_args.copy(glob_pattern=True)
        return replacement

    def _flatten_arg(  # ruff:ignore[unused-self]  # override keeps self
        self,
        value: MatchArg,  # ruff:ignore[unused-method-parameter]  # override signature
        replaced: Sequence[str],
    ) -> str:
        return HostText.from_parts(replaced)

    def _replace_args(self, flattened_args: list[str]) -> str | ConfigDefault | None:
        # Isolate chain updates from adjacent substitutions (#2869).
        conf_args: Final[ConfigLoadArgs] = self.conf_args.copy()
        replace_value: Final[str | ConfigDefault | None] = self._resolve_replace(
            flattened_args[0], flattened_args[1:], flattened_args, conf_args
        )
        if replace_value is not None and (
            self.recursive
            and not self.root.depth_exhausted
            and isinstance(replace_value, RawText)
            and any(
                isinstance(match, MatchExpression) and not match.literal for match in find_replace_expr(replace_value)
            )
        ):
            try:
                return self._nested(conf_args).expand(replace_value)
            except MatchRecursionError as error:
                _LOGGER.warning(str(error))
        return replace_value

    def _resolve_replace(
        self, of_type: str, args: list[str], flattened_args: list[str], conf_args: ConfigLoadArgs
    ) -> str | ConfigDefault | None:
        if of_type == "/":
            return os.sep
        if not of_type and args == [""]:
            return os.pathsep
        dispatch: dict[str, Callable[[], str | ConfigDefault | None]] = {
            "env": lambda: _replace_env(self.conf, args, conf_args),
            "tty": lambda: _replace_tty(args),
            "posargs": lambda: _replace_pos_args(self.conf, args, conf_args, program_first=self.program),
            "glob": lambda: _replace_glob(self.conf, args),
            "factor": lambda: _replace_factor(self.conf, args, conf_args),
        }
        if handler := dispatch.get(of_type):
            return handler()
        return self.reference(HostText.from_parts(flattened_args, separator=_ARG_DELIMITER), conf_args)

    def _nested(self, conf_args: ConfigLoadArgs) -> Self:
        nested: Final[Self] = type(self)(self.conf, self.reference, conf_args, self.depth + 1)
        nested.program = self.program
        nested.root = self.root
        return nested

    def _resolved(
        self, replace_value: str | ConfigDefault, value: MatchExpression, replaced: Sequence[Sequence[str]]
    ) -> str:
        if isinstance(replace_value, ConfigDefault):
            # A default holding the delimiter arrives as several arguments, yet it stands for one text.
            parts, texts = self._default_span(replace_value, value.expr, replaced)
            # set_env must split the assignment before expanding its value, just as for a direct assignment.
            if not self.recursive and any(isinstance(part, str) and "=" in part for part in parts):
                return "".join(self._literal_match(p) if isinstance(p, MatchExpression) else p for p in parts)
            self._flatten_arg(parts, texts)
            return replace_value.text
        return replace_value

    @staticmethod
    def _default_span(
        default: ConfigDefault, args: Sequence[MatchArg], replaced: Sequence[Sequence[str]]
    ) -> tuple[list[str | MatchExpression], list[str]]:
        start, offset = default.start, 0
        if default.start_is_offset:
            start, offset = 0, default.start
            while offset > (length := sum(map(len, replaced[start]))):
                offset -= length + len(_ARG_DELIMITER)
                start += 1
        parts: Final[list[str | MatchExpression]] = []
        texts: Final[list[str]] = []
        for at, (arg, arg_texts) in enumerate(
            zip(args[start : default.stop], replaced[start : default.stop], strict=True)
        ):
            if at:
                parts.append(_ARG_DELIMITER)
                texts.append(_ARG_DELIMITER)
            for part, text in zip(arg, arg_texts, strict=True):
                if offset and offset >= len(text):
                    offset -= len(text)
                    continue
                parts.append(part[offset:] if isinstance(part, str) else part)
                texts.append(text[offset:])
                offset = 0
        return parts, texts

    def _unresolved(self, value: MatchExpression, flattened_args: list[str]) -> str:
        self.conf.reject_package_discovery()
        # Preserve unmatched braces for factor expressions such as {py39,py38}-{,dep}.
        literal: Final[str] = f"{_REPLACE_START}{_ARG_DELIMITER.join(flattened_args)}{_REPLACE_END}"
        return HostText(literal) if value.host else literal

    def expand(self, value: str | MatchExpression) -> str:
        """Resolve the replacements of a value, up to the maximum depth.

        :param value: the value to expand

        :returns: the value with its replacements resolved

        """  # simplint: ignore[function-docstring] existing replacer docs
        if self.depth > MAX_REPLACE_DEPTH:
            self.root.depth_exhausted = True
        MatchRecursionError.check(self.depth, value)
        if isinstance(value, InstallPlaceholder):
            text, resolved = self._replace_match(MatchExpression([[value[1:-1]]]))
            return text if resolved else value
        return self.join_value(find_replace_expr(value))

    def join_value(self, value: MatchArg) -> str:
        """Join the parts of a matched value into one string.

        :param value: the matched value to join

        :returns: the joined string

        """  # simplint: ignore[function-docstring] existing replacer docs
        return self.join(value)

    def join(self, value: MatchArg) -> str:
        """Join the parts of a replaced value into one value.

        :param value: the parts to join

        :returns: the joined value

        """  # simplint: ignore[function-docstring] existing replacer docs
        return HostText.from_parts(self(value))


class MatchRecursionError(ValueError):
    """Could not stabilize on replacement value."""

    @staticmethod
    def check(
        depth: int,
        value: Any,
    ) -> None:
        """Raise an error when the replacement depth is beyond the maximum.

        :param depth: the current replacement depth
        :param value: the value being replaced

        :raises MatchRecursionError: when the depth is beyond the maximum

        """
        if depth > MAX_REPLACE_DEPTH:
            msg = f"Could not expand {value} after recursing {depth} frames"
            raise MatchRecursionError(msg)


def _replace_env(conf: Config | None, args: list[str], conf_args: ConfigLoadArgs) -> str | ConfigDefault:
    if not args or not args[0]:
        msg = "No variable name was supplied in {env} substitution"
        raise MatchError(msg)
    key = args[0]
    new_key = f"env:{key}"

    if conf is not None and conf_args.env_name is not None:  # on core no set env support # pragma: no branch
        if new_key not in conf_args.chain:  # check if set env
            if (value := _load_set_env(conf, conf_args.env_name, conf_args, key)) is not None:
                return value
        elif conf_args.chain[-1] != new_key:  # if there's a chain but only self-refers than use os.environ
            circular = ", ".join(i[4:] for i in conf_args.chain[conf_args.chain.index(new_key) :])
            msg = f"circular chain between set env {circular}"
            raise MatchRecursionError(msg)

    if key in os.environ:
        return _RawHostText(os.environ[key])  # a host variable has always been allowed to hold tokens of its own

    return ConfigDefault(text=HostText.from_parts(args[1:], separator=_ARG_DELIMITER), start=2)


def _load_set_env(conf: Config, env_name: str, conf_args: ConfigLoadArgs, key: str) -> str | None:
    conf_args.chain.append(f"env:{key}")
    env_conf = conf.get_env(env_name, package=None)
    try:
        set_env: SetEnv = env_conf.load("set_env", chain=conf_args.chain)
    except CircularChainError:
        if not (
            conf_args.chain[-1].endswith(".set_env") and any(i.endswith(".set_env") for i in conf_args.chain[:-1])
        ):  # pragma: no branch  # other outcome untested
            raise
        return None
    if conf_args.file_variable is not None:
        return conf_args.file_variable(set_env, key, conf_args)
    if key in set_env:
        # SetEnv caches the value for callers outside the glob.
        return set_env.load(key, conf_args.copy(glob_pattern=False) if conf_args.glob_pattern else conf_args)
    return None


class _RawHostText(HostText, RawText):
    # A host variable as read. Text joined from substituted parts keeps its host spans but is not raw: substituting it
    # again would evaluate the positional arguments and file names next to the host text.
    __slots__ = ()


def _replace_tty(args: list[str]) -> ConfigDefault:
    selected: Final[int] = 0 if sys.stdout.isatty() else 1
    return ConfigDefault(
        text=args[selected] if len(args) > selected else "",
        start=selected + 1,
        stop=selected + 2,
    )


def _replace_pos_args(
    conf: Config, args: list[str], conf_args: ConfigLoadArgs, *, program_first: bool
) -> str | ConfigDefault:
    if (pos_args := load_posargs(conf, conf_args, program_first=program_first)) is None:
        return ConfigDefault(text=HostText.from_parts(args, separator=_ARG_DELIMITER), start=1)
    if conf_args.posargs_target == "env_file" and len(pos_args) == 1:
        return pos_args[0]
    return quote_args(pos_args)


def load_posargs(conf: Config, conf_args: ConfigLoadArgs, *, program_first: bool) -> tuple[str, ...] | None:
    """Get the positional arguments, with paths relative to the change directory when the environment expects paths.

    :param conf: the global config
    :param conf_args: env args
    :param program_first: whether the program comes before the positional arguments

    :returns: the positional arguments, or ``None`` when none were given

    """
    to_path: Path | None = None
    if conf_args.env_name is not None:  # pragma: no branch  # other outcome untested
        env_conf = conf.get_env(conf_args.env_name, package=None)
        try:
            # other outcome untested
            if env_conf["args_are_paths"] and not any(  # pragma: no branch  # change_dir is set in most runs
                entry.endswith(".change_dir") for entry in conf_args.chain
            ):
                to_path = (
                    env_conf.get("change_dir", Path)
                    if conf_args.posargs_target == "command"
                    else conf.core.get("tox_root", Path)
                )
        except KeyError:
            pass
    return conf.pos_args(to_path, program_first=program_first)


def quote_args(args: Sequence[str]) -> str:
    # INI settings split lines before parsing quotes.
    """Quote the arguments so they can be split back into the same arguments.

    :param args: the arguments to quote

    :returns: the arguments as a single command line

    """
    normalized: Final[list[str]] = [" ".join(arg.splitlines()) for arg in args]
    if sys.platform != "win32":
        return shlex.join(normalized)
    # Windows command splitting keeps a lone backslash, so paths stay unquoted where a value is not split into a command
    return " ".join(arg if arg and not _QUOTE_ARGS_PATTERN.search(arg) else shlex.quote(arg) for arg in normalized)


def _replace_glob(conf: Config | None, args: list[str]) -> str | ConfigDefault:
    if not args or not args[0]:
        msg = "No pattern was supplied in glob substitution"
        raise MatchError(msg)
    # rejoin Windows drive letter that was split on colon (e.g. C:\path -> ["C", "\\path"])
    is_win_drive: Final[bool] = (
        sys.platform == "win32"
        and len(args[0]) == 1
        and args[0].isalpha()
        and len(args) > 1
        and args[1][:1] in {"\\", "/"}
    )
    if is_win_drive:
        pattern = f"{args[0]}:{args[1]}"
        default_args = args[2:]
    else:
        pattern = args[0]
        default_args = args[1:]
    if conf is not None and not Path(pattern).is_absolute():
        pattern = str(Path(glob.escape(str(conf.core["tox_root"]))) / pattern)
    if matches := sorted(glob.glob(pattern, recursive=True)):  # ruff:ignore[glob]  # matches user pattern
        return _GlobMatches(matches)
    return ConfigDefault(
        text=HostText.from_parts(default_args, separator=_ARG_DELIMITER), start=3 if is_win_drive else 2
    )


class _GlobMatches(str):  # ruff:ignore[subclass-builtin]  # retain match boundaries through substitution
    __slots__ = ("matches",)
    matches: tuple[str, ...]

    def __new__(cls, matches: Sequence[str]) -> Self:
        result = super().__new__(cls, " ".join(matches))
        result.matches = tuple(matches)
        return result


def _replace_factor(conf: Config, args: list[str], conf_args: ConfigLoadArgs) -> str | ConfigDefault:
    if not args or not args[0]:
        msg = "No label was supplied in {factor} substitution"
        raise MatchError(msg)
    label = args[0]
    default = HostText.from_parts(args[1:], separator=_ARG_DELIMITER) if len(args) > 1 else None
    group = conf.factor_labels(conf_args.env_name).get(label)
    if group is None or conf_args.env_name is None:
        return ConfigDefault(text=default or "", start=2)
    # Factor overrides can supply values absent from the configuration without renaming environments.
    if (override := os.environ.get(f"TOX_FACTOR_{label}")) is not None:
        return HostText(override, literal=True)
    if (value := group.env_values.get(conf_args.env_name)) is not None:
        return value
    # a value may itself contain dashes, so match it as a run of name segments; the longest wins, so a-b beats a
    padded = f"-{conf_args.env_name}-"
    if matched := max((value for value in group.values if f"-{value}-" in padded), key=len, default=None):
        return matched
    return ConfigDefault(text=default, start=2) if default is not None else group.default or ""


def replace_factor(conf: Config, args: list[str], conf_args: ConfigLoadArgs) -> str:
    """Replace a factor reference with the value of its factor label.

    :param conf: the global config
    :param args: the arguments of the reference, the label first and its default after
    :param conf_args: env args

    :returns: the value of the label for the environment, or its default

    :raises MatchError: when no factor label was supplied

    """
    value: Final[str | ConfigDefault] = _replace_factor(conf, args, conf_args)
    return value.text if isinstance(value, ConfigDefault) else value


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ConfigDefault:
    """A default value of a replacement, with the span of the text it stands for.

    :param text: the default text
    :param start: the argument index or text offset where the default starts
    :param stop: the argument index where the default ends, ``None`` when it is open ended
    :param start_is_offset: whether the start is an offset in the joined arguments

    """

    text: str
    start: int
    stop: int | None = None
    start_is_offset: bool = False

    @override
    def __str__(self) -> str:
        return self.text


_WITHIN_PROGRAM_PATTERN: Final[re.Pattern[str]] = re.compile(r"\S\s")

_ESCAPE_WITHIN_QUOTE_PATTERN: Final[re.Pattern[str]] = re.compile(r'\\(?!\#)|"')


class InstallHostText(HostText, InstallCommandText):
    """An encoded install template with spans that mark substituted dashes."""

    __slots__ = ()


class _CommandLinesReplacer(Replacer):
    def __init__(
        self,
        conf: Config,
        reference: ReplaceReference,
        conf_args: ConfigLoadArgs,
        depth: int = 0,
        *,
        single_command: bool = False,
    ) -> None:
        super().__init__(conf, reference, conf_args, depth)
        self.single_command = single_command
        self.install_template = (
            single_command and bool(conf_args.chain) and conf_args.chain[-1].endswith(".install_command")
        )

    @override
    def join_value(self, value: MatchArg) -> str:
        parts: Final[Sequence[str | _Replaced]] = _flatten_string_fragments(list(self._split_replaced(value)))
        return self._join_replaced(parts)

    def _split_replaced(self, value: MatchArg) -> Iterator[str | _Replaced]:
        program: Final[bool] = self.program
        preceding: Final[list[str]] = []
        try:
            for part in value:
                self.program = program and self._within_program("".join(preceding))
                replaced_parts = self._split_part(part)
                preceding.extend(map(str, replaced_parts))
                yield from replaced_parts
        finally:
            self.program = program

    def _within_program(self, text: str) -> bool:
        command: Final[str] = text if self.single_command else text.rpartition("\n")[2]
        return not _WITHIN_PROGRAM_PATTERN.search(command.lstrip().lstrip("-!"))

    def _split_part(self, part: str | MatchExpression) -> list[str | _Replaced]:
        if not isinstance(part, MatchExpression):
            return [part]
        if part.literal or self.root.depth_exhausted:
            return [self._literal_match(part)]
        args: Final[list[list[str | _Replaced]]] = [
            list(self._argument_replacer(part.expr, at)._split_replaced(arg))  # ruff: ignore[private-member-access]  # same class
            for at, arg in enumerate(part.expr)
        ]
        flattened_args: Final[list[str]] = [
            HostText.from_parts([piece.text if isinstance(piece, _Replaced) else piece for piece in arg])
            for arg in args
        ]
        conf_args: Final[ConfigLoadArgs] = self.conf_args.copy()
        replaced: Final[str | ConfigDefault | None] = self._resolve_replace(
            flattened_args[0], flattened_args[1:], flattened_args, conf_args
        )
        if isinstance(replaced, ConfigDefault):
            return self._default_parts(replaced, args, flattened_args)
        section_reference: Final[bool] = flattened_args[0].startswith("[")
        if (expanded := self._expand_raw(replaced, conf_args)) is not None:
            return [dataclasses.replace(expanded, section_reference=section_reference)]
        if replaced is not None:
            quoted_text: Final[str | None] = (
                " ".join(pos_args)
                if flattened_args[0] == "posargs"
                and (pos_args := load_posargs(self.conf, self.conf_args, program_first=self.program)) is not None
                else None
            )
            return [
                _Replaced(
                    text=replaced,
                    quoted_text=quoted_text,
                    data=flattened_args[0] in {"env", "posargs", "glob"} or isinstance(replaced, Arguments),
                    section_reference=section_reference,
                )
            ]
        if self.install_template and (literal := self._literal_match(part)) in InstallPlaceholder.VALUES:
            unresolved_parts: list[str | _Replaced] = [
                _Replaced(text=InstallPlaceholder(literal), quoted_text=None, data=False)
            ]
        else:
            unresolved_parts = [_REPLACE_START]
            for at, arg in enumerate(args):
                if at:
                    unresolved_parts.append(_ARG_DELIMITER)
                unresolved_parts.extend(arg)
            unresolved_parts.append(_REPLACE_END)
        return unresolved_parts

    def _default_parts(
        self, default: ConfigDefault, args: list[list[str | _Replaced]], flattened_args: list[str]
    ) -> list[str | _Replaced]:
        if default.start_is_offset:
            offset = default.start
            for index, text in enumerate(flattened_args):
                if offset <= len(text):
                    args = args[index:]
                    if offset:
                        prefix = _ARG_DELIMITER.join([*flattened_args[:index], text[:offset]])
                        args[0] = self._trim_default_arg(args[0], offset, quote=self._open_quote("", prefix))
                    break
                offset -= len(text) + len(_ARG_DELIMITER)
        else:
            args = args[default.start : default.stop]
        parts: list[str | _Replaced] = []
        for at, arg in enumerate(args):
            if at:
                parts.append(_ARG_DELIMITER)
            parts.extend(arg)
        return parts

    @staticmethod
    def _trim_default_arg(parts: list[str | _Replaced], offset: int, *, quote: str) -> list[str | _Replaced]:
        for index, part in enumerate(parts):
            if not offset:
                return parts[index:]
            text = str(part)
            if offset < len(text):
                if isinstance(part, _Replaced):
                    return [part.reference_default(offset, quote=quote), *parts[index + 1 :]]
                return [text[offset:], *parts[index + 1 :]]
            offset -= len(text)
        return []

    def _open_quote(self, quote: str, text: str) -> str:
        escaped = False
        for char in text:
            # shlex splits a single command as a whole, so there a quote stays open across a line break
            if char == "\n" and not self.single_command:
                quote, escaped = "", False
            elif escaped:
                escaped = False
            elif char == "\\" and quote != "'":
                escaped = True
            elif char == quote:
                quote = ""
            elif not quote and char in {"'", '"'}:
                quote = char
        return quote

    def _expand_raw(self, replaced: str | None, conf_args: ConfigLoadArgs) -> _Replaced | None:
        if not (
            self.recursive
            and isinstance(replaced, RawText)
            and any(isinstance(match, MatchExpression) and not match.literal for match in find_replace_expr(replaced))
        ):
            return None
        nested: Final[_CommandLinesReplacer] = self._nested(conf_args)
        nested.install_template = self.install_template and not isinstance(replaced, HostText)
        if nested.depth > MAX_REPLACE_DEPTH:
            self.root.depth_exhausted = True
        try:
            MatchRecursionError.check(nested.depth, replaced)
        except MatchRecursionError as error:
            _LOGGER.warning(str(error))
            return None
        nested_parts: Final[Sequence[str | _Replaced]] = _flatten_string_fragments(
            list(nested._split_replaced(find_replace_expr(replaced)))  # ruff:ignore[private-member-access]  # own class
        )
        join = nested._join_replaced  # ruff:ignore[private-member-access]  # same class
        return _Replaced(
            text=join(nested_parts), quoted_text=join(nested_parts, quoted=True), data=isinstance(replaced, HostText)
        )

    @override
    def _nested(self, conf_args: ConfigLoadArgs) -> Self:
        nested: Final[Self] = super()._nested(conf_args)
        nested.single_command = self.single_command
        return nested

    def _join_replaced(self, parts: Sequence[str | _Replaced], *, quoted: bool = False) -> str:
        if quoted:
            return HostText.from_parts([self._quoted_fragment(part) for part in parts])
        result: Final[list[str]] = []
        quote = ""
        for at, part in enumerate(parts):
            if isinstance(part, _Replaced):
                text = self._install_fragment(part, self._replaced_text(part, quote, parts, at))
                if quote:
                    result.append(part.dash_origin(_escape_within_quote(quote, text), quoted=True))
                    continue
                text = part.dash_origin(text)
            else:
                text = self._install_fragment(part, part)
            if not quote and text.startswith(("'", '"')) and self._escapes_next_char("".join(result)):
                result.append("\\")
            quote = self._open_quote(quote, text)
            result.append(text)
        joined = HostText.from_parts(result)
        if self.install_template and isinstance(joined, HostText):
            return InstallHostText(joined, spans=joined.spans)
        return InstallCommandText(joined) if self.install_template else joined

    def _quoted_fragment(self, part: str | _Replaced) -> str:
        if isinstance(part, str):
            return self._install_fragment(part, part)
        text = part.quoted_text if part.quoted_text is not None else part.text
        return part.dash_origin(self._install_fragment(part, text), quoted=True)

    def _install_fragment(self, part: str | _Replaced, text: str) -> str:
        if not self.install_template:
            return text
        if isinstance(part, _Replaced):
            if isinstance(part.text, InstallCommandText):
                return text
            if isinstance(part.text, InstallPlaceholder):
                return InstallCommandText.encode_fragment(part.text)
        return InstallCommandText.encode_fragment(text)

    def _replaced_text(self, part: _Replaced, quote: str, parts: Sequence[str | _Replaced], at: int) -> str:
        text = part.quoted_text if quote and part.quoted_text is not None else str(part)
        if not quote and isinstance(part.text, Arguments):
            text = "\n".join(quote_args([entry]) if entry else entry for entry in part.text.entries)
        elif not quote and isinstance(part.text, _GlobMatches):
            text = quote_args(part.text.matches)
        elif not quote and isinstance(part.text, RequirementLines):
            text = part.text.command_text
        if quote or self._shares_line(parts, at):
            text = " ".join(text.splitlines())
        return text

    def _shares_line(self, value: Sequence[str | _Replaced], at: int) -> bool:
        for part in reversed(value[:at]):
            if isinstance(part, _Replaced) or part.rpartition("\n")[2].strip():
                return True
            if "\n" in part:
                break
        # only the next part counts, so {[base]commands} {posargs} still expands to one command per referenced line
        after: Final[str | _Replaced] = value[at + 1] if at + 1 < len(value) else ""
        if isinstance(after, _Replaced):
            return True
        text: Final[str] = after.partition("\n")[0]
        if not text.strip():
            return False
        # {[base]commands} --flag expands the same way, while text that touches the reference belongs to its value
        replaced: Final[str | _Replaced] = value[at]
        section_reference: Final[bool] = isinstance(replaced, _Replaced) and replaced.section_reference
        return self.single_command or not section_reference or not text[0].isspace()

    @staticmethod
    def _escapes_next_char(text: str) -> bool:
        # Windows command splitting reads a lone backslash before a quote as its escape, so the one ending a value
        # such as {/} would turn the quote after it into text and split the quoted argument at its blanks.
        return sys.platform == "win32" and (len(text) - len(text.rstrip("\\"))) % 2 == 1


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Replaced:
    text: str
    quoted_text: str | None
    data: bool
    section_reference: bool = False

    @override
    def __str__(self) -> str:
        return self.text

    def dash_origin(self, text: str, *, quoted: bool = False) -> str:
        if self.data:
            return HostText.command_argument(text)
        source = self.quoted_text if quoted and self.quoted_text is not None else self.text
        if not isinstance(source, HostText):
            return text
        if source == text:
            return source
        # Quoting and folding whitespace can move dashes, but keep their order.
        before = (at for at, char in enumerate(source) if char == "-")
        after = (at for at, char in enumerate(text) if char == "-")
        spans = tuple((new, new + 1) for old, new in zip(before, after, strict=True) if source.is_host_at(old))
        return HostText(text, spans=spans) if spans else text

    def reference_default(self, offset: int, *, quote: str) -> _Replaced:
        if (quoted := self.quoted_text) is not None:
            # Shell quoting changes delimiter offsets while keeping their order.
            suffix = quoted.split(_ARG_DELIMITER, self.text.count(_ARG_DELIMITER, 0, offset))[-1]
            quoted = quoted.fragment(len(quoted) - len(suffix)) if isinstance(quoted, HostText) else suffix
        if isinstance(self.text, Arguments):
            text: str = self.text.after(offset)
        elif isinstance(self.text, HostText):
            text = HostText.from_parts([quote, self.text.fragment(offset)])
        else:
            text = quote + self.text[offset:]
        return _Replaced(text=text, quoted_text=quoted, data=self.data)


class Arguments(str):  # ruff:ignore[subclass-builtin]  # keep argument values distinct from command text
    """Text of replacement arguments, kept apart from the command text they are part of.

    :param entries: the arguments, joined by line breaks in the text
    :param is_path: whether the setting supplies a single filesystem path

    :var entries: the arguments, kept whole when one contains a line break
    :var is_path: whether to quote the value as a path in a requirement file include

    """

    __slots__ = ("entries", "is_path")
    entries: tuple[str, ...]
    is_path: bool

    def __new__(cls, entries: Sequence[str], *, is_path: bool = False) -> Self:
        """Join the arguments into one text.

        :param entries: the arguments
        :param is_path: whether the setting supplies a single filesystem path

        :returns: the text of the arguments

        """
        result: Final[Self] = super().__new__(cls, "\n".join(entries))
        result.entries = tuple(entries)
        result.is_path = is_path
        return result

    @property
    def entry_has_line_break(self) -> bool:
        """Whether one of the arguments contains a line break."""
        return any(entry != "".join(entry.splitlines()) for entry in self.entries)

    def after(self, offset: int) -> Arguments:
        """Drop the text before an offset, keeping the boundaries of the remaining arguments.

        :param offset: where the remaining text starts

        :returns: the remaining arguments

        """
        entries: Final[list[str]] = list(self.entries)
        while offset > len(entries[0]):
            offset -= len(entries.pop(0)) + 1
        entries[0] = entries[0][offset:]
        return Arguments(entries)


def _escape_within_quote(quote: str, text: str) -> str:
    if quote == "'":
        return text.replace("'", "'\"'\"'")
    # escaped comments are restored before command splitting
    return _ESCAPE_WITHIN_QUOTE_PATTERN.sub(r"\\\g<0>", text)


class RequirementLines(str):  # ruff:ignore[subclass-builtin]  # keep the command form through substitution
    """Text of requirement lines, kept with the form an unquoted reference in a command expands to.

    :var command_text: the lines as command text, where each requirement is one argument
    :var requirement_text: the lines for another requirement setting, with protected host values

    """

    __slots__ = ("command_text", "requirement_text")
    command_text: str
    requirement_text: str

    def __new__(cls, value: str, *, command_text: str, requirement_text: str) -> Self:
        result: Final[Self] = super().__new__(cls, value)
        result.command_text = command_text
        result.requirement_text = requirement_text
        return result


class _RequirementLinesReplacer(Replacer):
    def __init__(
        self,
        conf: Config,
        reference: ReplaceReference,
        conf_args: ConfigLoadArgs,
        depth: int = 0,
        *,
        callbacks: RequirementLineCallbacks,
    ) -> None:
        super().__init__(conf, reference, conf_args, depth)
        self._callbacks = callbacks

    @override
    def _resolve_replace(
        self, of_type: str, args: list[str], flattened_args: list[str], conf_args: ConfigLoadArgs
    ) -> str | ConfigDefault | None:
        value: Final[str | ConfigDefault | None] = super()._resolve_replace(of_type, args, flattened_args, conf_args)
        if conf_args.glob_pattern:
            return value
        if isinstance(value, RequirementLines):
            return value.requirement_text
        if isinstance(value, HostText):
            return value.protect(self._callbacks.protect_host_value)
        if isinstance(value, Arguments):
            return Arguments(
                [self._callbacks.protect_host_value(entry) for entry in value.entries], is_path=value.is_path
            )

        # A configured set_env value can mix pip syntax with literal host text.
        if isinstance(value, str) and not isinstance(value, RawText) and of_type != "env":
            return self._callbacks.protect_host_value(value)
        return value

    @override
    def join_value(self, value: MatchArg) -> str:
        parts = list(self(value))
        for at, part in enumerate(parts):
            if (
                isinstance(part, Arguments)
                and part.is_path
                and (match := _INCLUDE_PATH_START.fullmatch("".join(parts[:at]).rpartition("\n")[2]))
            ):
                if quote := match["quote"]:
                    parts[at] = _escape_within_quote(quote, part)
                elif sys.platform == "win32":  # pragma: win32 cover
                    parts[at] = shlex.quote(part) if _QUOTE_ARGS_PATTERN.search(part) else part
                else:
                    parts[at] = _PATH_ESCAPE.sub(r"\\\g<0>", part)
        return self._flatten_arg(value, parts)

    @override
    def _flatten_arg(self, value: MatchArg, replaced: Sequence[str]) -> str:
        baseline: Final[list[str]] = list(replaced)
        for at, part in enumerate(value):
            if not isinstance(part, MatchExpression):
                continue
            text = replaced[at]
            following = "".join(replaced[at + 1 :])
            if re.search(rf"\\(?={_REQUIREMENT_LINE_BREAKS})", text) or (
                text.endswith("\\") and (not following or re.match(_REQUIREMENT_LINE_BREAKS, following))
            ):
                msg = "a requirement substitution cannot end a line with a backslash"
                raise ValueError(msg)
            if ((shares_line := self._shares_line(value, at)) and text != "".join(text.splitlines())) or (
                isinstance(text, Arguments) and text.entry_has_line_break
            ):
                msg = "a substitution within a requirement cannot add a line break"
                raise ValueError(msg)
            if shares_line:
                baseline[at] = f"\x00{at}\x00"
        result: Final[str] = HostText.from_parts(replaced)
        if baseline != replaced:
            self._callbacks.validate_options("".join(baseline), result)
        return result

    @staticmethod
    def _shares_line(value: MatchArg, at: int) -> bool:
        for part in reversed(value[:at]):
            if isinstance(part, MatchExpression) or re.split(_REQUIREMENT_LINE_BREAKS, part)[-1].strip():
                return True
            if re.search(_REQUIREMENT_LINE_BREAKS, part):
                break
        for part in value[at + 1 :]:
            if isinstance(part, MatchExpression) or re.split(_REQUIREMENT_LINE_BREAKS, part)[0].strip():
                return True
            if re.search(_REQUIREMENT_LINE_BREAKS, part):
                break
        return False

    @override
    def _nested(self, conf_args: ConfigLoadArgs) -> Self:
        nested: Final[Self] = type(self)(
            self.conf, self.reference, conf_args, self.depth + 1, callbacks=self._callbacks
        )
        nested.root = self.root
        return nested


_INCLUDE_PATH_START: Final[re.Pattern[str]] = re.compile(
    r"""
    \s*                                        # optional indentation
    (?: -[rc] \s*                              # a short option can be joined to its path
      | --(?:requirement|constraint)(?:\s+|=)  # long options need a separator
    )
    (?P<quote>['"]?)                           # an authored quote around the path
    """,
    re.VERBOSE,
)
_PATH_ESCAPE: Final[re.Pattern[str]] = re.compile(r"""[\s\\'"]""")


class _RequirementOptionsValidator(Protocol):
    def __call__(self, source: str, expanded: str, /) -> None: ...


class _HostValueProtector(Protocol):
    def __call__(self, value: str, /) -> str: ...


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RequirementLineCallbacks:
    """Callbacks that validate the options of a requirement line and protect its host values.

    :param validate_options: the callback that validates the options of a requirement line
    :param protect_host_value: the callback that protects the text that came from the configuration

    """

    validate_options: _RequirementOptionsValidator
    protect_host_value: _HostValueProtector


class _EntriesReplacer(Replacer):
    def __init__(
        self,
        conf: Config,
        reference: ReplaceReference,
        conf_args: ConfigLoadArgs,
        depth: int = 0,
        *,
        separators: str = ",\n",
    ) -> None:
        super().__init__(conf, reference, conf_args, depth)
        self.separators = separators

    @override
    def __call__(self, value: MatchArg) -> Sequence[str]:
        return [text for text, _ in self._replace_parts(value)]

    def _replace_parts(self, value: MatchArg) -> list[tuple[str, bool]]:
        # a loop, not a comprehension: on Python 3.11 each comprehension adds a frame to every nesting level
        replaced: Final[list[tuple[str, bool]]] = []
        for part in value:
            if not isinstance(part, MatchExpression):
                replaced.append((part, False))
            elif self.root.depth_exhausted:
                replaced.append((self._literal_match(part), False))
            else:
                replaced.append(self._replace_match(part))
        self._check_separators(value, replaced)
        return replaced

    @override
    def _replace_match(self, value: MatchExpression) -> tuple[str, bool]:
        args: Final[list[list[tuple[str, bool]]]] = []
        for at, arg in enumerate(value.expr):
            args.append(
                self._argument_replacer(value.expr, at)._replace_parts(arg)  # ruff: ignore[private-member-access]  # same class
            )
        flattened_args: Final[list[str]] = [HostText.from_parts([part for part, _ in arg]) for arg in args]
        # calls _replace_args directly: on Python 3.11 every extra frame per nesting level counts against the limit
        if (replace_value := self._replace_args(flattened_args)) is not None:
            return self._resolved(replace_value, value, [[text for text, _ in arg] for arg in args]), True
        # Braces that stay text are part of an entry, and so is what is substituted between them.
        parts: Final[list[str | MatchExpression]] = [_REPLACE_START]
        replaced: Final[list[tuple[str, bool]]] = [(_REPLACE_START, False)]
        for at, (arg, arg_replaced) in enumerate(zip(value.expr, args, strict=True)):
            delimiter = _ARG_DELIMITER if at + 1 < len(args) else _REPLACE_END
            parts.extend((*arg, delimiter))
            replaced.extend((*arg_replaced, (delimiter, False)))
        self._check_separators(parts, replaced)
        return self._unresolved(value, flattened_args), False

    def _check_separators(self, value: MatchArg, replaced: Sequence[tuple[str, bool]]) -> None:
        inline: Final[list[tuple[int, int]]] = []
        end = 0
        for at, (text, resolved) in enumerate(replaced):
            start, end = end, end + len(text)
            if not resolved:
                continue
            if self._shares_entry(value, at, self.separators):
                separators = self.separators
                if _REPLACE_START in separators:
                    inline.append((start, end))
            else:
                # A reference or fallback can supply a whole entry with a substitution inside it.
                if _REPLACE_START in self.separators and isinstance(text, HostText):
                    inline.extend(
                        (start + left, start + right)
                        for left, right in text.spans
                        if self._shares_entry((text[:left], "", text[right:]), 1, self.separators)
                    )
                if not self._within_group(value, at):
                    continue
                separators = self.separators.replace(",", "")  # a whole member of a group may add members to it
            if any(char in text for char in separators):
                msg = "a substitution within an entry cannot add an entry separator"
                raise ValueError(msg)
        if inline:
            from .ini.factor import check_range_substitutions  # ruff:ignore[import-outside-top-level]  # import cycle

            check_range_substitutions("".join(text for text, _ in replaced), inline)

    def _shares_entry(self, value: MatchArg, at: int, separators: str) -> bool:
        return self._has_text(reversed(value[:at]), -1, separators) or self._has_text(value[at + 1 :], 0, separators)

    @staticmethod
    def _has_text(parts: Iterable[str | MatchExpression], side: int, separators: str) -> bool:
        for part in parts:
            if isinstance(part, MatchExpression):
                return True
            text = re.split(f"[{separators}]", part)[side]
            if text.strip():
                return True
            if text != part:
                return False
        return False

    def _within_group(self, value: MatchArg, at: int) -> bool:
        # Only where braces separate entries, in an environment list, does an open brace start a group of an entry.
        if _REPLACE_START not in self.separators:
            return False
        line: Final[str] = "".join(part for part in value[:at] if isinstance(part, str)).rpartition("\n")[2]
        return line.count(_REPLACE_START) > line.count(_REPLACE_END)

    @override
    def _flatten_arg(self, value: MatchArg, replaced: Sequence[str]) -> str:
        # An expression left unresolved keeps its literal text, so only a changed text counts as substituted.
        self._check_separators(
            value,
            [
                (text, isinstance(part, MatchExpression) and text != self._literal_match(part))
                for part, text in zip(value, replaced, strict=True)
            ],
        )
        return super()._flatten_arg(value, replaced)

    @override
    def join_value(self, value: MatchArg) -> str:
        if self.separators == ",\n" and any("\n" in part for part in value if isinstance(part, str)):
            self.separators = "\n"  # A comma is data when the author chose line-separated entries.
        parts = self(value)
        joined = HostText.from_parts(parts)
        if self.separators != ",\n" or "\n" not in joined:
            return joined
        # A multiline entry keeps its own commas. Its line breaks must not hide commas in the surrounding list.
        normalized = "".join(part if "\n" in part else part.replace(",", "\n") for part in parts)
        if isinstance(joined, HostText):
            return HostText(normalized, spans=joined.spans, literal_spans=joined.literal_spans)
        return normalized

    @override
    def _nested(self, conf_args: ConfigLoadArgs) -> Self:
        nested: Final[Self] = super()._nested(conf_args)
        nested.separators = self.separators
        return nested


class _MappingReplacer(_EntriesReplacer):
    @override
    def join_value(self, value: MatchArg) -> str:
        replaced = self._replace_parts(value)
        for at, (part, (text, resolved)) in enumerate(zip(value, replaced, strict=True)):
            if not isinstance(part, MatchExpression) or (not resolved and text == self._literal_match(part)):
                continue
            if "\n" in text and self._shares_entry(value, at, "\n"):
                msg = "a substitution within an entry cannot add an entry separator"
                raise ValueError(msg)
            if (
                "=" in text
                and not self._has_assignment(reversed(value[:at]), -1)
                and self._has_assignment(value[at + 1 :], 0)
            ):
                msg = "a substitution in a dictionary key cannot add an equals sign"
                raise ValueError(msg)
        return HostText.from_parts([text for text, _ in replaced])

    @staticmethod
    def _has_assignment(parts: Iterable[str | MatchExpression], side: int) -> bool:
        for part in parts:
            if isinstance(part, str):
                if "=" in part.split("\n")[side]:
                    return True
                if "\n" in part:
                    break
        return False


_QUOTE_ARGS_PATTERN: Final[re.Pattern[str]] = re.compile(r"[\s'\"]|\\\\")


def replace_env(conf: Config | None, args: list[str], conf_args: ConfigLoadArgs) -> str:
    """Replace an environment variable reference with its value.

    :param conf: the global config, ``None`` when unknown
    :param args: the arguments of the reference, the variable name first and its default after
    :param conf_args: env args

    :returns: the value of the variable, or its default

    """
    value: Final[str | ConfigDefault] = _replace_env(conf, args, conf_args)
    # Keep host-value provenance for inline requirement parsing.
    return value if isinstance(value, str) else str(value)


__all__ = [
    "MAX_REPLACE_DEPTH",
    "Arguments",
    "ConfigDefault",
    "HostText",
    "InstallHostText",
    "LoadedText",
    "MatchArg",
    "MatchError",
    "MatchExpression",
    "MatchRecursionError",
    "RawText",
    "ReplaceReference",
    "RequirementLineCallbacks",
    "RequirementLines",
    "find_replace_expr",
    "load_posargs",
    "quote_args",
    "replace",
    "replace_command_lines",
    "replace_entries",
    "replace_env",
    "replace_factor",
    "replace_for",
    "replace_once",
    "replace_program",
    "replace_requirement_lines",
]
