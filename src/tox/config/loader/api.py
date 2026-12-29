from __future__ import annotations

__lazy_modules__ = [
    "argparse",
    "functools",
    "inspect",
    "tox.config.types",
    "tox.report",
    "tox.tox_env.errors",
    "tox.tox_env.python.pip.req_file",
    "tox.util.redact",
]

import inspect
from abc import abstractmethod
from argparse import ArgumentTypeError
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from functools import reduce
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast

from tox.config.types import EnvList
from tox.plugin import impl
from tox.report import HandledError
from tox.tox_env.errors import Skip
from tox.tox_env.python.pip.req_file import PythonConstraints, PythonDeps
from tox.util.redact import redact_argv, redact_text
from tox.util.typing_compat import override

from .convert import Convert, Factory
from .str_convert import StrConvert

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from types import UnionType
    from typing import Final, Literal

    from tox.config.cli.parser import ToxParser
    from tox.config.main import Config
    from tox.config.set_env import SetEnv, SetEnvRaw, SetEnvReference

    from .section import Section


class Override:  # ruff:ignore[eq-without-hash]  # mutable value type
    """An override for config definitions.

    :param value: the ``[namespace.]key[+]=value`` text of the override

    :var append: whether the value is appended to a list instead of replacing it
    :var namespace: the dotted section path the key belongs to
    :var key: the name of the configuration key the override applies to

    """

    def __init__(self, value: str) -> None:
        key, equal, self.value = value.partition("=")
        if not equal:
            msg = f"override {value} has no = sign in it"
            raise ArgumentTypeError(msg)

        self.append = False
        key = key.strip()
        if key.endswith("+"):  # key += value appends to a list
            key = key[:-1].rstrip()
            self.append = True

        parts = self._split_on_unescaped_dot(key)
        if not parts[-1]:
            msg = f"override {value} has no key in it"
            raise ArgumentTypeError(msg)
        self._namespace_parts = parts[:-1]
        self.namespace = ".".join(self._namespace_parts)
        self.key = parts[-1]

    @staticmethod
    def _split_on_unescaped_dot(value: str) -> list[str]:
        parts: list[str] = []
        current: list[str] = []
        pos = 0
        while pos < len(value):
            if value[pos] == "\\" and pos + 1 < len(value) and value[pos + 1] == ".":
                current.append(".")
                pos += 2
            elif value[pos] == ".":
                parts.append("".join(current))
                current = []
                pos += 1
            else:
                current.append(value[pos])
                pos += 1
        parts.append("".join(current))
        return parts

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}('{self}')"

    @override
    def __str__(self) -> str:
        escaped_ns = ".".join(part.replace(".", "\\.") for part in self._namespace_parts)
        raw: Final[str] = f"{escaped_ns}{'.' if escaped_ns else ''}{self.key}{'+' if self.append else ''}={self.value}"
        return redact_argv([raw])[0]

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Override):
            return NotImplemented
        return (self.namespace, self.key, self.value) == (
            other.namespace,
            other.key,
            other.value,
        )

    @override
    def __ne__(self, other: object) -> bool:
        return not (self == other)

    def matches_namespace(self, parts: list[str]) -> bool:
        """Check whether this override targets the given namespace, preserving literal dots.

        :param parts: the individual keys of the namespace

        :returns: whether the namespace components match

        """
        return self._namespace_parts == parts


class ConfigLoadArgs:
    """Arguments that help loading a configuration value.

    :var glob_pattern: whether path references expand inside a glob pattern
    :var cleanup_dir: whether tox can empty this directory during setup
    :var file_variable: look up a variable used to name an environment file in the sections preceding that file
    :var posargs_target: the setting consuming the positional arguments
    :var deps_env: environment values shared by substitutions in one dependency list

    """

    def __init__(self, chain: list[str] | None, name: str | None, env_name: str | None) -> None:
        """:param chain: the configuration chain (useful to detect circular references)
        :param name: the name of the configuration
        :param env_name: the tox environment this load is for

        """
        self.chain: list[str] = chain or []
        self.name = name
        self.env_name = env_name
        self.glob_pattern = False
        self.cleanup_dir = False
        self.file_variable: Callable[[SetEnv, str, ConfigLoadArgs], str | None] | None = None
        self.posargs_target: Literal["command", "deps", "env_file"] = "command"
        self.deps_env: dict[str, str] | None = None

    def copy(self, *, glob_pattern: bool | None = None) -> ConfigLoadArgs:
        """:param glob_pattern: override whether to quote path substitutions

        :returns: a copy of the object

        """
        result = ConfigLoadArgs(self.chain.copy(), self.name, self.env_name)
        result.glob_pattern = self.glob_pattern if glob_pattern is None else glob_pattern
        result.cleanup_dir = self.cleanup_dir
        result.file_variable = self.file_variable
        result.posargs_target = self.posargs_target
        result.deps_env = self.deps_env
        return result


