"""Load from a pyproject.toml file, native format."""

from __future__ import annotations

__lazy_modules__ = [
    "itertools",
    "tomllib",
    "tox.config.loader.toml",
    "tox.config.types",
    "tox.report",
]

import tomllib
from itertools import product
from typing import TYPE_CHECKING, Any, Final, cast

from tox.config.loader.section import Section
from tox.config.loader.toml import (
    TomlLoader,
    expand_factor_group,
    extract_default,
    extract_label,
)
from tox.config.types import EnvList, FactorGroup, MissingRequiredConfigKeyError
from tox.report import HandledError
from tox.util.typing_compat import override

from .api import Source

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from tox.config.loader.api import Loader, OverrideMap
    from tox.config.loader.toml import TomlTypes
    from tox.config.sets import CoreConfigSet


class TomlSection(Section):
    """A section of the ``tool.tox`` table of a ``pyproject.toml`` file.

    :var SEP: the separator of the parts of a dotted key
    :var PREFIX: the parts of the key path the table lives under
    :var ENV: the key of the table with the environment definitions
    :var ENV_BASE: the key of the table with the base environment definitions
    :var RUN_ENV_BASE: the key of the table with the base run environment definitions
    :var PKG_ENV_BASE: the key of the table with the base packaging environment definitions

    """

    SEP: str = "."
    PREFIX: tuple[str, ...]
    ENV: Final[str] = "env"
    ENV_BASE: Final[str] = "env_base"
    RUN_ENV_BASE: Final[str] = "env_run_base"
    PKG_ENV_BASE: Final[str] = "env_pkg_base"

    @classmethod
    def test_env(cls, name: str) -> TomlSection:
        """Get the section of a tox environment.

        :param name: the name of the environment

        :returns: the section of the environment

        """
        return cls(cls.env_prefix(), name)

    @classmethod
    def env_prefix(cls) -> str:
        """Get the dotted prefix of the tox environment tables.

        :returns: the prefix

        """
        return cls.SEP.join((*cls.PREFIX, cls.ENV))

    @classmethod
    def env_base(cls, name: str) -> TomlSection:
        """Get the section of a base environment definition.

        :param name: the name of the base environment

        :returns: the section of the base environment

        """
        return cls(cls.env_base_prefix(), name)

    @classmethod
    def env_base_prefix(cls) -> str:
        """Get the dotted prefix of the base environment tables.

        :returns: the prefix

        """
        return cls.SEP.join((*cls.PREFIX, cls.ENV_BASE))

    @property
    def keys(self) -> Iterable[str]:
        # Build keys from prefix + name directly, preserving dots in names (e.g. env "py3.11").
        """The parts of the dotted key path of the section, relative to the global prefix."""
        prefix, name = self._prefix, self._name
        if prefix is None and not name:
            return []
        parts: list[str] = prefix.split(self.SEP) if prefix else []
        if self.PREFIX and len(parts) >= len(self.PREFIX) and tuple(parts[: len(self.PREFIX)]) == self.PREFIX:
            parts = parts[len(self.PREFIX) :]  # strip global PREFIX (e.g. ("tool", "tox"))
        if name:
            parts.append(name)
        return parts

    @classmethod
    def core_prefix(cls) -> str:
        """Get the dotted prefix of the core table.

        :returns: the prefix

        """
        return cls.SEP.join(cls.PREFIX)

    @classmethod
    def package_env_base(cls) -> str:
        """Get the dotted key of the packaging environment base table.

        :returns: the key

        """
        return cls.SEP.join((*cls.PREFIX, cls.PKG_ENV_BASE))

    @classmethod
    def run_env_base(cls) -> str:
        """Get the dotted key of the run environment base table.

        :returns: the key

        """
        return cls.SEP.join((*cls.PREFIX, cls.RUN_ENV_BASE))


class TomlPyProjectSection(TomlSection):
    """A section of the ``tool.tox`` table of a ``pyproject.toml`` file.

    :var PREFIX: the parts of the key path the ``tool.tox`` table lives under

    """  # simplint: ignore[function-docstring] existing section docs

    PREFIX = ("tool", "tox")


