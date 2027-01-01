"""A tox run environment that handles the Python language."""

from __future__ import annotations

__lazy_modules__ = [
    "functools",
    "itertools",
    "logging",
    "packaging.markers",
    "packaging.utils",
    "pathlib",
    "python_discovery",
    "tox.config.types",
    "tox.execute",
    "tox.report",
    "tox.session.cmd.run.single",
    "tox.tox_env.errors",
    f"{__spec__.parent}.dependency_groups",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.extras",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.package",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.pip.req_file",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.pylock",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import logging
from abc import ABC
from functools import partial
from itertools import starmap
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, TypeAlias, get_args

from packaging.markers import default_environment
from packaging.utils import canonicalize_name
from python_discovery import PythonInfo as DiscoveredPythonInfo

from tox.config.types import Command
from tox.execute import Outcome
from tox.report import HandledError
from tox.session.cmd.run.single import run_command_set
from tox.tox_env.errors import Fail, Recreate, Skip
from tox.tox_env.runner import RunToxEnv
from tox.util.typing_compat import override

from .api import Python, add_skip_missing_interpreters_to_core, add_skip_missing_interpreters_to_env
from .dependency_groups import resolve as resolve_dependency_groups
from .extras import resolve_extras_static
from .package import PythonPathPackageWithDeps
from .pip.req_file import PythonDeps
from .pylock import Pylock

PackageType: TypeAlias = Literal[
    "wheel", "sdist", "sdist-wheel", "editable", "editable-legacy", "deps-only", "skip", "external"
]
"""Package installation modes tox itself supports; subclasses may define additional ones."""


if TYPE_CHECKING:
    from typing_extensions import TypeIs

    from tox.config.sets import EnvConfigSet
    from tox.tox_env.api import ToxEnvCreateArgs
    from tox.tox_env.package import Package


class PythonRun(Python, RunToxEnv, ABC):
    """The base of the tox environments that run commands with a python interpreter.

    :param create_args: the arguments the environment is created with

    """

    def __init__(self, create_args: ToxEnvCreateArgs) -> None:
        super().__init__(create_args)

    @override
    def register_config(self) -> None:
        super().register_config()
        root = self.core["toxinidir"]
        self.conf.add_config(
            keys=["deps"],
            of_type=PythonDeps,
            factory=partial(PythonDeps.factory, root, environment_provider=lambda: self.environment_variables),
            default=PythonDeps("", root),
            desc="python dependencies with optional version specifiers, as specified by PEP-440",
        )
        self.conf.add_config(
            keys=["dependency_groups"],
            of_type=set[str],
            default=set(),
            desc="dependency groups to install of the target package",
            post_process=_normalize_extras,
        )
        self.conf.add_config(
            keys=["extras"],
            of_type=set[str],
            default=set(),
            desc="extras to install of the target package",
            post_process=_normalize_extras,
        )

        def _validate_pylock_not_with_deps(value: str) -> str:
            if value and self.conf["deps"].as_root_args:
                msg = "cannot use both 'deps' and 'pylock' in the same environment"
                raise Fail(msg)
            return value

        self.conf.add_config(
            keys=["pylock"],
            of_type=str,
            default="",
            desc="PEP 751 pylock.toml lock file path to install locked dependencies from",
            post_process=_validate_pylock_not_with_deps,
        )
        self.conf.add_config(
            keys=["extra_setup_commands"],
            of_type=list[Command],
            default=[],
            desc="commands to execute after setup (deps and package install) but before test commands",
        )
        add_skip_missing_interpreters_to_core(self.core, self.options)
        add_skip_missing_interpreters_to_env(self.conf, self.core, self.options)

    @override
    def _register_package_conf(self) -> bool:
        # provision package type
        desc = f"package installation mode - {' | '.join(i for i in self._package_types)} "
        if not super()._register_package_conf():
            self.conf.add_constant(["package"], desc, "skip")
            return False
        if getattr(self.options, "install_pkg", None) is not None:
            self.conf.add_constant(["package"], desc, "external")
        else:
            self.conf.add_config(
                keys=["use_develop", "usedevelop"],
                desc="use develop mode",
                default=False,
                of_type=bool,
            )
            if self.conf["use_develop"] or getattr(self.options, "develop", False):
                self.conf.add_constant(["package"], desc, "editable")
            else:
                self.conf.add_config(keys="package", of_type=str, default=lambda *_: self.default_pkg_type, desc=desc)

        return self.pkg_type != "skip"

    @property
    def _package_types(self) -> tuple[str, ...]:
        # tuple[str, ...] rather than tuple[PackageType, ...] so subclasses can add their own package types
        return get_args(PackageType)

    @property
    def default_pkg_type(self) -> str:
        """The package type the environment uses when none is configured, ``sdist``."""
        return "sdist"

    @property
    def pkg_type(self) -> str:
        """The package type the environment uses, from its configuration.

        :raises tox.report.HandledError: when the configured package type is not one of the supported types

        """
        pkg_type = self.conf.get("package", str)
        if pkg_type not in self._package_types:
            msg = f"invalid package config type {pkg_type} requested, must be one of {', '.join(self._package_types)}"
            raise HandledError(msg)
        return pkg_type

    @override
    def _setup_pkg(self) -> None:
        if self.pkg_type == "deps-only":
            self._install_package_deps_only()
            return
        super()._setup_pkg()

    def _install_package_deps_only(self) -> None:
        extras = self.conf.get("extras", set[str])
        package_env = self.package_env
        assert package_env is not None  # ruff:ignore[assert]  # invariant, narrows type
        # the packaging environment can set its own package_root, read the dependencies declared there
        if (deps := resolve_extras_static(package_env.conf.get("package_root", Path), extras)) is None:
            with package_env.display_context(self._has_display_suspended):
                deps = package_env.load_deps_for_env(self.conf)
        if deps and not self.options.package_only:
            self._install(deps, PythonRun.__name__, "package_deps")

    @override
    def _setup_env(self) -> None:
        super()._setup_env()
        if getattr(self.options, "skip_env_install", False):
            logging.warning("skip installing dependencies and package")
            return
        pkg_type: Final[str] = "skip" if self.package_env is None else self.pkg_type
        # a full install leaves its record under the run environment, with the key package when an installer such as
        # tox-uv installs the project itself; a deps-only install leaves it under this class
        full: Final[tuple[tuple[str, str], ...]] = (
            (RunToxEnv.__name__, "package_deps"),
            (RunToxEnv.__name__, "package"),
        )
        records: Final[dict[str, tuple[tuple[str, str], ...]]] = {
            "skip": (*full, (PythonRun.__name__, "package_deps")),
            "deps-only": full,
        }
        keeps_package: Final[bool] = getattr(self.options, "package_only", False) or getattr(
            self.options, "skip_pkg_install", False
        )
        if not keeps_package and any(starmap(self.cache.has, records.get(pkg_type, ()))):
            msg = f"package changed to {pkg_type}"
            raise Recreate(msg)
        if self.conf["pylock"]:
            self._install_pylock()
        else:
            self._install_deps()
            self._install_dependency_groups()

    def _install_pylock(self) -> None:
        pylock_path = self.conf.get("pylock", str)
        if not (path := self.core.get("package_root", Path) / pylock_path).exists():
            msg = f"pylock file {pylock_path!r} not found at {path}"
            raise Fail(msg)
        marker_env: Final[dict[str, str]] = self._target_marker_environment()
        extras = self.conf.get("extras", set[str])
        groups = self.conf.get("dependency_groups", set[str])
        pylock = Pylock(path=path, extras=frozenset(extras), groups=frozenset(groups), marker_env=marker_env)
        self._install(pylock, PythonRun.__name__, "pylock")

    def _target_marker_environment(self) -> dict[str, str]:
        if (discovered := self.base_python.marker_environment) is None:
            python: Final[Path] = self.env_python()
            interpreter: Final[DiscoveredPythonInfo | None] = DiscoveredPythonInfo.from_exe(
                str(python), raise_on_error=False, resolve_to_host=False, env=self._discovery_env()
            )
            if interpreter is None:
                msg = f"failed to determine the marker environment of {python}"
                raise Fail(msg)
            discovered = interpreter.marker_environment
        if not self._is_marker_environment(discovered):
            msg = f"failed to determine the marker environment of {self.env_python()}: incomplete or invalid data"
            raise Fail(msg)
        return discovered

    @staticmethod
    def _is_marker_environment(value: object) -> TypeIs[dict[str, str]]:
        return (
            isinstance(value, dict)
            and value.keys() == default_environment().keys()
            and all(isinstance(item, str) for item in value.values())
        )

    def _install_deps(self) -> None:
        self._install(self.conf.get("deps", PythonDeps), PythonRun.__name__, "deps")

    def _install_dependency_groups(self) -> None:
        if groups := self.conf.get("dependency_groups", set[str]):
            requirements = resolve_dependency_groups(self.core.get("package_root", Path), groups)
            self._install(list(requirements), PythonRun.__name__, "dependency-groups")
        elif self.cache.has(PythonRun.__name__, "dependency-groups"):
            self._install([], PythonRun.__name__, "dependency-groups")

    @override
    def _setup_with_env(self) -> None:
        super()._setup_with_env()
        self._run_extra_setup_commands()

    def _run_extra_setup_commands(self) -> None:
        if not self.conf.get("extra_setup_commands", list[Command]):
            return
        chdir = self.conf.get("change_dir", Path)
        chdir.mkdir(exist_ok=True, parents=True)
        ignore_errors = self.conf.get("ignore_errors", bool)
        outcomes: list[Outcome] = []
        exit_code = run_command_set(self, "extra_setup_commands", chdir, ignore_errors, outcomes)
        if exit_code != Outcome.OK and not ignore_errors:
            msg = "extra_setup_commands failed"
            raise Fail(msg)

    @override
    def _build_packages(self) -> list[Package]:
        package_env = self.package_env
        assert package_env is not None  # ruff:ignore[assert]  # invariant, narrows type
        with package_env.display_context(self._has_display_suspended):
            try:
                packages = package_env.perform_packaging(self.conf)
            except Skip as exception:
                msg = f"{exception.args[0]} for package environment {package_env.conf['env_name']}"
                raise Skip(msg) from exception
        if not self.options.package_only:
            for package in packages:
                if isinstance(package, PythonPathPackageWithDeps) and package.version_constraints is not None:
                    version, requirements = package.version_constraints
                    requirements.validate(version, self.conf.get("extras", set[str]), self._target_marker_environment)
        return packages


def _normalize_extras(values: set[str]) -> set[str]:
    # although _ and . is allowed this will be normalized during packaging to -
    # https://packaging.python.org/en/latest/specifications/dependency-specifiers/#grammar
    return {canonicalize_name(v) for v in values}


def add_extras_to_env(conf: EnvConfigSet) -> None:
    """Add the ``extras`` setting to the configuration of an environment.

    :param conf: the configuration of the environment

    """
    conf.add_config(
        keys=["extras"],
        of_type=set[str],
        default=set(),
        desc="extras to install of the target package",
        post_process=_normalize_extras,
    )


__all__ = [
    "PackageType",
    "PythonRun",
    "add_extras_to_env",
    "add_skip_missing_interpreters_to_core",
    "add_skip_missing_interpreters_to_env",
]