OverrideMap = Mapping[str, list[Override]]
"""Overrides grouped by the name of the configuration key they apply to."""

T = TypeVar("T")
V = TypeVar("V")


class Loader(Convert[T]):
    """Loader loads configuration values and converts it.

    :param section: the section the values are read from
    :param overrides: A list of overrides to be applied.

    :var parent: the loader this one was derived from, if any

    """

    def __init__(self, section: Section, overrides: list[Override]) -> None:
        self._section = section
        self.overrides: dict[str, list[Override]] = {}
        for entry in overrides:
            self.overrides.setdefault(entry.key, []).append(entry)
        self.parent: Loader[Any] | None = None  # simplint: ignore[imprecise-annotation]  # mixed loaders

    @override
    def __repr__(self) -> str:
        return f"{type(self).__name__}"

    def __contains__(self, item: str) -> bool:
        return item in self.found_keys()

    @abstractmethod
    def found_keys(self) -> set[str]:
        """A list of configuration keys found within the configuration.

        :returns: the keys found within the configuration

        """
        raise NotImplementedError

    @property
    def section(self) -> Section:
        """Return the section of the configuration from where the values are extracted."""
        return self._section

    def load(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        key: str,
        of_type: type[V] | UnionType,
        factory: Factory[V],
        conf: Config | None,
        args: ConfigLoadArgs,
        all_keys: Iterable[str] = (),
    ) -> V:
        """Load a value (raw and then convert).

        :param key: the key under it lives
        :param of_type: the type to convert to
        :param factory: factory method to build the object
        :param conf: the configuration object of this tox session (needed to manifest the value)
        :param args: the config load arguments
        :param all_keys: all alias keys for this config entry (to collect overrides from any alias)

        :returns: the converted type

        :raises KeyError: when the key is not present in any source, or, as ``AppendOverridesError``, when the source
            does not set the key but has only ``key+=value`` overrides for it
        :raises ValueError: when the value cannot be converted to the requested type

        """
        if key == "package_glob":
            args = args.copy(glob_pattern=True)
        if key in {"env_dir", "env_tmp_dir", "env_log_dir"}:
            args = args.copy()
            args.cleanup_dir = True
        if of_type is PythonDeps and conf is not None and conf.pos_args(None):
            args = args.copy()
            args.posargs_target = "deps"
            args.deps_env = {}
        overrides = [o for alias in (key, *all_keys) for o in self.overrides.get(alias, [])]
        converted: V | None = None  # merged across loader/overrides, only the final cast can name the type
        for alias in (key, *all_keys):
            try:
                raw = self.load_raw(alias, conf, args.env_name)
            except KeyError:
                continue
            with _handle_bad_value(alias, args):
                converted = self.build(alias, of_type, factory, conf, raw, args)
            break
        else:
            if not overrides:
                raise KeyError(key)
            if all(entry.append for entry in overrides):
                # the value may be inherited from a later loader (such as a base section), append to that
                with _handle_bad_value(key, args):
                    appends = [self._build_override(entry, of_type, factory, conf, args) for entry in overrides]
                raise AppendOverridesError(key, appends, args)

        with _handle_bad_value(key, args):
            for entry in overrides:
                converted_override = self._build_override(entry, of_type, factory, conf, args)
                if entry.append and converted is not None:
                    converted = _append_override(converted, converted_override)
                else:
                    converted = converted_override

        return cast("V", converted)  # guaranteed non-None: either build() succeeded or overrides set it

    @abstractmethod
    def load_raw(self, key: str, conf: Config | None, env_name: str | None) -> T:
        """Load the raw object from the config store.

        :param key: the key under what we want the configuration
        :param conf: the global config object
        :param env_name: load for env name

        :returns: the raw value of the key, before conversion

        """
        raise NotImplementedError

    def build(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        key: str,  # ruff:ignore[unused-method-parameter]  # override signature
        of_type: type[V] | UnionType,
        factory: Factory[V],
        conf: Config | None,  # ruff:ignore[unused-method-parameter]  # override signature
        raw: T,
        args: ConfigLoadArgs,  # ruff:ignore[unused-method-parameter]  # override signature
    ) -> V:
        """Materialize the raw configuration value from the loader.

        :param key: the config key
        :param of_type: the config type
        :param factory: factory method to build the object
        :param conf: the global config
        :param raw: the value as read from the store, before conversion to ``of_type``
        :param args: env args

        :returns: the object built from the raw value

        """
        return self.to(raw, of_type, factory)

    def _build_override(
        self,
        entry: Override,
        of_type: type[V] | UnionType,
        factory: Factory[V],
        conf: Config | None,
        args: ConfigLoadArgs,
    ) -> V:
        from tox.config.set_env import SetEnv  # ruff:ignore[import-outside-top-level]  # SetEnv imports this module.

        if conf is not None and inspect.isclass(of_type) and issubclass(of_type, SetEnv):
            # The loader attaches the replacer; set_env values must see the merged keys when read.
            return self.build(
                entry.key, cast("type[V] | UnionType", of_type), factory, conf, cast("T", entry.value), args
            )
        return _STR_CONVERT.to(
            entry.value if conf is None else self.substitute(entry.value, conf, args, of_type=of_type), of_type, factory
        )

    def substitute(self, value: str, conf: Config, args: ConfigLoadArgs, *, of_type: type[V] | UnionType) -> str:
        """Apply this loader's replacements to a raw string.

        :param value: the raw string
        :param conf: the global config
        :param args: env args
        :param of_type: the setting type used to select its substitution rules

        :returns: the string with every substitution this loader understands resolved

        """
        raise NotImplementedError

    def set_env_reference(
        self, raw: T, overrides: list[Override], conf: Config, args: ConfigLoadArgs
    ) -> SetEnvReference:
        # SetEnv imports this module.
        """Wrap a raw value in a reference that loads it as a ``set_env`` value.

        :param raw: the value as written in the configuration, ``set_env`` table or string
        :param overrides: the overrides to apply
        :param conf: the global config
        :param args: env args

        :returns: the set env reference

        :raises ValueError: when the reference is circular

        """
        from tox.config.set_env import SetEnv, SetEnvReference  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

        if args.chain[-1] in args.chain[:-1]:
            msg = f"circular set_env reference {' -> '.join(args.chain)}"
            raise ValueError(msg)

        def factory(
            value: object,  # simplint: ignore[imprecise-annotation]  # loaders convert mixed values
        ) -> SetEnv:
            return SetEnv(cast("SetEnvRaw", value), "set_env", args.env_name, conf.core["tox_root"])

        result = self.build("set_env", SetEnv, factory, conf, raw, args)
        shape: Final[Literal["string", "table", "array"]] = result.shape
        for entry in overrides:
            appended = self._build_override(entry, SetEnv, factory, conf, args)
            if entry.append:
                result.extend(appended)
            else:
                result = appended
        return SetEnvReference(result, args, shape)


