from __future__ import annotations

__lazy_modules__ = [
    "pathlib",
    "tox.config.types",
    f"{__spec__.parent}.section",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.str_convert",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from tox.config.types import Command, EnvList
from tox.util.typing_compat import override

from .api import Loader
from .section import Section
from .str_convert import StrConvert

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from typing import Protocol, TypeVar

    from tox.config.main import Config

    _Item = TypeVar("_Item")

    class _Iterate(Protocol):
        def __call__(self, values: Iterable[_Item], /) -> Iterator[_Item]: ...


class MemoryLoader(Loader[object]):
    """Loads configuration directly from data in memory.

    :param kwargs: the configuration values, keyed by name

    :var raw: the configuration values as set in memory

    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(Section(prefix="<memory>", name=str(id(self))), [])
        self.raw: dict[str, Any] = {  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
            **kwargs
        }

    @override
    def load_raw(
        self, key: str, conf: Config | None, env_name: str | None
    ) -> object:  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
        return self.raw[key]

    @override
    def found_keys(self) -> set[str]:
        return set(self.raw.keys())

    @staticmethod
    @override
    def to_bool(value: Any) -> bool:
        return bool(value)

    @staticmethod
    @override
    def to_str(value: Any) -> str:
        return str(value)

    @staticmethod
    @override
    def to_list(
        value: Any,
        of_type: type[Any],  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
    ) -> Iterator[Any]:  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
        return _ITERATE(value)

    @staticmethod
    @override
    def to_set(
        value: Any,
        of_type: type[Any],  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
    ) -> Iterator[Any]:  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
        return _ITERATE(value)

    @staticmethod
    @override
    def to_dict(
        value: Any,
        of_type: tuple[
            type[Any], type[Any]  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
        ],
    ) -> Iterator[tuple[Any, Any]]:  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
        return _ITERATE(value.items())

    @staticmethod
    @override
    def to_path(value: Any) -> Path:
        return Path(value)

    @staticmethod
    @override
    def to_command(
        value: Any,
    ) -> Command:
        if isinstance(value, Command):
            return value
        if isinstance(value, str):
            return StrConvert.to_command(value)
        msg = f"command expected Command or str, got {type(value).__name__}: {value!r}"
        raise TypeError(msg)

    @staticmethod
    @override
    def to_env_list(
        value: Any,
    ) -> EnvList:
        if isinstance(value, EnvList):
            return value
        if isinstance(value, str):
            return StrConvert.to_env_list(value)
        msg = f"env_list expected EnvList or str, got {type(value).__name__}: {value!r}"
        raise TypeError(msg)


# With an Any argument, mypy 2.5 infers Any from the overloaded built-in iter.
_ITERATE: Final[_Iterate] = iter


__all__ = [
    "MemoryLoader",
]