class TomlPyProject(Source):
    """Configuration sourced from a pyproject.toml files.

    :param path: the path of the ``pyproject.toml`` file

    :var FILENAME: the name of the file, ``pyproject.toml``

    """

    FILENAME = "pyproject.toml"
    _Section: type[TomlSection] = TomlPyProjectSection

    def __init__(self, path: Path) -> None:
        if not path.exists():
            raise ValueError
        self._content = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        self._our_content = self._content
        for key in self._Section.PREFIX:
            step = self._our_content.get(key)
            if not isinstance(step, dict):  # a missing key or a scalar where a table is required: not for us
                raise MissingRequiredConfigKeyError(path)
            self._our_content = step
        if set(self._our_content.keys()) <= {"legacy_tox_ini"}:  # an empty stub or a legacy pointer holds no config
            raise MissingRequiredConfigKeyError(path)
        # a list of names declares environments without settings of their own
        if not isinstance(env := self._our_content.get(self._Section.ENV, {}), dict | list):
            key = self._Section.SEP.join((*self._Section.PREFIX, self._Section.ENV))
            msg = f"{key} must be a table or a list of names, is {env.__class__.__name__!r}"
            raise HandledError(msg)
        env_base = self._our_content.get(self._Section.ENV_BASE, {})
        if not isinstance(env_base, dict):
            msg = f"{self._Section.ENV_BASE} must be a table"
            raise HandledError(msg)
        try:
            self._env_base_generated, self._env_base_labels = _build_env_base_map(env_base)
            self._factor_labels: Final[dict[str, FactorGroup]] = {
                name: group for labels in self._env_base_labels.values() for name, group in labels.items()
            }
            self._env_list_labels: Final[dict[str, FactorGroup]] = _extract_env_list_labels(
                self._our_content.get("env_list")
            )
        except TypeError as exc:
            raise HandledError(str(exc)) from exc
        self._factor_labels.update(self._env_list_labels)
        super().__init__(path)

    @override
    def get_core_section(self) -> Section:
        return self._Section(prefix=None, name="")

    def factor_labels(self, env_name: str | None) -> dict[str, FactorGroup]:
        """Get the factor labels defined for an environment.

        :param env_name: the environment name, ``None`` for the core configuration

        :returns: the factor labels

        """
        if env_name in self._env_base_generated:
            return {**self._env_list_labels, **self._env_base_labels[self._env_base_generated[env_name]]}
        return self._factor_labels

    @override
    def transform_section(self, section: Section) -> Section:
        return self._Section(section.prefix, section.name)

    @override
    def get_loader(
        self, section: Section, override_map: OverrideMap
    ) -> Loader[Any] | None:  # simplint: ignore[imprecise-annotation]  # loaders read raw values of any type
        current: TomlTypes = self._our_content
        sec = cast("TomlSection", section)
        for key in sec.keys:
            if not isinstance(current, dict) or key not in current:
                if section.key not in override_map:
                    return None
                current = {}  # overrides can target a table the file lacks, such as an env without its own table
                break
            current = current[key]
        if not isinstance(current, dict):
            msg = f"{sec.key} must be a table, is {current.__class__.__name__!r}"
            raise HandledError(msg)
        is_core = section.prefix is None
        is_env_base = not is_core and sec.prefix == self._Section.env_base_prefix()
        unused_exclude: set[str] = set()
        if is_core:
            unused_exclude = {sec.ENV, sec.ENV_BASE, sec.RUN_ENV_BASE, sec.PKG_ENV_BASE}
        elif is_env_base:
            unused_exclude = {"factors"}
        return TomlLoader(
            section=section,
            overrides=override_map.get(section.key, []),
            content=current,
            root_content=self._content,
            unused_exclude=unused_exclude,
        )

    @override
    def envs(self, core_conf: CoreConfigSet) -> Iterator[str]:
        yield from core_conf.get("env_list", EnvList)
        yield from [section.name for section in self.sections()]
        yield from self._env_base_generated

    @override
    def sections(self) -> Iterator[Section]:
        # iterating a table gives its keys, but a list of names is tolerated too, hence the Iterable cast
        for env_name in cast("Iterable[object]", self._our_content.get(self._Section.ENV, {})):
            if not isinstance(env_name, str):
                msg = f"Environment key must be string, got {env_name!r}"
                raise HandledError(msg)
            yield self._Section.test_env(env_name)

    @override
    def get_base_sections(self, base: list[str], in_section: Section) -> Iterator[Section]:
        core_prefix = self._Section.core_prefix()
        strip = f"{core_prefix}{self._Section.SEP}" if core_prefix else ""
        env_base_dot = f"{self._Section.env_base_prefix()}{self._Section.SEP}"
        for entry in base:
            if entry.startswith(env_base_dot):
                yield self._Section.env_base(entry[len(env_base_dot) :])
            else:
                yield self._Section(prefix=core_prefix or None, name=entry.removeprefix(strip))
                if in_section.prefix is not None:
                    yield self._Section(prefix=in_section.prefix, name=entry)

    @override
    def get_tox_env_section(self, item: str) -> tuple[Section, list[str], list[str]]:
        if base_name := self._env_base_generated.get(item):
            return (
                self._Section.test_env(item),
                [self._Section.env_base_prefix() + self._Section.SEP + base_name, self._Section.run_env_base()],
                [self._Section.package_env_base()],
            )
        return (
            self._Section.test_env(item),
            [self._Section.run_env_base()],
            [self._Section.package_env_base()],
        )


