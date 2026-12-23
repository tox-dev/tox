from __future__ import annotations

__lazy_modules__ = [
    "inspect",
    "tox.config.loader.convert",
    "tox.config.types",
    "types",
]

from inspect import isclass
from types import UnionType
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    TypeVar,
    Union,
    cast,
    get_args,
    get_origin,
)

from tox.config.loader.convert import matches_literal
from tox.config.types import Command, EnvList

if TYPE_CHECKING:
    from collections.abc import Callable

    from ._api import TomlTypes


T = TypeVar("T")


def validate(val: TomlTypes, of_type: type[T]) -> T:
    """Check that a TOML value has the given type.

    :param val: the value to check
    :param of_type: the type the value must have

    :returns: the value, cast to the type

    :raises TypeError: when the value does not have the type

    """  # simplint: ignore[function-docstring]  # existing public docs
    origin = get_origin(of_type)
    casting_to = origin or of_type.__class__
    type_args = get_args(of_type)
    msg = ""
    if casting_to in {list, set, frozenset, tuple}:
        msg = _validate_collection(val, casting_to, type_args)
    elif isclass(of_type) and issubclass(of_type, Command):
        validate(val, list[str])
    elif isclass(of_type) and issubclass(of_type, EnvList):
        # validation is performed by TomlLoader.to_env_list
        pass
    elif casting_to in {dict, dict}:
        msg = _validate_dict(val, type_args[0], type_args[1])
    elif casting_to in {Union, UnionType}:
        msg = _validate_union(val, type_args)
    elif casting_to in {Literal, type(Literal)}:
        if not matches_literal(val, type_args):
            msg = f"{_describe(val)} is not one of literal {','.join(repr(item) for item in type_args)}"
    else:
        target_type = origin or of_type
        if (target_type is int and isinstance(val, bool)) or not isinstance(val, target_type):
            msg = _validate_instance(val, target_type)
    if msg:
        raise TypeError(msg)
    return cast("T", val)


def _validate_collection(val: TomlTypes, collection_type: type, type_args: tuple[Any, ...]) -> str:
    if collection_type is list:
        return _validate_list(val, type_args[0])
    if collection_type in {set, frozenset}:
        return _validate_set(val, collection_type, type_args[0])
    return _validate_tuple(val, type_args)


def _validate_list(val: TomlTypes, entry_type: type) -> str:
    if not isinstance(val, list):
        return f"{_describe(val)} is not list"
    for va in val:
        validate(va, entry_type)
    return ""


def _validate_set(val: TomlTypes, set_type: type[set[Any] | frozenset[Any]], entry_type: type) -> str:
    if not isinstance(val, set_type):
        return f"{_describe(val)} is not {set_type.__name__}"
    for item in val:
        validate(item, entry_type)
    return ""


_VARIADIC_TUPLE_ARGS_LEN = 2


def _validate_tuple(val: TomlTypes, entry_types: tuple[Any, ...]) -> str:
    if not isinstance(val, tuple):
        return f"{_describe(val)} is not tuple"
    if not entry_types:
        return ""
    if len(entry_types) == _VARIADIC_TUPLE_ARGS_LEN and entry_types[1] is Ellipsis:
        for item in val:
            validate(item, entry_types[0])
        return ""
    if len(val) != len(entry_types):
        return f"{_describe(val)} does not have length {len(entry_types)}"
    for item, entry_type in zip(val, entry_types, strict=True):
        validate(item, entry_type)
    return ""


def _validate_dict(val: TomlTypes, key_type: type, value_type: type) -> str:
    if not isinstance(val, dict):
        return f"{_describe(val)} is not dictionary"
    for key in val:
        validate(key, key_type)
    for item in val.values():
        validate(item, value_type)
    return ""


def _validate_union(val: TomlTypes, args: tuple[type, ...]) -> str:
    for arg in args:
        try:
            validate(val, arg)
        except TypeError:
            continue
        return ""
    return f"{_describe(val)} is not union of {', '.join(a.__name__ for a in args)}"


def _describe(value: TomlTypes) -> str:
    # Substitution can put secret text in values.
    if value is None or isinstance(value, (bool, int, float)):
        return repr(value)
    if isinstance(value, str):
        return "value of type 'str'"
    return f"value of type {type(value).__name__!r}"


def _validate_instance(val: TomlTypes, of_type: type[T]) -> str:
    if issubclass(of_type, (bool, str, int)) or (issubclass(of_type, float) and isinstance(val, bool)):
        fail = True
    else:
        try:
            cast("Callable[[TomlTypes], object]", of_type)(val)
            fail = False
        except Exception:  # ruff:ignore[catch-exception-or-base-exception]  # failure must not stop run
            fail = True
    return f"{_describe(val)} is not of type {of_type.__name__!r}" if fail else ""


__all__ = [
    "validate",
]