@contextmanager
def _handle_bad_value(key: str, args: ConfigLoadArgs) -> Generator[None]:
    try:
        yield
    except (HandledError, Skip):  # already reported, or control flow the callers handle
        raise
    except Exception as exception:  # a bad value is a user error, report it without a traceback
        msg = f"failed to load {args.env_name or 'core'}.{key}: {redact_text(str(exception))}"
        raise HandledError(msg) from exception


class AppendOverridesError(KeyError, Generic[V]):
    """Raised by a loader that does not set a key, but has ``key+=value`` overrides for it.

    :param key: the configuration key
    :param appends: the converted values of the overrides, in order
    :param load_args: the config load arguments, to report a value that cannot be appended to

    """

    def __init__(self, key: str, appends: list[V], load_args: ConfigLoadArgs) -> None:
        super().__init__(key, appends, load_args)
        self.key = key
        self.appends = appends
        self._load_args = load_args

    def apply(self, value: V) -> V:
        """Append the override values to the value another source sets for the key.

        :param value: the value to append to

        :returns: the value with the overrides appended

        :raises HandledError: when the value cannot be appended to

        """
        with _handle_bad_value(self.key, self._load_args):
            return reduce(_append_override, self.appends, value)

    def fold(self) -> V:
        """Combine the override values when no other source sets the key, the first one acts as the value.

        :returns: the first override value with the others appended

        :raises HandledError: when the override values cannot be appended to each other

        """
        with _handle_bad_value(self.key, self._load_args):
            return reduce(_append_override, self.appends)