def _build_env_base_map(
    env_base_content: dict[str, TomlTypes],
) -> tuple[dict[str, str], dict[str, dict[str, FactorGroup]]]:
    result: Final[dict[str, str]] = {}
    all_labels: Final[dict[str, dict[str, FactorGroup]]] = {}
    for base_name, config in env_base_content.items():
        if not isinstance(config, dict):
            msg = f"env_base.{base_name} must be a table"
            raise HandledError(msg)
        factors_raw = config.get("factors")
        if factors_raw is None:
            msg = f"env_base.{base_name} requires a 'factors' key; use [env.{base_name}] for single environments"
            raise HandledError(msg)
        if not isinstance(factors_raw, list):
            msg = f"env_base.{base_name}.factors must be a list, got {type(factors_raw).__name__}"
            raise HandledError(msg)
        base_labels: dict[str, FactorGroup] = {}
        all_labels[base_name] = base_labels
        if factors_raw and isinstance(factors_raw[0], list | dict):
            groups: list[FactorGroup] = []
            for idx, raw_group in enumerate(factors_raw):
                values = expand_factor_group(raw_group)
                group = FactorGroup(values=values, default=extract_default(raw_group, values))
                groups.append(group)
                base_labels[str(idx)] = group
                if (label := extract_label(raw_group)) is not None:
                    base_labels[label] = group
            names = [_record_combo(groups, combo, prefix=base_name) for combo in product(*(g.values for g in groups))]
        else:
            names = [f"{base_name}-{f}" for f in factors_raw]
        for name in names:
            result[name] = base_name
    return result, all_labels


def _record_combo(groups: list[FactorGroup], combo: tuple[str, ...], *, prefix: str | None) -> str:
    # remember which value each group took, as the same factor can appear in more than one group
    name: Final[str] = "-".join(combo if prefix is None else (prefix, *combo))
    for group, value in zip(groups, combo, strict=True):
        group.env_values[name] = value
    return name


def _extract_env_list_labels(env_list_raw: TomlTypes) -> dict[str, FactorGroup]:
    if not isinstance(env_list_raw, list):
        return {}
    labels: dict[str, FactorGroup] = {}
    for item in env_list_raw:
        if not isinstance(item, dict):
            continue
        if "product" in item:
            raw_groups = item["product"]
            if not isinstance(raw_groups, list):
                continue
            groups: list[FactorGroup] = []
            for idx, raw_group in enumerate(raw_groups):
                values = expand_factor_group(raw_group)
                group = FactorGroup(values=values, default=extract_default(raw_group, values))
                groups.append(group)
                labels[str(idx)] = group
                if (label := extract_label(raw_group)) is not None:
                    labels[label] = group
            for combo in product(*(group.values for group in groups)):
                _record_combo(groups, combo, prefix=None)
        elif (label := extract_label(item)) is not None:
            values = expand_factor_group(item)
            labels[label] = FactorGroup(values=values, default=extract_default(item, values))
    return labels


__all__ = [
    "TomlPyProject",
    "TomlSection",
]
