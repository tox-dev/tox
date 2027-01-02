from __future__ import annotations

__lazy_modules__ = [
    "copy",
    "functools",
    "pathlib",
    "tox.report",
    f"{__spec__.parent}.loader.replacer",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.of_type",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.set_env",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.types",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import sys
from abc import ABC, abstractmethod
from copy import copy
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar, cast, get_origin, overload

from tox.report import HandledError
from tox.util.typing_compat import override

from .loader.replacer import MatchError
from .of_type import ConfigConstantDefinition, ConfigDefinition, ConfigDynamicDefinition, ConfigLoadArgs
from .set_env import SetEnv, SetEnvRaw, SetEnvReference, SetEnvValue
from .types import Command, EnvList

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
    from types import UnionType
    from typing import Final

    from .loader.api import Loader
    from .loader.convert import Factory
    from .loader.section import Section
    from .main import Config

V = TypeVar("V")


class ConfigSet(ABC):
    """A set of configuration that belong together (such as a tox environment settings, core tox settings).

    :param conf: the global tox configuration
    :param section: the section that holds the raw values of this set
    :param env_name: the tox environment name, or ``None`` for the core set

    """

    def __init__(self, conf: Config, section: Section, env_name: str | None) -> None:
        self._section = section
        self._env_name = env_name
        self._conf = conf
        #: active configuration loaders, can alter to change configuration values
        self.loaders: list[Loader[Any]] = []  # simplint: ignore[imprecise-annotation]  # mixed config types
        self._defined: dict[
            str, ConfigDefinition[Any]  # simplint: ignore[imprecise-annotation]  # mixed config types
        ] = {}
        self._keys: dict[str, None] = {}
        self._alias: dict[str, str] = {}
        self._final = False
        self.register_config()

    @abstractmethod
    def register_config(self) -> None:
        """Register the configuration keys this set provides."""
        raise NotImplementedError

    def __getitem__(self, item: str) -> Any:
        """Get the config value for a given key (will materialize in case of dynamic config).

        :param item: the config key

        :returns: the configuration value

        """
        return self.load(item)

    def load(self, item: str, chain: list[str] | None = None) -> Any:
        """Get the config value for a given key (will materialize in case of dynamic config).

        :param item: the config key
        :param chain: a chain of configuration keys already loaded for this load operation (used to detect circles)

        :returns: the configuration value

        """
        if self._env_name is not None or item in {"package_env", "isolated_build_env"}:
            self._conf.reject_package_discovery()
        return self._defined[item].__call__(  # ruff:ignore[unnecessary-dunder-call]  # explicit dunder call
            self._conf, self.loaders, ConfigLoadArgs(chain, self.name, self.env_name)
        )

    @property
    def name(self) -> str:
        """The name of the section this set reads its configuration from."""
        return self._section.name

    @property
    def env_name(self) -> str | None:
        """The name of the environment this set belongs to, ``None`` for the core configuration."""
        return self._env_name

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(loaders={self.loaders!r})"

    def __iter__(self) -> Iterator[str]:
        """:returns: iterate through the defined config keys (primary keys used)"""
        return iter(self._keys.keys())

    def __contains__(self, item: str) -> bool:
        """Check if a configuration key is within the config set.

        :param item: the configuration value

        :returns: a boolean indicating the truthiness of the statement

        """
        return item in self._alias

    def get_configs(
        self,
    ) -> Generator[
        ConfigDefinition[Any], None, None  # simplint: ignore[imprecise-annotation]  # config values have no single type
    ]:
        """Iterate over the config definitions, one per config.

        :yields: the definition of each config, keyed by its first key

        """
        for key, definition in self._defined.items():
            if key == next(iter(definition.keys)):
                yield definition

    def mark_finalized(self) -> None:
        """Mark the set as final, after which no further configuration can be added."""
        self._final = True

    @overload
    def add_config(
        self,
        keys: str | Sequence[str],
        of_type: type[V],
        default: Callable[[Config, str | None], V],
        desc: str,
        post_process: Callable[[V], V] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V]: ...

    @overload
    def add_config(
        self,
        keys: str | Sequence[str],
        of_type: type[V],
        default: None,
        desc: str,
        post_process: Callable[[V | None], V | None] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V | None]: ...

    @overload
    def add_config(
        self,
        keys: str | Sequence[str],
        of_type: type[V],
        default: V,
        desc: str,
        post_process: Callable[[V], V] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V]: ...

    @overload
    def add_config(
        self,
        keys: str | Sequence[str],
        of_type: UnionType,
        default: Callable[[Config, str | None], V],
        desc: str,
        post_process: Callable[[V], V] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V]: ...

    @overload
    def add_config(
        self,
        keys: str | Sequence[str],
        of_type: UnionType,
        default: Callable[[Config, str | None], V | None] | V | None,
        desc: str,
        post_process: Callable[[V | None], V | None] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V | None]: ...

    @overload
    def add_config(
        self,
        keys: str | Sequence[str],
        of_type: UnionType,
        default: Callable[[Config, str | None], V] | V,
        desc: str,
        post_process: Callable[[V], V] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V]: ...

    def add_config(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        keys: str | Sequence[str],
        of_type: type[V] | UnionType,
        default: Callable[[Config, str | None], V] | V | None,
        desc: str,
        post_process: Callable[[V], V] | None = None,
        factory: Factory[Any]  # simplint: ignore[imprecise-annotation]  # config values have no single type
        | None = None,
    ) -> ConfigDynamicDefinition[V]:
        """Add configuration value.

        :param keys: the keys under what to register the config (first is primary key)
        :param of_type: the type of the config value
        :param default: the default value of the config value
        :param desc: a help message describing the configuration
        :param post_process: a callback to post-process the configuration value after it has been loaded
        :param factory: factory method used to build contained objects (if ``of_type`` is a container type it should
            perform the contained item creation, otherwise creates objects that match the type)

        :returns: the new dynamic config definition

        :raises RuntimeError: when the set has been marked final

        """
        if self._final:
            msg = "config set has been marked final and cannot be extended"
            raise RuntimeError(msg)
        keys_ = self._make_keys(keys)
        result = self._add_conf(keys_, ConfigDynamicDefinition(keys_, desc, of_type, default, post_process, factory))
        return cast("ConfigDynamicDefinition[V]", result)

    @staticmethod
    def _make_keys(keys: str | Sequence[str]) -> Sequence[str]:
        return (keys,) if isinstance(keys, str) else keys

    def _add_conf(self, keys: Sequence[str], definition: ConfigDefinition[V]) -> ConfigDefinition[V]:
        for key in keys:
            if key in self._defined and self._on_duplicate_conf(key, definition):
                return cast("ConfigDefinition[V]", self._defined[key])

        primary = keys[0]
        self._keys[primary] = None
        for item in keys:
            self._alias[item] = primary
        for key in keys:
            self._defined[key] = definition
        return definition

    def _on_duplicate_conf(self, key: str, definition: ConfigDefinition[V]) -> bool:
        """Handle a duplicate configuration definition.

        :param key: the already registered key that is registered again (the primary key or one of its aliases)
        :param definition: the new configuration definition

        :returns: whether the already registered definition should be kept

        :raises ValueError: when the definition is incompatible with the already registered one

        """
        msg = f"duplicate configuration definition for {self.name}:\nhas: {self._defined[key]}\nnew: {definition}"
        raise ValueError(msg)

    def add_constant(self, keys: str | Sequence[str], desc: str, value: V) -> ConfigConstantDefinition[V]:
        """Add a constant value.

        :param keys: the keys under what to register the config (first is primary key)
        :param desc: a help message describing the configuration
        :param value: the config value to use

        :returns: the new constant config value

        :raises RuntimeError: when the set has been marked final

        """
        if self._final:
            msg = "config set has been marked final and cannot be extended"
            raise RuntimeError(msg)
        keys_ = self._make_keys(keys)
        return cast(
            "ConfigConstantDefinition[V]",
            self._add_conf(keys_, ConfigConstantDefinition(keys_, desc, value)),
        )

    def is_constant(self, item: str) -> bool:
        """Check whether a configuration key is a constant.

        :param item: the configuration key

        :returns: whether the key holds a constant value

        """
        return isinstance(self._defined[item], ConfigConstantDefinition)

    def get(self, item: str, of_type: type[V]) -> V:
        """Get the config value for a given key, verified to be of the declared type.

        Unlike :meth:`load` and ``[]`` — which return ``Any`` — the value is checked against ``of_type`` at runtime
        (container types by their unsubscripted origin, so ``list[str]`` checks ``list``) and returned as that type.

        .. versionadded:: 4.59

        :param item: the config key
        :param of_type: the type the config value was registered with

        :returns: the configuration value

        :raises TypeError: when the value is not of the requested type

        """
        value = self.load(item)
        if isinstance(value, get_origin(of_type) or of_type):
            return cast("V", value)
        msg = f"{item} is {type(value).__name__}, expected {of_type!r}"
        raise TypeError(msg)

    def get_optional(self, item: str, of_type: type[V]) -> V | None:
        """Get the config value for a key that may be unset, verified to be of the declared type or ``None``.

        Use this over :meth:`get` for keys registered with a ``None`` default, such as ``min_version``.

        .. versionadded:: 4.62

        :param item: the config key
        :param of_type: the type the config value was registered with

        :returns: the configuration value, or ``None`` when unset

        :raises TypeError: when the value is neither of the requested type nor ``None``

        """
        value = self.load(item)
        if value is None or isinstance(value, get_origin(of_type) or of_type):
            return cast("V | None", value)
        msg = f"{item} is {type(value).__name__}, expected {of_type!r} or None"
        raise TypeError(msg)

    def unused(self) -> list[str]:
        """:returns: Return a list of keys present in the config source but not used"""
        found: set[str] = set()
        # keys within loaders (only if the loader is not a parent too)
        parents = {id(i.parent) for i in self.loaders if i.parent is not None}
        for loader in self.loaders:
            if id(loader) not in parents:
                found.update(loader.found_keys())
        found -= self._defined.keys()
        return sorted(found)

    def primary_key(self, key: str) -> str:
        """Get the primary key for a config key.

        :param key: the config key

        :returns: the key that's considered the primary for the input key

        """
        return self._alias[key]


class CoreConfigSet(ConfigSet):
    """Configuration set for the core tox config.

    :param conf: the global tox configuration
    :param section: the core section of the configuration
    :param root: the directory of the project root
    :param src_path: the path to the configuration file

    """

    def __init__(self, conf: Config, section: Section, root: Path, src_path: Path) -> None:
        self._root = root
        self._src_path = src_path
        super().__init__(conf, section=section, env_name=None)
        desc = "define environments to automatically run"
        self.add_config(keys=["env_list", "envlist"], of_type=EnvList, default=EnvList([]), desc=desc)

    @override
    def register_config(self) -> None:
        self.add_constant(keys=["config_file_path"], desc="path to the configuration file", value=self._src_path)
        self.add_config(
            keys=["tox_root", "toxinidir"],
            of_type=Path,
            default=self._root,
            post_process=self._root.joinpath,  # a relative root is relative to the configuration file, not to cwd
            desc="the root directory (where the configuration file is found)",
        )
        self.add_constant("tox_root_name", "name of the root directory", self._root.name)
        self.add_config(
            keys=["package_root", "setupdir"],
            of_type=Path,
            default=self._default_package_root,
            post_process=self._relative_to_tox_root,
            desc="indicates where the packaging root file exists (historically setup.py file or pyproject.toml now)",
        )
        self.add_constant("home", "the user's home directory", Path.home)

        self.add_config(
            keys=["work_dir", "toxworkdir"],
            of_type=Path,
            default=self._default_work_dir,
            post_process=self._work_dir_post_process,
            desc="working directory",
        )
        self.add_config(
            keys=["temp_dir"],
            of_type=Path,
            default=self._default_temp_dir,
            post_process=self._relative_to_tox_root,
            desc="a folder for temporary files (is not cleaned at start)",
        )
        self.add_config(
            keys=["venv_redirect"],
            of_type=bool,
            default=None,
            desc="(provisional) point a PEP-832 .venv redirect file at a tox environment, so editors can discover it; "
            "unset means on unless a tox environment lives at .venv",
        )
        self.add_config(
            keys=["venv_redirect_env"],
            of_type=str,
            default=None,
            desc="(provisional) the tox environment the .venv redirect file points at, picked automatically when unset",
        )
        self.add_constant("host_python", "the host python executable path", sys.executable)

    def _default_package_root(self, _conf: Config, _env_name: str | None) -> Path:
        return self.get("tox_root", Path)

    def _relative_to_tox_root(self, folder: Path) -> Path:
        if not folder.is_absolute():
            folder = self.get("tox_root", Path) / folder
        return folder

    def _default_work_dir(  # override signature
        self,
        conf: Config,  # ruff:ignore[unused-method-parameter]  # override signature
        env_name: str | None,  # ruff:ignore[unused-method-parameter]  # override signature
    ) -> Path:
        return self.get("tox_root", Path) / ".tox"

    def _work_dir_post_process(self, folder: Path) -> Path:
        return self._conf.work_dir if self._conf.options.work_dir else self._relative_to_tox_root(folder)

    def _default_temp_dir(  # override signature
        self,
        conf: Config,  # ruff:ignore[unused-method-parameter]  # override signature
        env_name: str | None,  # ruff:ignore[unused-method-parameter]  # override signature
    ) -> Path:
        return self.get("work_dir", Path) / ".tmp"

    def package_root_for_discovery(self) -> Path | None:
        """Resolve the package root without populating live configuration caches.

        :returns: the package root, or ``None`` if it cannot resolve before environment setup

        """
        with self._conf.package_discovery():
            try:
                return self.get("package_root", Path)
            except (HandledError, MatchError):
                return None

    @override
    def _on_duplicate_conf(self, key: str, definition: ConfigDefinition[V]) -> bool:
        # core definitions may be defined multiple times as long as all their options match, first defined wins
        # a compatible duplicate keeps the definition that is already registered (and its aliases), an incompatible
        # one raises the duplicate definition error
        if self._definitions_compatible(self._defined[key], definition):
            return True
        return super()._on_duplicate_conf(key, definition)

    @staticmethod
    def _definitions_compatible(first: ConfigDefinition[V], second: ConfigDefinition[V]) -> bool:
        # only the parts that decide the value of a setting make two definitions incompatible - the description is a
        # help text, it cannot change the value, so a wording difference keeps the first definition instead of failing
        if tuple(first.keys) != tuple(second.keys):
            return False
        if isinstance(first, ConfigConstantDefinition) and isinstance(second, ConfigConstantDefinition):
            return CoreConfigSet._values_compatible(first.value, second.value)
        if isinstance(first, ConfigDynamicDefinition) and isinstance(second, ConfigDynamicDefinition):
            return (
                first.of_type == second.of_type
                and CoreConfigSet._values_compatible(first.default, second.default)
                and CoreConfigSet._callbacks_compatible(first.post_process, second.post_process)
                and CoreConfigSet._callbacks_compatible(first.factory, second.factory)
            )
        return False

    @staticmethod
    def _values_compatible(first: Any, second: Any) -> bool:
        if first is second:
            return True
        first_callable = callable(first)
        second_callable = callable(second)
        if first_callable or second_callable:
            return first_callable and second_callable
        return CoreConfigSet._equal(first, second)

    @staticmethod
    def _equal(first: Any, second: Any) -> bool:
        try:
            equal = first == second
        except (TypeError, ValueError):
            return False
        if isinstance(equal, bool):
            return equal
        try:
            return bool(equal)
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _callbacks_compatible(
        first: Callable[[Any], Any] | None,  # simplint: ignore[imprecise-annotation]  # callbacks have no single type
        second: Callable[[Any], Any] | None,  # simplint: ignore[imprecise-annotation]  # callbacks have no single type
    ) -> bool:
        # a callback decides what the stored value becomes, so two different callbacks are not compatible - a
        # callback that is not there at all is only compatible with another callback that is not there either
        if first is None or second is None:
            return first is None and second is None
        # a partial carries the arguments it applies, so it is compared by the function and the arguments around it
        if isinstance(first, partial) or isinstance(second, partial):
            if not (isinstance(first, partial) and isinstance(second, partial)):
                return False
            return first.func == second.func and first.args == second.args and first.keywords == second.keywords
        # a bound method is a new object on every attribute access, but it compares equal to the method it wraps, so
        # the comparison stays stable across registrations
        return CoreConfigSet._equal(first, second)


class EnvConfigSet(ConfigSet):
    """Configuration set for a tox environment.

    :param conf: the global tox configuration
    :param section: the section that holds the environment settings
    :param env_name: the name of the tox environment

    :var default_set_env_loader: returns the ``set_env`` defaults of the environment
    :var exported_set_env_loader: returns the variables tox exports to the environment

    """

    def __init__(self, conf: Config, section: Section, env_name: str) -> None:
        super().__init__(conf, section, env_name)
        self.default_set_env_loader: Callable[[], Mapping[str, str]] = dict
        self.exported_set_env_loader: Callable[[], Mapping[str, Callable[[], str]]] = dict

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self._env_name!r}, loaders={self.loaders!r})"

    @override
    def register_config(self) -> None:
        def set_env_post_process(values: SetEnv) -> SetEnv:
            values.update(self.default_set_env_loader(), override=False)
            values.export({"PYTHONIOENCODING": lambda: "utf-8", **self.exported_set_env_loader()})
            return values

        def set_env_factory(
            raw: object,  # simplint: ignore[imprecise-annotation]  # config values have no single type
        ) -> SetEnv:
            def is_valid_value(
                value: object,  # simplint: ignore[imprecise-annotation]  # config values have no single type
            ) -> bool:
                if isinstance(value, SetEnvValue):
                    return True
                if isinstance(value, dict):
                    return "value" in value and isinstance(value.get("value"), SetEnvValue)
                return False

            def is_valid_table(
                value: object,  # simplint: ignore[imprecise-annotation]  # config values have no single type
            ) -> bool:
                return isinstance(value, dict) and all(
                    isinstance(k, str) and is_valid_value(v) for k, v in value.items()
                )

            if not (
                isinstance(raw, (str, SetEnvReference))
                or is_valid_table(raw)
                or (isinstance(raw, list) and all(isinstance(e, SetEnvReference) or is_valid_table(e) for e in raw))
            ):
                msg = (
                    f"set_env expected str, dict[str, str], or list[dict[str, str]], got {type(raw).__name__}: {raw!r}"
                )
                raise TypeError(msg)
            return SetEnv(cast("SetEnvRaw", raw), self.name, self.env_name, root)

        root = self._conf.core["tox_root"]
        self._set_env_definition = self.add_config(
            keys=["set_env", "setenv"],
            of_type=SetEnv,
            factory=set_env_factory,
            default=lambda _conf, _env_name: SetEnv("", self.name, self.env_name, root),
            desc="environment variables to set when running commands in the tox environment",
            post_process=set_env_post_process,
        )

    def configure_set_env_loaders(
        self,
        default: Callable[[], Mapping[str, str]],
        exported: Callable[[], Mapping[str, Callable[[], str]]],
    ) -> None:
        """Install the runner's environment variables after any early substitutions.

        :param default: returns default environment variables
        :param exported: returns the environment variables tox exports

        """
        self.default_set_env_loader = default
        self.exported_set_env_loader = exported
        self._set_env_definition.invalidate_cache()

    def set_env_lines(self, chain: list[str]) -> str:
        """Get the ``set_env`` setting as lines, loading it first.

        :param chain: the chain of configuration keys the load belongs to

        :returns: the environment variables as ``KEY=VALUE`` lines

        """
        return self.configured_set_env(chain).lines()

    def configured_set_env(self, chain: list[str]) -> SetEnv:
        """Build a new ``set_env`` setting from the configuration, loading it first.

        :param chain: the chain of configuration keys the load belongs to

        :returns: the environment variables as written, without the ones tox sets

        """
        # load first: a {env:...} in an environment file name reads this set_env, and the chain would reject that load
        self.load("set_env", chain)
        configured: Final[ConfigDynamicDefinition[SetEnv]] = ConfigDynamicDefinition(
            self._set_env_definition.keys,
            self._set_env_definition.desc,
            SetEnv,
            SetEnv("", self.name, self.env_name, self._conf.core["tox_root"]),
            factory=self._set_env_definition.factory,
        )
        return configured(self._conf, self.loaders, ConfigLoadArgs(chain, self.name, self.env_name))

    def configured_install_command(self, chain: list[str]) -> Command:
        """Load the template before the source environment replaces its pip options.

        :param chain: the chain of configuration keys the load belongs to

        :returns: the install command with its placeholders

        """
        definition: ConfigDefinition[Command] = copy(self._defined["install_command"])
        if isinstance(definition, ConfigDynamicDefinition):
            definition.invalidate_cache()
            definition.post_process = None
        return definition(self._conf, self.loaders, ConfigLoadArgs(chain, self.name, self.env_name))


__all__ = [
    "ConfigSet",
    "CoreConfigSet",
    "EnvConfigSet",
]
