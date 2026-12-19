"""Apply value substitution (replacement) on tox strings."""

from __future__ import annotations

__lazy_modules__ = [
    "configparser",
    "re",
    "tox.config.loader.api",
    "tox.config.loader.stringify",
    "tox.config.of_type",
    "tox.config.sets",
    "tox.config.source.ini_section",
    "tox.config.types",
    "tox.tox_env.python.pip.req_file",
]

import re
from configparser import SectionProxy
from functools import cache
from re import Pattern
from typing import TYPE_CHECKING, Final

from tox.config.loader.api import apply_overrides_to_raw
from tox.config.loader.replacer import ConfigDefault, HostText, RawText, ReplaceReference, quote_args
from tox.config.loader.stringify import stringify_reference
from tox.config.of_type import ConfigDynamicDefinition
from tox.config.sets import EnvConfigSet
from tox.config.source.ini_section import PKG_ENV_PREFIX, TEST_ENV_PREFIX
from tox.config.types import InstallCommand, InstallCommandText, InstallPlaceholder
from tox.tox_env.python.pip.req_file import PythonConstraints, PythonDeps
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tox.config.loader.api import ConfigLoadArgs
    from tox.config.main import Config
    from tox.config.sets import ConfigSet

    from . import IniLoader


class ReplaceReferenceIni(ReplaceReference):
    """Resolve the replacement references of an ini value against the ini file and the configuration.

    :param conf: the global config
    :param loader: the ini loader the value was read with
    :param command: whether the value is a command, where a referenced requirement has to stay one argument

    """

    def __init__(self, conf: Config, loader: IniLoader, *, command: bool) -> None:
        self.conf = conf
        self.loader = loader
        self.command = command

    @override
    def __call__(self, value: str, conf_args: ConfigLoadArgs) -> str | ConfigDefault | None:
        if match := _replace_ref(self.loader.section.prefix or self.loader.section.name).match(value):
            settings = match.groupdict()

            key = settings["key"]
            if settings["section"] is None and settings["full_env"]:
                settings["section"] = settings["full_env"]

            try:
                return self._load_from_sources(settings, key, conf_args)
            except KeyError:  # if the lookup failed replace - else keep
                # Missing references may be factor expressions such as {py39,py38}-{,b}.
                if (default := settings["default"]) is None:
                    return None
                start = match.start("default")
                if isinstance(value, HostText):
                    # A colon from a host value never starts the default.
                    if (colon := value.find_config(":", start - 1)) == -1:
                        return None
                    start = colon + 1
                    default = value.fragment(start, match.end("default"))
                return ConfigDefault(text=default, start=start, start_is_offset=True)
        return None

    def _load_from_sources(self, settings: dict[str, str | None], key: str, conf_args: ConfigLoadArgs) -> str:
        for src in self._config_value_sources(settings["env"], settings["section"], conf_args.env_name):
            try:
                if isinstance(src, SectionProxy):
                    return self._section_proxy_value(src, key, conf_args)
                if isinstance(src, EnvConfigSet) and key in {"set_env", "setenv"}:
                    return src.set_env_lines(conf_args.chain)
                loaded = src.load(key, conf_args.chain)
                if self.command and key == "install_command" and isinstance(loaded, InstallCommand):
                    # keep the {opts}/{packages} slots typed when an install command is referenced from another section
                    return InstallCommandText(
                        " ".join(
                            InstallCommandText.encode_fragment(InstallPlaceholder(str(arg)))
                            if str(arg) in InstallPlaceholder.VALUES
                            else quote_args([str(arg)])
                            for arg in loaded.args
                        )
                    )
                return stringify_reference(loaded, constant=src.is_constant(key), glob_pattern=conf_args.glob_pattern)
            except KeyError:  # if fails, keep trying maybe another source can satisfy
                pass
        raise KeyError(key)

    def _config_value_sources(
        self, env: str | None, section: str | None, current_env: str | None
    ) -> Iterator[SectionProxy | ConfigSet]:
        if section is None:
            # if no section specified perhaps it's an unregistered config:
            # 1. try first from core conf
            yield self.conf.core
            # 2. and then fallback to our own environment
            if current_env is not None:
                yield self.conf.get_env(current_env, package=None)
            return

        # if there's a section, special handle the core section
        if section == self.loader.core_section.name:
            yield self.conf.core  # try via registered configs
        # prefer raw section values so substitutions resolve in the calling env's context
        if (proxy := self.loader.get_section(section)) is not None:
            yield proxy
        # fallback to the env's ConfigSet for registered-only keys
        if env is not None and env in self.conf:
            yield self.conf.get_env(env, package=None)

    def _section_proxy_value(self, src: SectionProxy, key: str, conf_args: ConfigLoadArgs) -> str:
        text: Final[str] = self._resolve_section_proxy(src, key, conf_args)
        if self.command and (definition := self._requirement_definition(key, conf_args.env_name)) is not None:
            # a command splits raw text again, so the requirements are built first and each stays one argument
            return stringify_reference(
                self.loader.build(key, definition.of_type, definition.factory, self.conf, text, conf_args),
                constant=False,
            )
        return RawText(text)

    def _resolve_section_proxy(self, src: SectionProxy, key: str, args: ConfigLoadArgs) -> str:
        # Resolve a key from a SectionProxy, returning empty string when factor filtering empties the value.
        names = self._key_names(src.name, key, args.env_name)
        section_overrides = self.conf.overrides.get(src.name, [])
        # grouped by name, main name first, as Loader.load applies them
        overrides = [entry for name in names for entry in section_overrides if entry.key == name]
        set_env_override = "set_env" in names and bool(overrides)
        raw = src[next((name for name in names if name in src), key)]
        try:
            processed = self.loader.process_raw(self.conf, args.env_name, raw)
        except KeyError:
            # Factor filtering can empty an existing section value.
            processed = ""
        if not set_env_override:
            # Fold after processing: override text is literal, like on the direct path, so a #sha256= pin survives.
            folded = processed
            for name in names:
                folded = apply_overrides_to_raw(overrides, name, folded)
            return folded if processed else folded.removeprefix("\n")
        args = args.copy()
        args.chain.append(f"{src.name}.{key}")
        return self.loader.set_env_reference(processed, overrides, self.conf, args).config.lines()

    def _key_names(self, section: str, key: str, env_name: str | None) -> tuple[str, ...]:
        # match any name the referencing environment's type defines (set_env, setenv); [tox] aliases resolve earlier
        if section.partition(":")[0] not in {TEST_ENV_PREFIX, PKG_ENV_PREFIX}:
            return (key,)
        # get_env would create a set of the wrong type while a package environment's base is still loading
        if env_name is None or (env := self.conf._env_to_conf_set.get(env_name)) is None:  # ruff:ignore[private-member-access]  # read without creating
            return (key,)
        for definition in env.get_configs():
            if key in definition.keys:
                return tuple(definition.keys)
        return (key,)

    def _requirement_definition(
        self, key: str, env_name: str | None
    ) -> ConfigDynamicDefinition[PythonDeps | PythonConstraints] | None:
        if env_name is None:
            return None
        for definition in self.conf.get_env(env_name, package=None).get_configs():
            if (
                key in definition.keys
                and isinstance(definition, ConfigDynamicDefinition)
                and definition.of_type in {PythonDeps, PythonConstraints}
            ):
                return definition
        return None


@cache
def _replace_ref(env: str | None) -> Pattern[str]:
    return re.compile(
        rf"""
    (\[(?P<full_env>{re.escape(env or ".*")}(:(?P<env>[^]]+))?|(?P<section>[.:\w-]+))])?
    (?P<key>[-a-zA-Z0-9_]+) # key
    (:(?P<default>.*))? # default value
    $
""",
        re.VERBOSE,
    )


__all__ = [
    "ReplaceReferenceIni",
]
