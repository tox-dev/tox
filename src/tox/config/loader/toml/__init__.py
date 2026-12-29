from __future__ import annotations

__lazy_modules__ = [
    "inspect",
    "logging",
    "tox.config.loader.replacer",
    "tox.config.loader.str_convert",
    "tox.config.set_env",
    "tox.config.types",
    "tox.report",
    "tox.tox_env.python.pip.req.file",
    "tox.tox_env.python.pip.req_file",
    "types",
    f"{__spec__.parent}._product",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}._replace",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}._validate",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import inspect
import logging
from types import GenericAlias
from typing import (
    TYPE_CHECKING,
    Any,
    Final,
    TypeVar,
    cast,
)

from tox.config.loader.api import (
    ConfigLoadArgs,
    Loader,
    Override,
)
from tox.config.loader.replacer import (
    MatchError,
    MatchExpression,
    MatchRecursionError,
    RequirementLineCallbacks,
    replace,
    replace_command_lines,
    replace_for,
    replace_once,
    replace_requirement_lines,
)
from tox.config.loader.str_convert import StrConvert
from tox.config.set_env import SetEnv
from tox.config.types import (
    CircularChainError,
    Command,
    EnvList,
    InstallCommand,
)
from tox.report import HandledError
from tox.tox_env.python.pip.req.file import protect_env_variables
from tox.tox_env.python.pip.req_file import (
    PythonConstraints,
    PythonDeps,
)
from tox.util.typing_compat import override

from ._api import TomlTypes
from ._product import (
    expand_factor_group,
    expand_product,
    extract_default,
    extract_label,
)
from ._replace import TomlReplaceLoader, Unroll
from ._validate import validate

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path
    from types import UnionType

    from tox.config.loader.convert import Factory
    from tox.config.loader.section import Section
    from tox.config.main import Config

_T = TypeVar("_T")
_V = TypeVar("_V")


