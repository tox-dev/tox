from __future__ import annotations

__lazy_modules__ = [
    "bisect",
    "contextlib",
    "itertools",
    "operator",
    "packaging.markers",
    "pathlib",
    "tox.report",
    "tox.tox_env.errors",
    f"{__spec__.parent}.loader.api",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.set_env_line",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import operator
import re
from bisect import bisect_right
from contextlib import suppress
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, NotRequired, Protocol, TypedDict, final

from packaging.markers import InvalidMarker, Marker

from tox.report import HandledError
from tox.tox_env.errors import Fail

from .loader.api import ConfigLoadArgs
from .loader.replacer import HostText, LoadedText, MatchError, MatchExpression, find_replace_expr
from .set_env_line import format_line, split_line, split_value_marker

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from typing import Final, Literal, Self


class Replacer(Protocol):  # simplint: ignore[missing-from-all]  # direct import API
    """Expand the replacements in the value of an environment variable."""

    def __call__(self, value: str | MatchExpression, args: ConfigLoadArgs, /, *, recursive: bool = ...) -> str: ...


# a TOML table such as ``{ replace = "env" }`` arrives parsed and resolves when its key is read
SetEnvValue = str | MatchExpression
"""The value of a single ``set_env`` entry, plain text or a replacement expression."""


class SetEnvEntry(TypedDict):
    """A single ``set_env`` value in structured (TOML) form.

    :var value: the value, a string or a ``replace`` table, the marker applies to
    :var marker: the environment marker that decides whether the value applies

    """

    value: SetEnvValue
    marker: NotRequired[str]


@dataclass(frozen=True)
@final
class SetEnvReference:
    """Keep overrides pending until the consuming environment has registered its keys.

    :param config: the ``set_env`` the value is written to
    :param args: the load arguments the value is resolved with
    :param shape: the form the value was written in, a string, a table or an array

    """

    config: SetEnv
    args: ConfigLoadArgs
    shape: Literal["string", "table", "array"]


SetEnvRaw = (
    str
    | dict[str, SetEnvValue | SetEnvEntry]
    | SetEnvReference
    | list[dict[str, SetEnvValue | SetEnvEntry] | SetEnvReference]
)
"""The forms the ``set_env`` setting can take in the configuration, before it is loaded."""

_EXTRACT_KEY_VALUE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^export[ \t]+")
_LINE_END_PATTERN: Final[re.Pattern[str]] = re.compile(r"\r\n|[\r\n]")


class SetEnv:
    """The environment variables of a tox environment, as set by its ``set_env`` setting.

    :param raw: the value of the ``set_env`` setting
    :param name: the name of the setting the value comes from
    :param env_name: the name of the environment the setting belongs to, ``None`` when unknown
    :param root: the root directory of the project
    :param substituted: whether the value is text produced by a substitution

    :var changed: whether a variable was set or removed after the setting was loaded
    :var shape: the form the setting was written in, a string, a table or an array

    """

    def __init__(
        self, raw: SetEnvRaw, name: str, env_name: str | None, root: Path, *, substituted: bool = False
    ) -> None:
        self.changed = False
        self.shape: Final[Literal["string", "table", "array"]] = (
            raw.shape
            if isinstance(raw, SetEnvReference)
            else "array"
            if isinstance(raw, list)
            else "table"
            if isinstance(raw, dict)
            else "string"
        )
        self._materialized: dict[str, str] = {}  # env vars we already loaded
        self._raw: dict[str, SetEnvValue] = {}  # could still need replacement
        self._exported: dict[str, Callable[[], str]] = {}  # tox's own values, read from settings on first use
        self._defined_keys: dict[str, int] = {}  # number of files before each key's last explicit assignment
        self._markers: dict[str, Marker] = {}  # PEP-496 markers for conditional env vars
        self._pending = _Pending()
        self._expansion_cache: dict[str, str] | None = None
        self._replacer: Replacer = self._keep_text
        self._origin = _Origin(name, env_name, root)
        self._args = ConfigLoadArgs([], name, env_name)
        if isinstance(raw, list):
            self._parse_list(raw)
        elif isinstance(raw, SetEnvReference):
            self._pending.references = [raw]
            self._parse_dict(raw.config.raw(raw.args, resolve=False).items())
        elif isinstance(raw, dict):
            self._parse_dict(raw.items())
        else:
            self._parse_str(raw, substituted=substituted)

    @staticmethod
    def _keep_text(  # interface signature
        value: SetEnvValue,
        _args: ConfigLoadArgs,
        /,
        *,
        recursive: bool = True,  # ruff:ignore[unused-static-method-parameter]  # interface signature
    ) -> str:
        if isinstance(value, str):  # without a loader there is nothing to substitute
            return value
        msg = f"set_env value {value!r} needs a configuration loader to resolve"
        raise TypeError(msg)

    def _parse_list(self, raw: list[dict[str, SetEnvValue | SetEnvEntry] | SetEnvReference]) -> None:
        entries = (
            entry.config.raw(entry.args, resolve=False) if isinstance(entry, SetEnvReference) else entry
            for entry in raw
        )
        if any(isinstance(entry, SetEnvReference) for entry in raw):
            self._pending.references = raw.copy()
            self._parse_dict(
                (key, value)
                for entry in entries
                for key, value in entry.items()
                if key != "file" or not isinstance(value, SetEnvValue)
            )
        else:
            # Merging tables first would discard repeated file entries.
            self._parse_dict(chain.from_iterable(entry.items() for entry in entries))

    def _parse_dict(self, raw: Iterable[tuple[str, SetEnvValue | SetEnvEntry]]) -> None:
        for key, value in raw:
            if not isinstance(value, SetEnvValue):
                if "value" in value:
                    self._define(key, value["value"], value.get("marker"))
            elif key == "file":
                self._pending.env_files.append(value)
            else:
                self._define(key, value, None)

    def _define(self, key: str, value: SetEnvValue, marker: str | None) -> None:
        if not key:  # an empty name cannot be passed to a child process
            msg = "invalid set_env entry with an empty name"
            raise ValueError(msg)
        self._raw[key] = value
        self._defined_keys[key] = len(self._pending.env_files)
        if marker:
            try:
                self._markers[key] = Marker(marker)
            except InvalidMarker as exception:
                msg = f"invalid marker for set_env key {key!r}: {exception}"
                if self.shape == "string":
                    msg = f"{msg}\nescape a literal ';' in the value as '\\;'"
                raise ValueError(msg) from exception
        else:  # an unconditional redefinition drops the marker an earlier entry set, as the INI form does
            self._markers.pop(key, None)

    def _parse_str(self, raw: str, *, substituted: bool) -> None:
        for line in self._split_lines(raw):
            if not line.strip():
                continue
            if self._is_file_line(line):
                self._pending.env_files.append(self._parse_file_line(line))
            elif (entry := self._parse_line(line, substituted=substituted)) is not None:
                key, value, marker = entry
                self._define(key, value, marker)

    @staticmethod
    def _split_lines(raw: str) -> Iterator[str]:
        # only LF, CRLF and CR end a line, as in an environment file, so text written out from loaded values that hold
        # another line separator, such as U+2028, does not turn into extra variables when it is parsed again
        bounds: Final[list[int]] = [
            0,
            *chain.from_iterable(match.span() for match in _LINE_END_PATTERN.finditer(raw)),
            len(raw),
        ]
        for start, end in zip(bounds[::2], bounds[1::2], strict=True):
            yield raw.fragment(start, end) if isinstance(raw, HostText) else raw[start:end]

    @staticmethod
    def _is_file_line(line: str) -> bool:
        return line.startswith("file|")

    @staticmethod
    def _parse_file_line(line: str) -> str:
        return line[len("file|") :]

    def _parse_line(self, line: str, *, substituted: bool) -> _Assignment | None:
        """Split a ``KEY=VALUE`` line, or return ``None`` once it is queued to be split after substitution.

        :param line: the line to split
        :param substituted: whether the line is text produced by a substitution

        :returns: the key, value and marker, or ``None`` when the line is deferred

        """
        try:
            key, value, marker = split_line(line)
            # in substituted text a brace that opens no expression is part of the key, as before
            if "{" in key and (
                not substituted or any(isinstance(expr, MatchExpression) for expr in find_replace_expr(line))
            ):
                msg = "invalid key in set_env, unexpected opening brace"
                raise ValueError(msg)  # ruff:ignore[raise-within-try]  # maps error in try
        except ValueError:
            if any(isinstance(expr, MatchExpression) for expr in find_replace_expr(line)):
                self._pending.lines.append((line, len(self._pending.env_files)))
                return None
            raise
        return _Assignment(key, value, marker)

    def __contains__(self, item: object) -> bool:
        return isinstance(item, str) and item in iter(self)

    def __iter__(self) -> Iterator[str]:
        self._resolve_replacements()
        # start with the materialized ones, maybe we don't need to materialize the raw ones
        for key in self._materialized:
            if self._marker_matches(key):
                yield key
        yield from [key for key in self._exported if key not in self._materialized]
        # Loading one value can materialize a later key before the iterator reaches it.
        yield from [key for key in self._raw if key not in self._materialized and self._marker_matches(key)]

    def _resolve_replacements(self, args: ConfigLoadArgs | None = None) -> None:
        if self._expansion_cache is not None or not (
            self._pending.env_files or self._pending.lines or self._pending.overrides or self._pending.references
        ):
            # A lookup made while expanding sees only the keys registered so far.
            return
        args = self._args.copy() if args is None else args
        self._expansion_cache = {}
        try:
            self._resolve_lines((), args)
            entries: dict[str, tuple[SetEnvValue, Marker | None]] = {}
            # File selectors must see later direct assignments while earlier scopes resolve.
            protected_keys: list[set[str]] = []
            protected = self._pending.override_keys.copy()
            for entry in reversed(self._pending.references):
                protected_keys.append(protected.copy())
                direct = entry.config.raw(entry.args, resolve=False) if isinstance(entry, SetEnvReference) else entry
                protected.update(
                    key for key, value in direct.items() if key != "file" or not isinstance(value, SetEnvValue)
                )
            for entry, protected in zip(self._pending.references, reversed(protected_keys), strict=True):
                if isinstance(entry, SetEnvReference):
                    values = entry.config.raw(entry.args)
                else:
                    block = SetEnv(entry, *self._origin)
                    block.use_replacer(self._replacer, args)
                    values = block.raw(args)
                resolved = {
                    key: value
                    for key, value in self._with_markers(values).items()
                    if key not in self._pending.override_keys
                }
                entries.update(resolved)
                self._merge_entries({key: value for key, value in resolved.items() if key not in protected})
            for block, protected in self._pending.overrides:
                resolved = {
                    key: value for key, value in self._with_markers(block.raw(args)).items() if key not in protected
                }
                entries.update(resolved)
                self._merge_entries(resolved)
        finally:
            self._expansion_cache = None
        self._pending.lines.clear()
        self._pending.overrides.clear()
        self._pending.references.clear()
        self._merge_entries(entries)
        self.changed = True  # loading while iterating can cause these values to be missed

    def _resolve_lines(self, parents: tuple[str, ...], args: ConfigLoadArgs) -> None:
        file_positions = self._resolve_files(parents, args)
        for line, files_before in self._pending.lines:
            self._merge_entries({
                key: entry
                for key, entry in self._expand(line, parents, args, requested=None).items()
                if key not in self._defined_keys and file_positions.get(key, -1) < files_before
            })

    def _resolve_files(self, parents: tuple[str, ...], args: ConfigLoadArgs) -> dict[str, int]:
        file_positions: dict[str, int] = {}
        for position, filename in enumerate(self._pending.env_files):
            file_args = args.copy()
            file_args.posargs_target = "env_file"
            preceding = bisect_right(self._pending.lines, position, key=operator.itemgetter(1))
            file_args.file_variable = self._file_variable_lookup(
                _FileScope(preceding, file_positions, parents, args.file_variable)
            )
            for key, value in self._stream_env_file(filename, file_args):
                if (
                    self._defined_keys.get(key, 0) <= position
                    and key not in self._pending.override_keys
                    and key not in self._exported
                ):
                    file_positions[key] = position
                    self._raw[key] = value
                    self._materialized.pop(key, None)
                    self._markers.pop(key, None)
            if self._expansion_cache is not None:
                self._expansion_cache.clear()
        self._pending.env_files.clear()
        return file_positions

    def _file_variable_lookup(self, scope: _FileScope) -> Callable[[SetEnv, str, ConfigLoadArgs], str | None]:
        def lookup(consumer: SetEnv, key: str, args: ConfigLoadArgs) -> str | None:
            if (
                key not in consumer._exported
                and key not in consumer._defined_keys
                and (entry := self._file_variable(key, scope, args)) is not None
            ):
                value, marker = entry
                return self._replacer(value, args) if marker is None or marker.evaluate() else None
            if scope.outer is not None:
                return scope.outer(consumer, key, args)
            return consumer.load(key, args) if key in consumer else None

        return lookup

    def _file_variable(
        self, key: str, scope: _FileScope, args: ConfigLoadArgs
    ) -> tuple[SetEnvValue, Marker | None] | None:
        if key not in self._defined_keys:
            for index in reversed(range(scope.line_count)):
                line, files_before = self._pending.lines[index]
                if files_before <= scope.file_positions.get(key, -1):
                    break
                nested = args.copy()
                nested.file_variable = self._file_variable_lookup(scope._replace(line_count=index))
                if (entry := self._expand(line, scope.parents, nested, requested=key).get(key)) is not None:
                    return entry
        return (self._raw[key], self._markers.get(key)) if key in self._raw else None

    def _stream_env_file(self, filename: SetEnvValue, args: ConfigLoadArgs) -> Iterator[tuple[str, str]]:
        # Our rules in the documentation, some upstream environment file rules (we follow mostly the docker one):
        # - https://www.npmjs.com/package/dotenv#rules
        # - https://docs.docker.com/compose/env-file/
        env_file = Path(self._replacer(filename, args))
        env_file = env_file if env_file.is_absolute() else self._origin.root / env_file
        if not env_file.is_file():
            msg = f"{env_file} {'is not a file' if env_file.exists() else 'does not exist'} for set_env"
            raise Fail(msg)
        try:
            content = env_file.read_text(encoding="utf-8-sig")  # editors on Windows may prepend a BOM
        except (OSError, UnicodeDecodeError) as exception:
            msg = f"{env_file} cannot be read for set_env: {exception}"
            raise Fail(msg) from exception
        for line_number, line in enumerate(content.split("\n"), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            yield self._extract_key_value(stripped, env_file, line_number)

    @staticmethod
    def _extract_key_value(line: str, env_file: Path, line_number: int) -> tuple[str, str]:
        key, sep, value = line.partition("=")
        if "\x00" in line:
            msg = f"invalid line in set_env at {env_file}:{line_number}: NUL character"
            raise Fail(msg)
        key = _EXTRACT_KEY_VALUE_PATTERN.sub("", key.strip())
        # an empty name cannot be passed to a child process; do not echo the line, it may hold part of a secret value
        if not sep or not key:
            msg = f"invalid line {line_number} in {env_file} for set_env, expected KEY=VALUE"
            raise Fail(msg)
        # Unlike inline set_env, environment files keep semicolons in values.
        return key, value.strip()

    def _expand(
        self, line: str, parents: tuple[str, ...], args: ConfigLoadArgs, *, requested: str | None
    ) -> dict[str, tuple[SetEnvValue, Marker | None]]:
        key, separator, rest = self._partition_key(line)
        # An interpolated key can need the unread file. Its name is not yet available to select that file.
        if requested is not None and (separator or not line.startswith("{[")):
            return {}
        if line in parents:
            msg = f"circular set_env reference {' -> '.join((*parents, line))}"
            raise HandledError(msg)
        if separator:
            key = key.strip()
            expanded_key = self._replacer(key, args)
            if (
                not expanded_key.strip()
                or "=" in expanded_key
                or any(char in expanded_key for char in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
            ):
                msg = f"invalid set_env key {key!r} after substitution"
                raise ValueError(msg)
            value, marker = split_value_marker(rest.strip())
            return {expanded_key.strip(): (value, Marker(marker) if marker else None)}
        if isinstance(text := self._replacer(line, args, recursive=False), SetEnvLines):
            # parsing the lines again would split a value at a line break and strip its surrounding spaces
            return self._with_markers(text.entries)
        # paste the text as written and parse it like lines written in place, so its values resolve only when read
        if text == line:  # nothing left to substitute, keep it as text
            key, value, marker = split_line(line)
            return {key: (value, Marker(marker) if marker else None)}
        block = SetEnv(text, *self._origin, substituted=True)
        block.use_replacer(self._replacer, args)
        return block._included_entries((*parents, line), args, requested)

    @staticmethod
    def _partition_key(line: str) -> tuple[str, str, str]:
        with suppress(MatchError):
            _, end = MatchExpression.parse_and_split_to_terminator(line, terminator="=")
            return line[: end - 1], "=", line[end:]
        return line, "", ""

    @staticmethod
    def _with_markers(entries: Mapping[str, SetEnvEntry]) -> dict[str, tuple[SetEnvValue, Marker | None]]:
        return {
            key: (entry["value"], Marker(marker) if (marker := entry.get("marker")) else None)
            for key, entry in entries.items()
        }

    def _merge_entries(self, entries: Mapping[str, tuple[SetEnvValue, Marker | None]]) -> None:
        sub_raw: dict[str, SetEnvValue] = {}
        for key, (value, marker) in entries.items():
            if key not in self._exported:
                sub_raw[key] = value
                if marker is None:
                    self._markers.pop(key, None)
                else:
                    self._markers[key] = marker
        self._materialized = {k: v for k, v in self._materialized.items() if k not in sub_raw}
        self._raw.update(sub_raw)
        if self._expansion_cache is not None:
            self._expansion_cache.clear()

    def _marker_matches(self, key: str) -> bool:
        if key not in self._markers:
            return True
        return self._markers[key].evaluate()

    def _included_entries(
        self, parents: tuple[str, ...], args: ConfigLoadArgs, requested: str | None
    ) -> dict[str, tuple[SetEnvValue, Marker | None]]:
        if requested is not None:
            files = self._resolve_files(parents, args)
            scope = _FileScope(len(self._pending.lines), files, parents, args.file_variable)
            entry = self._file_variable(requested, scope, args)
            return {} if entry is None else {requested: entry}
        self._resolve_lines(parents, args)
        return {key: (value, self._markers.get(key)) for key, value in self._raw.items()}

    def use_replacer(self, value: Replacer, args: ConfigLoadArgs) -> None:
        """Use a replacer to expand the values of the environment variables.

        :param value: the replacer to use
        :param args: the args of the configuration load

        """
        self._replacer, self._args = value, args.copy()

    def load(self, item: str, args: ConfigLoadArgs | None = None) -> str:
        """Get the value of an environment variable.

        :param item: the name of the environment variable
        :param args: the args of the configuration load, a new set is created when ``None``

        :returns: the value of the environment variable

        """
        self._resolve_replacements()
        # Dependencies resolve positional paths from the project root even when a command read this variable first.
        cache = self._materialized
        if args is not None and args.deps_env is not None and item in self._raw:
            cache = args.deps_env
        if item in cache:
            return cache[item]
        if self._expansion_cache is not None and item in self._expansion_cache:
            return self._expansion_cache[item]
        if item in self._exported:
            result = self._exported[item]()
        else:
            raw = self._raw[item]
            args = ConfigLoadArgs([], self._origin.name, self._origin.env_name) if args is None else args
            if args.chain[-1:] != [f"env:{item}"]:  # an {env:...} lookup already recorded the key it resolves
                args.chain.append(f"env:{item}")
            result = self._replacer(raw, args)
        if self._expansion_cache is not None:  # a later include can still change a variable this value depends on
            self._expansion_cache[item] = result
        else:
            cache[item] = result
        return result

    def lines(self) -> SetEnvLines:
        """Get the environment variables as ``KEY=VALUE`` lines, in the form they are written in the configuration.

        :returns: the lines, separated by newlines, holding the entries they were written from

        """
        return SetEnvLines(self.raw(self._args.copy()))

    def raw(self, args: ConfigLoadArgs, *, resolve: bool = True) -> dict[str, SetEnvEntry]:
        """Preserve lazy values and markers when another section includes this configuration.

        :param args: the load arguments the values are resolved with
        :param resolve: whether pending replacements are resolved first

        :returns: the entries keyed by name, each holding its value and optional marker

        """
        if resolve:
            self._resolve_replacements(args)
        result: dict[str, SetEnvEntry] = {}
        for key, value in {**self._materialized, **self._raw}.items():
            result[key] = {"value": value}
            if marker := self._markers.get(key):
                result[key]["marker"] = str(marker)
        return result

    def export(self, values: Mapping[str, Callable[[], str]]) -> None:
        """Set tox's own variables over the configured ones, resolved on first read.

        They come from settings that may read ``set_env`` through ``{env:...}``, so reading them here would recurse.

        :param values: the tox variables to export, each mapped to a callable producing its value

        """
        for key, value in values.items():
            self._raw.pop(key, None)
            self._materialized.pop(key, None)
            self._markers.pop(key, None)
            self._exported[key] = value
        self.changed = True

    def extend(self, other: SetEnv) -> None:
        """Appended blocks override base keys; explicit keys in the same override win.

        :param other: the configuration whose blocks are appended to this one

        """
        for _, protected in self._pending.overrides:
            protected.update(other._raw)
        self._pending.override_keys.update(other._raw)
        for key, value in other._raw.items():
            self._materialized.pop(key, None)
            self._raw[key] = value
            self._defined_keys[key] = len(self._pending.env_files)
            if key in other._markers:
                self._markers[key] = other._markers[key]
            else:
                self._markers.pop(key, None)
        if other._pending.env_files or other._pending.lines or other._pending.references:
            self._pending.overrides.append((other, set()))
        self.changed = True

    def update(self, param: Mapping[str, str] | SetEnv, *, override: bool = True) -> None:
        """Set environment variables from a mapping.

        :param param: the variables to set, another set env is read through its loader
        :param override: whether to replace the variables that are already set explicitly

        """
        for key in param:
            # do not override something already set explicitly
            if override or (key not in self._raw and key not in self._materialized):
                self._materialized[key] = param.load(key) if isinstance(param, SetEnv) else param[key]
                self._raw.pop(key, None)
                self._markers.pop(key, None)
                self.changed = True


class _Pending:
    __slots__ = ("env_files", "lines", "override_keys", "overrides", "references")

    # What `set_env` reads only once a value is asked for, and the keys the overrides set, which stay protected.
    def __init__(self) -> None:
        self.env_files: list[SetEnvValue] = []
        self.lines: list[tuple[str, int]] = []  # deferred lines and the number of file entries before each
        self.overrides: list[tuple[SetEnv, set[str]]] = []
        self.override_keys: set[str] = set()
        self.references: list[dict[str, SetEnvValue | SetEnvEntry] | SetEnvReference] = []


class _Origin(NamedTuple):
    name: str
    env_name: str | None
    root: Path


class _Assignment(NamedTuple):
    key: str
    value: str
    marker: str


class _FileScope(NamedTuple):
    line_count: int
    file_positions: dict[str, int]
    parents: tuple[str, ...]
    outer: Callable[[SetEnv, str, ConfigLoadArgs], str | None] | None


class SetEnvLines(LoadedText):
    """The ``KEY=VALUE`` lines of a loaded ``set_env``, with the entries they were written from.

    :param entries: the entries keyed by name, each holding its value and optional marker

    :var entries: the entries, kept whole when a value contains a line separator

    """

    __slots__ = ("entries",)
    entries: dict[str, SetEnvEntry]

    def __new__(cls, entries: dict[str, SetEnvEntry]) -> Self:
        """Write the entries as lines.

        :param entries: the entries keyed by name, each holding its value and optional marker

        :returns: the lines, separated by newlines

        """
        result: Final[Self] = super().__new__(
            cls,
            "\n".join(format_line(name, str(entry["value"]), entry.get("marker")) for name, entry in entries.items()),
        )
        result.entries = entries
        return result


__all__ = [
    "SetEnv",
    "SetEnvEntry",
    "SetEnvLines",
    "SetEnvRaw",
    "SetEnvReference",
    "SetEnvValue",
]
