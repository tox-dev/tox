"""Group together configuration values (such as base tox configuration, tox environment configs)."""

from __future__ import annotations

__lazy_modules__ = [
    f"{__spec__.parent}.loader.api",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.types",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from abc import ABC, abstractmethod
from enum import Enum, auto
from typing import TYPE_CHECKING, Generic, TypeVar, cast

from tox.util.typing_compat import override

from .loader.api import AppendOverridesError, ConfigLoadArgs, Loader
from .types import CircularChainError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from types import UnionType

    from .loader.convert import Factory
    from .main import Config  # pragma: no cover  # setup not built by tests


T = TypeVar("T")
V = TypeVar("V")


class ConfigDefinition(ABC, Generic[T]):  # ruff:ignore[eq-without-hash]  # mutable value type
    """Abstract base class for configuration definitions.

    :param keys: the configuration keys, the first one is the name, the others are aliases
    :param desc: the help text describing the configuration

    """

    def __init__(self, keys: Iterable[str], desc: str) -> None:
        self.keys = keys
        self.desc = desc

    @abstractmethod
    def __call__(self, conf: Config, loaders: list[Loader[T]], args: ConfigLoadArgs) -> T:
        raise NotImplementedError

    @override
    def __eq__(self, o: object) -> bool:
        if not isinstance(o, ConfigDefinition):
            return NotImplemented
        return (self.keys, self.desc) == (o.keys, o.desc)

    @override
    def __ne__(self, o: object) -> bool:
        return not (self == o)

    @abstractmethod
    def overwrite(self, value: T) -> None:
        """Force the configuration to the given value, replacing any constant or already loaded one.

        :param value: the new value

        """
        raise NotImplementedError


class ConfigConstantDefinition(ConfigDefinition[T]):  # ruff:ignore[eq-without-hash]  # mutable value type
    """A configuration definition whose value is defined upfront (such as the tox environment name).

    :param keys: the configuration keys, the first one is the name, the others are aliases
    :param desc: the help text describing the configuration
    :param value: the value the configuration is fixed to

    """

    def __init__(
        self,
        keys: Iterable[str],
        desc: str,
        value: Callable[[], T] | T,
    ) -> None:
        super().__init__(keys, desc)
        self.value = value

    @override
    def __call__(
        self,
        conf: Config,
        loaders: list[Loader[T]],
        args: ConfigLoadArgs,
    ) -> T:
        if callable(self.value):
            return cast("Callable[[], T]", self.value)()
        return self.value

    @override
    def __eq__(self, o: object) -> bool:
        if not isinstance(o, ConfigConstantDefinition):
            return NotImplemented
        return super().__eq__(o) and self.value == o.value

    @override
    def __repr__(self) -> str:
        values = ((k, v) for k, v in self.__dict__.items() if v is not None)
        return f"{type(self).__name__}({', '.join(f'{k}={v}' for k, v in values)})"

    @override
    def overwrite(self, value: T) -> None:
        self.value = value


class ConfigDynamicDefinition(ConfigDefinition[T]):  # ruff:ignore[eq-without-hash]  # mutable value type
    """A configuration definition that comes from a source (such as in memory, an ini file, a toml file, etc.).

    :param keys: the configuration keys, the first one is the name, the others are aliases
    :param desc: the help text describing the configuration
    :param of_type: the type the loaded value is converted to
    :param default: the value, or a callable computing it, used when the configuration is not set
    :param post_process: a callable applied to the converted value
    :param factory: the callable that builds the objects of the type, for container and custom types

    """

    def __init__(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        keys: Iterable[str],
        desc: str,
        of_type: type[T] | UnionType,
        default: Callable[[Config, str | None], T] | T | None,
        post_process: Callable[[T], T] | None = None,
        factory: Factory[T] | None = None,
    ) -> None:
        super().__init__(keys, desc)
        self.of_type = of_type
        self.default = default
        self.post_process = post_process
        self.factory = factory
        self._cache: T | _Missing = _Missing.MISSING
        self._overwritten = False

    @override
    def __call__(
        self,
        conf: Config,
        loaders: list[Loader[T]],
        args: ConfigLoadArgs,
    ) -> T:
        if self._cache is not _Missing.MISSING and (self._overwritten or not conf.in_package_discovery):
            return self._cache
        primary_key, *alias_keys = self.keys
        pending: list[AppendOverridesError[T]] = []  # appends waiting for the value of a later loader
        for loader in loaders:
            context = f"{args.env_name}@" if args.env_name is not None and args.env_name != loader.section.name else ""
            chain_key = f"{context}{loader.section.key}.{primary_key}"
            try:
                if chain_key in args.chain:
                    msg = f"circular chain detected {', '.join(args.chain[args.chain.index(chain_key) :])}"
                    raise CircularChainError(msg)
            finally:
                args.chain.append(chain_key)
            try:
                value = loader.load(primary_key, self.of_type, self.factory, conf, args, all_keys=alias_keys)
            except AppendOverridesError as exception:
                pending.append(exception)
                continue
            except KeyError:
                continue
            else:
                break
            finally:
                del args.chain[-1]
        else:
            value = self._value_without_loader(conf, args, pending)
        for appends in reversed(pending):  # the overrides of the more specific loaders apply last
            value = appends.apply(value)
        if self.post_process is not None:
            value = self.post_process(value)
        if not conf.in_package_discovery:
            self._cache = value
        return value

    def _value_without_loader(self, conf: Config, args: ConfigLoadArgs, pending: list[AppendOverridesError[T]]) -> T:
        # when no loader sets the key, the least specific override acts as the value, otherwise the default is used
        if pending:
            return pending.pop().fold()
        return self._default_value(conf, args)

    def _default_value(self, conf: Config, args: ConfigLoadArgs) -> T:
        if callable(self.default):
            return cast("Callable[[Config, str | None], T]", self.default)(conf, args.env_name)
        # when the default is None the overloads guarantee T includes None
        return cast("T", self.default)

    @override
    def __repr__(self) -> str:
        values = (
            (k, v)
            for k, v in self.__dict__.items()
            if k not in {"post_process", "_cache", "_overwritten"} and v is not None
        )
        return f"{type(self).__name__}({', '.join(f'{k}={v}' for k, v in values)})"

    @override
    def __eq__(self, o: object) -> bool:
        if not isinstance(o, ConfigDynamicDefinition):
            return NotImplemented
        return super().__eq__(o) and (self.of_type, self.default, self.post_process) == (
            o.of_type,
            o.default,
            o.post_process,
        )

    @override
    def overwrite(self, value: T) -> None:
        self._cache = value
        self._overwritten = True

    def invalidate_cache(self) -> None:
        """Clear a loaded value while preserving explicit overwrites."""
        if not self._overwritten:
            self._cache = _Missing.MISSING


class _Missing(Enum):
    MISSING = auto()


__all__ = [
    "ConfigConstantDefinition",
    "ConfigDefinition",
    "ConfigDynamicDefinition",
    "ConfigLoadArgs",
]