class TomlLoader(Loader[TomlTypes]):
    """Load configuration from a pyproject.toml file.

    :param section: the section the values are read from
    :param overrides: the overrides to apply to the values
    :param content: the parsed content of the ``tox.toml`` or ``pyproject.toml`` file
    :param root_content: the parsed content of the root of the file, used by references
    :param unused_exclude: the keys that are not reported as unused

    :var on_env_list: refresh factor labels when substitutions change the groups or the config uses ``envlist``

    """

    def __init__(
        self,
        section: Section,
        overrides: list[Override],
        content: Mapping[str, TomlTypes],
        root_content: Mapping[str, TomlTypes],
        unused_exclude: set[str],
    ) -> None:
        self.content = content
        self._root_content = root_content
        self._unused_exclude = unused_exclude
        self.on_env_list: Callable[[TomlTypes], None] | None = None
        super().__init__(section, overrides)

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.section.name}, {self.content!r})"

    @override
    def load_raw(self, key: str, conf: Config | None, env_name: str | None) -> TomlTypes:
        return self.content[key]

    def load_raw_from_root(self, path: str) -> TomlTypes:
        """Get a raw value from the root of the TOML content, by its dotted path.

        :param path: the dotted path of the value

        :returns: the raw value found at that path

        :raises KeyError: when a part of the path is missing or is not a table

        """
        return self.resolve_raw_ref(path.split(self.section.SEP))[1]

    def resolve_raw_ref(self, path: list[str]) -> tuple[list[str], TomlTypes]:
        """Resolve a raw reference, preferring literal keys over dotted shorthand.

        :param path: the entries of the reference's ``of`` array

        :returns: the actual keys traversed and the value they select

        :raises KeyError: when a key is missing or its parent is not a table

        """
        current = cast("TomlTypes", self._root_content)
        keys: list[str] = []
        for part in path:
            parts = [part] if isinstance(current, dict) and part in current else part.split(self.section.SEP)
            for key in parts:
                if not isinstance(current, dict):
                    msg = f"Cannot load key {key} from {type(current).__name__} (expected a table)"
                    logging.warning(msg)
                    raise KeyError(msg)
                current = current[key]
            keys.extend(parts)
        return keys, current

    @override
    def build(
        self,
        key: str,
        of_type: type[_T] | UnionType,
        factory: Factory[_T],
        conf: Config | None,
        raw: TomlTypes,
        args: ConfigLoadArgs,
    ) -> _T:
        delay_replace = inspect.isclass(of_type) and issubclass(of_type, SetEnv)
        install_template = key == "install_command" and of_type is Command
        unroll = Unroll(
            conf=conf,
            loader=self,
            args=args,
            program_depth=2 if of_type == list[Command] else 1 if of_type == Command else None,
            requirement_type=(
                of_type if inspect.isclass(of_type) and issubclass(of_type, (PythonDeps, PythonConstraints)) else None
            ),
        )
        unroll.install_template = install_template
        unrolled = unroll(raw, skip_str=True) if delay_replace else unroll(raw)
        result = self.to(unrolled, of_type, factory)
        if self.on_env_list is not None and key in {"env_list", "envlist"} and unrolled != self.content.get("env_list"):
            self.on_env_list(unrolled)
        if install_template and isinstance(result, Command):
            return cast("_T", InstallCommand(result.raw_args))
        # a set_env copied from a ref already resolves in the referenced environment, values and file selectors alike
        if delay_replace and conf is not None and not isinstance(unrolled, SetEnv):
            loader = self

            def _toml_replacer(value: str | MatchExpression, args_: ConfigLoadArgs, *, recursive: bool = True) -> str:
                try:
                    return (replace if recursive else replace_once)(conf, TomlReplaceLoader(conf, loader), value, args_)
                except (CircularChainError, MatchError, MatchRecursionError) as exception:
                    msg = f"failed to load {args.env_name}.{key}: {exception}"
                    raise HandledError(msg) from exception

            cast("SetEnv", result).use_replacer(_toml_replacer, args=args)  # delay_replace means of_type is SetEnv
        return result

    @override
    def to(self, raw: TomlTypes, of_type: type[_V] | UnionType, factory: Factory[_V]) -> _V:
        # Built-in numeric conversion errors quote input that may contain a substituted secret.
        if isinstance(raw, str) and (of_type is int or of_type is float):
            try:
                return super().to(raw, of_type, factory)
            except ValueError:
                msg = f"value of type 'str' is not of type {of_type.__name__!r}"
                raise TypeError(msg) from None
        # bool is an int subclass, so conversion would keep it as an int or widen it to a float; int() drops a fraction
        if (of_type is int and isinstance(raw, bool | float)) or (of_type is float and isinstance(raw, bool)):
            msg = f"value of type {type(raw).__name__!r} is not of type {of_type.__name__!r}"
            raise TypeError(msg)
        return super().to(raw, of_type, factory)

    @override
    def substitute(self, value: str, conf: Config, args: ConfigLoadArgs, *, of_type: type[_V] | UnionType) -> str:
        reference: Final[TomlReplaceLoader] = TomlReplaceLoader(conf, self)
        if inspect.isclass(of_type) and issubclass(of_type, (PythonDeps, PythonConstraints)):
            return replace_requirement_lines(
                conf,
                reference,
                value,
                args,
                callbacks=RequirementLineCallbacks(
                    validate_options=of_type.validate_requirement_options,
                    protect_host_value=protect_env_variables,
                ),
            )
        if of_type in {Command, list[Command]}:
            return replace_command_lines(conf, reference, value, args, single_command=of_type == Command)
        return replace_for(of_type)(conf, reference, value, args)

    @override
    def found_keys(self) -> set[str]:
        return set(self.content.keys()) - self._unused_exclude

    @staticmethod
    @override
    def to_bool(value: TomlTypes) -> bool:
        return validate(value, bool)

    @staticmethod
    @override
    def to_set(value: TomlTypes, of_type: type[_T]) -> Iterator[_T]:
        return TomlLoader.to_list(value, of_type)

    @staticmethod
    @override
    def to_list(value: TomlTypes, of_type: type[_T]) -> Iterator[_T]:
        result = cast("list[_T]", validate(value, cast("type[list[Any]]", GenericAlias(list, (of_type,)))))
        if inspect.isclass(of_type) and issubclass(of_type, Command):
            # a generated command list leaves gaps rather than compacting itself, so drop them here (see #3388)
            return iter([i for i in result if i])
        return iter(result)

    @staticmethod
    @override
    def to_dict(value: TomlTypes, of_type: tuple[type[_T], type[_V]]) -> Iterator[tuple[_T, _V]]:
        result = validate(value, cast("type[dict[Any, Any]]", GenericAlias(dict, of_type)))
        return iter(cast("dict[_T, _V]", result).items())

    @staticmethod
    @override
    def to_path(value: TomlTypes) -> Path:
        return StrConvert.to_path(TomlLoader.to_str(value))

    @staticmethod
    @override
    def to_str(value: TomlTypes) -> str:
        return validate(value, str)

    @staticmethod
    @override
    def to_command(value: TomlTypes) -> Command:
        if not (validated := validate(value, list[str])) or not (command := Command(args=validated)).args:
            msg = f"attempting to parse {validated!r} into a command failed"
            raise ValueError(msg)
        return command

    @staticmethod
    @override
    def to_env_list(value: TomlTypes) -> EnvList:
        if not isinstance(value, list):
            msg = f"env_list must be a list, got {type(value).__name__}"
            raise TypeError(msg)
        envs: list[str] = []
        for item in value:
            if isinstance(item, str):
                envs.append(item)
            elif isinstance(item, dict):
                if "product" in item:
                    if "prefix" in item:
                        msg = "env_list dict items cannot combine 'product' with 'prefix'"
                        raise TypeError(msg)
                    envs.extend(expand_product(item))
                else:
                    envs.extend(expand_factor_group(item))
            else:
                msg = (
                    f"env_list items must be strings, product dicts, range dicts, or labeled dicts, "
                    f"got {type(item).__name__}"
                )
                raise TypeError(msg)
        return EnvList(envs=envs)


__all__ = [
    "HandledError",
    "TomlLoader",
    "TomlTypes",
    "expand_factor_group",
    "extract_default",
    "extract_label",
]
