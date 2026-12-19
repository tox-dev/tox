"""A tox build environment that handles Python packages."""

from __future__ import annotations

__lazy_modules__ = [
    "packaging.markers",
    "packaging.requirements",
    "packaging.utils",
    "tox.tox_env.errors",
    f"{__spec__.parent}.virtual_env.package.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, cast

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tox.tox_env.errors import Fail, Skip
from tox.tox_env.package import PackageToxEnv, PathPackage
from tox.util.typing_compat import override

from .api import NoInterpreter, Python, add_skip_missing_interpreters_to_core, add_skip_missing_interpreters_to_env
from .virtual_env.package.util import marker_for_extra

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
    from pathlib import Path

    from tox.config.main import Config
    from tox.config.sets import EnvConfigSet
    from tox.tox_env.api import ToxEnvCreateArgs
    from tox.tox_env.runner import RunToxEnv

    from .pip.req_file import PythonDeps


class PythonPathPackageWithDeps(PathPackage):  # simplint: ignore[missing-from-all] internal package base
    """A package given by a path, together with the dependencies it declares.

    :param path: the path of the package
    :param deps: the dependencies the package declares

    """

    def __init__(self, path: Path, deps: Sequence[Requirement]) -> None:
        super().__init__(path=path)
        self.deps: Sequence[Requirement] = deps
        self.version_constraints: tuple[str, SelfRequirements] | None = None


class SelfRequirements:
    """Requirements on the project itself.

    :var references: self-references paired with the extras in which they were declared

    """

    def __init__(self) -> None:
        self.references: list[tuple[Requirement, set[str | None]]] = []

    def collect(self, name: str, dependencies: Iterable[tuple[Requirement, set[str | None]]]) -> None:
        """Collect the project's version constraints and the self-references that can activate them.

        :param name: the project name
        :param dependencies: the package requirements and their declaring extras, with ``None`` for base dependencies

        """
        normalized = canonicalize_name(name)
        references = [(req, extras) for req, extras in dependencies if canonicalize_name(req.name) == normalized]
        self.references = references if any(req.specifier for req, _ in references) else []

    def validate(self, version: str, extras: set[str], target_markers: Callable[[], dict[str, str]]) -> None:
        """Check constraints reached through the selected extras in the target interpreter.

        :param version: the local distribution's version
        :param extras: the extras selected for installation
        :param target_markers: get the environment markers for the target interpreter

        :raises tox.tox_env.errors.Fail: if an active constraint excludes the local version

        """
        incompatible = {req for req, _ in self.references if not req.specifier.contains(version, prereleases=True)}
        if not incompatible:
            return
        environment = target_markers() if any(req.marker for req, _ in self.references) else {}
        pending = {canonicalize_name(extra) for extra in extras} | {""}
        visited: set[str] = set()
        while pending:
            extra = pending.pop()
            visited.add(extra)
            for req, sections in self.references:
                if None not in sections and extra not in sections:
                    continue
                marker = marker_for_extra(req.marker, extra) if req.marker is not None else True
                if marker is False or (isinstance(marker, Marker) and not marker.evaluate(environment)):
                    continue
                if req in incompatible:
                    msg = f"local package {req.name} {version} does not satisfy its own requirement {req}"
                    raise Fail(msg)
                pending.update({canonicalize_name(nested) for nested in req.extras} - visited)


class WheelPackage(PythonPathPackageWithDeps):
    """wheel package."""


class SdistPackage(PythonPathPackageWithDeps):
    """sdist package.

    :param path: the path of the source distribution
    :param deps: the dependencies to install with the package
    :param config_settings: the build settings passed to the backend

    """

    def __init__(self, path: Path, deps: Sequence[Requirement], config_settings: dict[str, str] | None = None) -> None:
        super().__init__(path=path, deps=deps)
        self.config_settings = config_settings


class EditableLegacyPackage(PythonPathPackageWithDeps):
    """legacy editable package."""


class EditablePackage(PythonPathPackageWithDeps):
    """PEP-660 editable package."""


class PythonPackageToxEnv(Python, PackageToxEnv, ABC):
    """The base of the tox environments that build a python package.

    :param create_args: the arguments the environment is created with

    """

    def __init__(self, create_args: ToxEnvCreateArgs) -> None:
        self._wheel_build_envs: dict[str, PythonPackageToxEnv] = {}
        super().__init__(create_args)

    @override
    def register_config(self) -> None:
        super().register_config()
        add_skip_missing_interpreters_to_core(self.core, self.options)
        add_skip_missing_interpreters_to_env(self.conf, self.core, self.options)

    @override
    def _setup_env(self) -> None:
        """Setup the tox environment."""
        super()._setup_env()
        self._install(self.requires(), PythonPackageToxEnv.__name__, "requires")
        self._install(self.conf["deps"], PythonPackageToxEnv.__name__, "deps")

    @abstractmethod
    def requires(self) -> tuple[Requirement, ...] | PythonDeps:
        """Get the build requirements of the package.

        :returns: the build requirements

        """
        raise NotImplementedError

    @abstractmethod
    def load_deps_for_env(self, for_env: EnvConfigSet) -> list[Requirement]:
        """Load the dependencies of the package for a run environment.

        :param for_env: the configuration of the run environment

        :returns: the dependencies

        """
        raise NotImplementedError

    @override
    def register_run_env(self, run_env: RunToxEnv) -> Generator[tuple[str, str], PackageToxEnv, None]:
        yield from super().register_run_env(run_env)
        if run_env.conf["package"] != "skip" and "deps" not in self.conf:
            self.conf.add_config(
                keys="deps",
                of_type=list[Requirement],
                default=[],
                desc="Name of the python dependencies as specified by PEP-440",
            )

        if (
            not isinstance(run_env, Python)
            or run_env.conf["package"] not in {"wheel", "sdist-wheel", "editable"}
            or "wheel_build_env" in run_env.conf
        ):
            return

        def default_wheel_tag(  # interface signature
            conf: Config,  # ruff:ignore[unused-function-parameter]  # interface signature
            env_name: str | None,  # ruff:ignore[unused-function-parameter]  # interface signature
        ) -> str:
            # https://www.python.org/dev/peps/pep-0427/#file-name-convention
            # when building wheels we need to ensure that the built package is compatible with the target env
            # compatibility is documented within https://www.python.org/dev/peps/pep-0427/#file-name-convention
            # a wheel tag example: {distribution}-{version}(-{build tag})?-{python tag}-{abi tag}-{platform tag}.whl
            # python only code are often compatible at major level (unless universal wheel in which case both 2/3)
            # c-extension codes are trickier, but as of today both poetry/setuptools uses pypa/wheels logic
            # https://github.com/pypa/wheel/blob/master/src/wheel/bdist_wheel.py#L234-L280
            try:
                run_py = cast("Python", run_env).base_python
            except NoInterpreter:
                run_py = None

            if run_py is None:
                msg = f"could not resolve base python with {','.join(run_env.conf['base_python'])}"
                raise Skip(msg)

            default_pkg_py = self.base_python
            if (
                default_pkg_py.version_no_dot == run_py.version_no_dot
                and default_pkg_py.impl_lower == run_py.impl_lower
                and default_pkg_py.free_threaded == run_py.free_threaded
                and default_pkg_py.debug == run_py.debug
            ):
                return self.conf.name

            threaded = "t" if run_py.free_threaded else ""
            debug = "d" if run_py.debug else ""
            return f"{self.conf.name}-{run_py.impl_lower}{run_py.version_no_dot}{threaded}{debug}"

        run_env.conf.add_config(
            keys=["wheel_build_env"],
            of_type=str,
            default=default_wheel_tag,
            desc="wheel tag to use for building applications",
        )
        pkg_env = run_env.conf.get("wheel_build_env", str)
        result = yield pkg_env, run_env.conf.get("package_tox_env_type", str)
        self._wheel_build_envs[pkg_env] = cast("PythonPackageToxEnv", result)

    @override
    def child_pkg_envs(self, run_conf: EnvConfigSet) -> Iterator[PackageToxEnv]:
        if run_conf["package"] in {"wheel", "sdist-wheel"}:
            try:
                conf = run_conf["wheel_build_env"]
            except Skip:
                # the __getitem__ method might raise Skip if the interpreter is not available
                return
            if (env := self._wheel_build_envs.get(conf)) is not None and env.name != self.name:
                yield env

    @override
    def _teardown(self) -> None:
        for env in self._wheel_build_envs.values():
            if env is not self:
                with env.display_context(self._has_display_suspended):
                    env.teardown()
        super()._teardown()


__all__ = [
    "EditableLegacyPackage",
    "EditablePackage",
    "PythonPackageToxEnv",
    "SdistPackage",
    "SelfRequirements",
    "WheelPackage",
]
