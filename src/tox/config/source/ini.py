"""Load."""

from __future__ import annotations

__lazy_modules__ = [
    "collections",
    "configparser",
    "itertools",
    "tox.config.loader.ini",
    "tox.config.loader.ini.factor",
    "tox.config.loader.section",
    "tox.config.types",
]

from collections import defaultdict
from configparser import ConfigParser
from configparser import Error as ConfigParserError
from functools import cached_property
from itertools import chain
from typing import TYPE_CHECKING

from tox.config.loader.ini import IniLoader
from tox.config.loader.ini.factor import find_envs
from tox.config.loader.section import Section
from tox.config.types import EnvList
from tox.util.typing_compat import override

from .api import Source
from .ini_section import CORE, PKG_ENV_PREFIX, TEST_ENV_PREFIX, IniSection

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from tox.config.loader.api import OverrideMap
    from tox.config.sets import ConfigSet, CoreConfigSet


class IniSource(Source):
    """Configuration sourced from a ini file (such as tox.ini).

    :param path: the path of the configuration file
    :param content: the parsed content of the file

    :var CORE_SECTION: the section that holds the tox settings

    """

    CORE_SECTION = CORE

    def __init__(self, path: Path, content: str | None = None) -> None:
        super().__init__(path)
        self._parser = ConfigParser(interpolation=None)
        if content is None:
            if not path.exists():
                raise ValueError
            content = path.read_text(encoding="utf-8-sig")
        else:
            content = content.removeprefix("\ufeff")
        try:
            self._parser.read_string(content, str(path))
        except ConfigParserError as exc:
            # configparser errors do not derive from ValueError, unlike tomllib ones, so translate them to let
            # config discovery report them as a handled error instead of leaking a traceback
            raise ValueError(exc) from exc

    @override
    def transform_section(self, section: Section) -> Section:
        return IniSection(section.prefix, section.name)

    @override
    def get_loader(self, section: Section, override_map: OverrideMap) -> IniLoader | None:
        # look up requested section name in the generative testenv mapping to find the real config source; the core
        # section is not an environment, so [testenv:{tox,a}] must not stand in for [tox]
        for key in [] if section.key == self.CORE_SECTION.key else self._section_mapping.get(section.name, []):
            if section.prefix is None or Section.from_key(key).prefix == section.prefix:
                break
        else:
            # if no matching section/prefix is found, use the requested section key as-is (for custom prefixes)
            key = section.key
        # overrides can target a section the file lacks, such as [tox] in a minimal tox.ini
        if self._parser.has_section(key) or section.key in override_map:
            return IniLoader(
                section=section,
                parser=self._parser,
                overrides=override_map.get(section.key, []),
                core_section=self.CORE_SECTION,
                section_key=key,
            )
        return None

    @cached_property
    def _section_mapping(self) -> defaultdict[str, list[str]]:
        # built from the headers rather than while listing environments: the provision environment and environments a
        # core setting refers to are configured before that listing ends, and would miss their generative section
        mapping: defaultdict[str, list[str]] = defaultdict(list)
        for section in self.sections():
            if section.is_test_env:
                for name in section.names:
                    mapping[name].append(section.key)
        return mapping

    @override
    def sections(self) -> Iterator[IniSection]:
        for section in self._parser.sections():
            yield IniSection.from_key(section)

    @override
    def get_core_section(self) -> Section:
        return self.CORE_SECTION

    @override
    def get_base_sections(self, base: list[str], in_section: Section) -> Iterator[Section]:
        for a_base in base:
            yield IniSection.from_key(a_base)
            if in_section.prefix is not None:  # no prefix specified, so this could imply our own prefix
                yield IniSection(in_section.prefix, a_base)

    @override
    def get_tox_env_section(self, item: str) -> tuple[Section, list[str], list[str]]:
        return (
            IniSection.test_env(item),
            [TEST_ENV_PREFIX],
            [PKG_ENV_PREFIX],
        )

    @override
    def envs(self, core_conf: CoreConfigSet) -> Iterator[str]:
        seen = set()
        for name in self._discover_tox_envs(core_conf):
            if name not in seen:
                seen.add(name)
                yield name

    def _discover_tox_envs(self, core_config: ConfigSet) -> Iterator[str]:
        def register_factors(envs: Iterable[str]) -> None:
            known_factors.update(chain.from_iterable(e.split("-") for e in envs))

        explicit = list(core_config.get("env_list", EnvList))
        yield from explicit
        known_factors: set[str] = set()
        register_factors(explicit)

        # discover all additional defined environments, including generative section headers
        for section in self.sections():
            if section.is_test_env:
                register_factors(section.names)
                yield from section.names
        # add all conditional markers that are not part of the explicitly defined sections
        for section in self.sections():
            if self._is_tox_section(section):
                yield from self._discover_from_section(section, known_factors)

    def _is_tox_section(self, section: IniSection) -> bool:
        if section.is_test_env or section == self.CORE_SECTION:
            return True
        if section.prefix != self.CORE_SECTION.prefix:
            return False
        return section.name == TEST_ENV_PREFIX or section.name.startswith(f"{TEST_ENV_PREFIX}{Section.SEP}")

    def _discover_from_section(self, section: IniSection, known_factors: set[str]) -> Iterator[str]:
        for value in self._parser[section.key].values():
            for env in find_envs(value):
                if set(env.split("-")) - known_factors:
                    yield env


__all__ = [
    "IniSource",
]