def _append_override(converted: V, override: V) -> V:
    from tox.config.set_env import SetEnv  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    if isinstance(converted, list) and isinstance(override, list):
        converted.extend(override)
    elif (isinstance(converted, dict) and isinstance(override, dict)) or (
        isinstance(converted, set) and isinstance(override, set)
    ):
        converted.update(override)
    elif isinstance(converted, SetEnv) and isinstance(override, SetEnv):
        converted.extend(override)
    elif (isinstance(converted, PythonDeps) and isinstance(override, PythonDeps)) or (
        isinstance(converted, PythonConstraints) and isinstance(override, PythonConstraints)
    ):
        converted = cast("V", converted + override)
    elif isinstance(converted, EnvList) and isinstance(override, EnvList):
        converted = cast("V", EnvList([*converted.envs, *override.envs]))
    else:
        msg = "Only able to append to lists, sets and dicts"
        raise TypeError(msg)
    return converted


def apply_overrides_to_raw(overrides: Iterable[Override], key: str, value: T) -> T:
    """Fold the overrides targeting ``key`` onto a raw (pre-conversion) value.

    Reference resolution reads values straight from the parsed config, sidestepping :meth:`Loader.load` where overrides
    are normally applied. This re-applies them so that ``TOX_OVERRIDE`` propagates through ``{[section]key}`` (ini) and
    ``{replace = "ref", of = [...]}`` (toml) references.

    :param overrides: the overrides that may target the key
    :param key: the configuration key whose overrides apply
    :param value: the raw value the overrides are folded into

    :returns: the raw value with the matching overrides applied

    """
    for entry in overrides:
        if entry.key == key:
            value = _apply_override_to_raw(value, entry)
    return value


def _apply_override_to_raw(value: T, override: Override) -> T:
    converted: T | list[str] | dict[str, str] | str
    if override.append:
        if isinstance(value, list):
            converted = [*value, *_STR_CONVERT.to_list(override.value, str)]
        elif isinstance(value, dict):
            converted = {**value, **dict(_STR_CONVERT.to_dict(override.value, (str, str)))}
        elif isinstance(value, str):
            converted = f"{value}\n{override.value}"
        else:
            msg = "Only able to append to lists, dicts and strings"
            raise ValueError(msg)
    elif isinstance(value, list):
        converted = list(_STR_CONVERT.to_list(override.value, str))
    elif isinstance(value, dict):
        converted = dict(_STR_CONVERT.to_dict(override.value, (str, str)))
    else:
        converted = override.value
    return cast("T", converted)


@impl
def tox_add_option(parser: ToxParser) -> None:
    """Add the ``--override`` command line option.

    :param parser: the parser to add the option to

    """
    override_short_option = "-x"
    parser.add_argument(
        override_short_option,
        "--override",
        action="append",
        type=Override,
        default=[],
        dest="override",
        help=f"configuration override(s), e.g., {override_short_option} testenv:pypy3.ignore_errors=True",
    )


_STR_CONVERT: Final[StrConvert] = StrConvert()


__all__ = [
    "AppendOverridesError",
    "ConfigLoadArgs",
    "Loader",
    "Override",
    "OverrideMap",
    "apply_overrides_to_raw",
    "tox_add_option",
]
