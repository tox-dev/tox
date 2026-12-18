"""Declare the abstract base class for tox environments that handle the Python language via the virtualenv project."""

from __future__ import annotations

__lazy_modules__ = [
    "contextlib",
    "io",
    "pathlib",
    "python_discovery",
    "tox.config.loader.str_convert",
    "tox.execute.local_sub_process",
    "tox.report",
    "tox.tox_env.api",
    "tox.tox_env.errors",
    "tox.tox_env.python.pip.pip_install",
    "virtualenv",
    "virtualenv.discovery",
    "virtualenv.discovery.py_spec",
    f"{__spec__.parent}.subprocess_adapter",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import logging
import os
import sys
from abc import ABC
from contextlib import redirect_stderr
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING, cast

from packaging.version import Version
from python_discovery import get_interpreter
from virtualenv import __version__ as virtualenv_version
from virtualenv import app_data, session_via_cli
from virtualenv.discovery import cached_py_info
from virtualenv.discovery.py_spec import PythonSpec

from tox.config.loader.str_convert import StrConvert
from tox.execute.local_sub_process import LocalSubProcessExecutor
from tox.report import HandledError
from tox.tox_env.api import ensure_tox_dir
from tox.tox_env.errors import Skip
from tox.tox_env.python.api import NoInterpreter, Python, PythonInfo, VersionInfo
from tox.tox_env.python.pip.pip_install import Pip
from tox.util.typing_compat import override

from .subprocess_adapter import (
    SubprocessCreator,
    SubprocessPythonInfo,
    SubprocessSession,
    ensure_bootstrap,
    parse_virtualenv_spec,
    probe_python,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from python_discovery import PyInfoCache
    from virtualenv.create.creator import Creator
    from virtualenv.create.describe import Describe
    from virtualenv.discovery.py_info import PythonInfo as VirtualenvPythonInfo
    from virtualenv.run.session import Session

    from tox.config.main import Config
    from tox.execute.api import Execute
    from tox.tox_env.api import ToxEnvCreateArgs
    from tox.util.json_types import JsonValue


class VirtualEnv(Python, ABC):
    """A python executor that uses the virtualenv project with pip.

    :param create_args: the arguments to create the environment with

    """

    def __init__(self, create_args: ToxEnvCreateArgs) -> None:
        self._virtualenv_session: Session | SubprocessSession | None = None
        self._virtualenv_session_error: RuntimeError | None = None
        self._executor: Execute | None = None
        self._installer: Pip | None = None
        super().__init__(create_args)

    @property
    @override
    def executor(self) -> Execute:
        if self._executor is None:
            self._executor = LocalSubProcessExecutor(self.options.is_colored)
        return self._executor

    @property
    @override
    def installer(self) -> Pip:
        if self._installer is None:
            self._installer = Pip(self)
        return self._installer

    @property
    @override
    def runs_on_platform(self) -> str:
        return sys.platform

    def _env_flag(self, name: str) -> bool:
        value = self.environment_variables.get(name, "False")
        try:
            return StrConvert().to_bool(value)
        except TypeError:
            # an environment variable meant for virtualenv is ignored, as one tox cannot read, rather than failing tox
            logging.warning("%s %r is not a boolean, ignoring it", name, value)
            return False

    @override
    def register_config(self) -> None:
        super().register_config()
        self.conf.add_config(
            keys=["system_site_packages", "sitepackages"],
            of_type=bool,
            # add_config fixes the default callback signature
            default=lambda conf, name: self._env_flag("VIRTUALENV_SYSTEM_SITE_PACKAGES"),  # ruff:ignore[unused-lambda-argument]
            desc="create virtual environments that also have access to globally installed packages.",
        )
        self.conf.add_config(
            keys=["always_copy", "alwayscopy"],
            of_type=bool,
            # add_config fixes the default callback signature
            default=lambda conf, name: self._env_flag(  # ruff:ignore[unused-lambda-argument]
                "VIRTUALENV_COPIES" if "VIRTUALENV_COPIES" in self.environment_variables else "VIRTUALENV_ALWAYS_COPY",
            ),
            desc="force virtualenv to always copy rather than symlink",
        )
        self.conf.add_config(
            keys=["download"],
            of_type=bool,
            # add_config fixes the default callback signature
            default=lambda conf, name: self._env_flag("VIRTUALENV_DOWNLOAD"),  # ruff:ignore[unused-lambda-argument]
            desc="true if you want virtualenv to upgrade pip/wheel/setuptools to the latest version",
        )
        self.conf.add_config(
            keys=["virtualenv_spec"],
            of_type=str,
            default=self._default_virtualenv_spec,
            desc="PEP 440 version spec for virtualenv (e.g. virtualenv<20.22.0). When set, tox bootstraps this "
            "version in an isolated environment and runs it via subprocess, enabling Python versions "
            "incompatible with the installed virtualenv. Left empty it is derived automatically: tox pins an "
            "older virtualenv only when the installed one can no longer create the targeted Python version.",
        )

    def _default_virtualenv_spec(  # override signature
        self,
        conf: Config,  # ruff:ignore[unused-method-argument]  # override signature
        name: str | None,  # ruff:ignore[unused-method-argument]  # override signature
    ) -> str:
        return _auto_virtualenv_spec(self.conf["base_python"], virtualenv_version)

    @override
    def python_cache(self) -> dict[str, JsonValue]:
        base = super().python_cache()
        base["executable"] = str(self.base_python.extra["executable"])
        # Console scripts embed the resolved path to the environment's interpreter.
        base["env_dir"] = str(self.env_dir.resolve())
        # Older caches omit these settings, so treat a missing key as disabled.
        for key in ("system_site_packages", "always_copy", "download"):
            if self.conf[key]:
                base[key] = True
        if spec := self.conf["virtualenv_spec"]:
            base["virtualenv_spec"] = spec
        else:
            base["virtualenv version"] = virtualenv_version
        return base

    @override
    def _get_env_journal_python(self) -> dict[str, JsonValue]:
        base = super()._get_env_journal_python()
        base["executable"] = str(self.base_python.extra["executable"])
        return base

    @override
    def _default_pass_env(self) -> list[str]:
        env = super()._default_pass_env()
        env.append("PIP_*")  # we use pip as installer
        env.append("VIRTUALENV_*")  # we use virtualenv as isolation creator
        return env

    @override
    def _default_set_env(self) -> dict[str, str]:
        env = super()._default_set_env()
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        return env

    @override
    def _exported_set_env(self) -> dict[str, Callable[[], str]]:
        return {
            **super()._exported_set_env(),
            "VIRTUAL_ENV": lambda: str(self.conf["env_dir"]),
            "PIP_USER": lambda: "0",
        }

    @override
    def _clean(self, transitive: bool = False) -> None:
        super()._clean(transitive)
        # virtualenv resolves the destination when building the session, so one built before cleaning still points
        # where a replaced link pointed
        self._virtualenv_session = None

    @override
    def create_python_env(self) -> None:
        self.session.run()

    @property
    def session(self) -> Session | SubprocessSession:
        """The virtualenv session of the environment, the one of a subprocess when virtualenv cannot be imported."""
        if self._virtualenv_session_error is not None:
            raise self._virtualenv_session_error
        if self._virtualenv_session is None:
            env = self.virtualenv_env_vars()
            if spec := self.conf["virtualenv_spec"]:
                self._virtualenv_session = self._create_subprocess_session(spec, env)
            else:
                try:
                    self._virtualenv_session = self._create_imported_session(env)
                except HandledError:
                    raise
                except RuntimeError as exc:
                    self._virtualenv_session_error = exc
                    raise
        return self._virtualenv_session

    def virtualenv_env_vars(self) -> dict[str, str]:
        """Get the environment variables the virtualenv is created with.

        :returns: the environment variables

        """
        env = self._discovery_env()
        if "VIRTUALENV_NO_PERIODIC_UPDATE" not in env:
            env["VIRTUALENV_NO_PERIODIC_UPDATE"] = "True"
        env["VIRTUALENV_CLEAR"] = "False"
        env["VIRTUALENV_SYSTEM_SITE_PACKAGES"] = str(self.conf["system_site_packages"])
        env["VIRTUALENV_COPIES"] = str(self.conf["always_copy"])
        env["VIRTUALENV_DOWNLOAD"] = str(self.conf["download"])
        env["VIRTUALENV_NO_VENV_REDIRECT"] = "True"  # tox manages the PEP 832 .venv redirect itself
        # Override virtualenv.ini's Python default; 21.15.1 tries <0 last, and 21.15.2 drops it for CLI specs.
        env["VIRTUALENV_PYTHON"] = "<0"
        if hasattr(self.options, "discover"):
            # A space overrides virtualenv.ini with an empty list before virtualenv appends the CLI paths.
            env["VIRTUALENV_TRY_FIRST_WITH"] = " " if self.options.discover else ""
        return env

    def _create_subprocess_session(self, spec: str, env: dict[str, str]) -> SubprocessSession:
        try_first_with = getattr(self.options, "discover", None)
        cache = _shared_app_data()
        interpreter: SubprocessPythonInfo | None = None
        for base_python in self.conf.get("base_python", list[str]):
            resolved = get_interpreter(base_python, try_first_with=try_first_with, cache=cache, env=env)
            if resolved is None or (executable := resolved.system_executable) is None:
                continue
            if (interpreter := probe_python(executable, resolved.marker_environment)) is not None:
                break

        if interpreter is None:
            return SubprocessSession(self.env_dir, None, env, None)
        parse_virtualenv_spec(spec)

        def bootstrap_python() -> Path:
            work_dir: Final[Path] = self.core.get("work_dir", Path)
            ensure_tox_dir(work_dir, self.core.get("tox_root", Path))
            return ensure_bootstrap(work_dir, spec)

        return SubprocessSession(self.env_dir, bootstrap_python, env, interpreter)

    def _create_imported_session(self, env: dict[str, str]) -> Session:
        args: Final[list[str]] = [
            str(self.env_dir),
            *(f"--python={spec}" for spec in self.conf.get("base_python", list[str])),
            *(f"--try-first-with={path}" for path in getattr(self.options, "discover", ())),
        ]
        try:
            with redirect_stderr(StringIO()):
                return session_via_cli(args, options=None, setup_logging=False, env=env)
        except SystemExit as exc:
            msg = f"virtualenv session creation failed for {self.env_dir}"
            raise RuntimeError(msg) from exc

    @override
    def _get_python(self, base_python: list[str]) -> PythonInfo | None:
        # the base pythons are passed to virtualenv when the session is created, so we don't need to use it here
        try:
            interpreter = self.creator.interpreter
        except HandledError:  # a configuration error, e.g. in set_env, is a RuntimeError but not a missing interpreter
            raise
        except (FileNotFoundError, RuntimeError):  # Unable to find the interpreter
            return None
        if (sys_exe := interpreter.system_executable) is None:
            return None
        vi = interpreter.version_info
        return PythonInfo(
            implementation=interpreter.implementation,
            version_info=VersionInfo(vi.major, vi.minor, vi.micro, vi.releaselevel, vi.serial),
            version=interpreter.version,
            is_64=(interpreter.architecture == 64),  # ruff:ignore[magic-value-comparison]  # fixed protocol value
            platform=interpreter.platform,
            extra={"executable": Path(sys_exe).resolve()},
            free_threaded=interpreter.free_threaded,
            debug=interpreter.debug_build,
            machine=getattr(interpreter, "machine", None),
            marker_environment=interpreter.marker_environment,
        )

    @property
    def creator(self) -> Creator | SubprocessCreator:
        """The creator that creates the virtualenv, the one of a subprocess when virtualenv cannot be imported."""
        return self.session.creator

    @override
    def prepend_env_var_path(self) -> list[Path]:
        """Paths to add to the executable."""
        creator = self._creator_with_skip()
        if isinstance(creator, SubprocessCreator):
            return list(dict.fromkeys((creator.bin_dir, creator.script_dir)))
        described = cast("Describe", creator)
        return list(dict.fromkeys((described.bin_dir, described.script_dir)))

    def _creator_with_skip(self) -> Creator | SubprocessCreator:
        try:
            return self.creator
        except HandledError:
            raise
        except RuntimeError as exc:
            if self.conf["skip_missing_interpreters"]:
                raise Skip(str(exc)) from exc
            raise NoInterpreter(self.conf.get("base_python", list[str])) from exc

    @override
    def env_site_package_dir(self) -> Path:
        return self._describe_path("purelib")

    def _describe_path(self, attr: str) -> Path:
        creator = self._creator_with_skip()
        source = creator if isinstance(creator, SubprocessCreator) else cast("Describe", creator)
        return cast("Path", getattr(source, attr))

    @override
    def env_site_package_dir_plat(self) -> Path:
        return self._describe_path("platlib")

    @override
    def env_python(self) -> Path:
        return self._describe_path("exe")

    @override
    def env_bin_dir(self) -> Path:
        return self._describe_path("script_dir")

    @classmethod
    @override
    def python_spec_for_path(cls, path: Path) -> PythonSpec:
        """Get the spec for an absolute path to a Python executable.

        :param path: the path investigated

        :returns: the found spec

        """
        info = cls.get_virtualenv_py_info(path)
        machine_suffix = f"-{machine}" if (machine := getattr(info, "machine", None)) else ""
        threaded = "t" if getattr(info, "free_threaded", False) else ""
        debug = "d" if getattr(info, "debug_build", False) else ""
        return PythonSpec.from_string_spec(
            f"{info.implementation}{info.version_info.major}{info.version_info.minor}{threaded}{debug}"
            f"-{info.architecture}{machine_suffix}"
        )

    @staticmethod
    def get_virtualenv_py_info(path: Path) -> VirtualenvPythonInfo:
        """Get the version info for an absolute path to a Python executable.

        :param path: the path investigated

        :returns: the found information (cached)

        :raises RuntimeError: when virtualenv cannot inspect the interpreter

        """
        from virtualenv.discovery.py_info import (  # ruff:ignore[import-outside-top-level]  # avoids an import cycle
            PythonInfo as VirtualenvPythonInfo,
        )

        result = cached_py_info.from_exe(VirtualenvPythonInfo, _shared_app_data(), str(path))
        if result is None:
            msg = f"could not query python information for {path}"
            raise RuntimeError(msg)
        return result


def _auto_virtualenv_spec(base_pythons: list[str], installed: str) -> str:
    # Pin an older virtualenv when the installed one cannot create the targeted Python.
    #
    # Returns an empty string unless *every* candidate in ``base_pythons`` targets a Python the installed virtualenv can
    # no longer create an environment for -- only then is a downgrade guaranteed to be required, since tox picks the
    # first candidate that resolves on the host and any supported candidate offers a path to success without
    # bootstrapping.
    installed_version = Version(installed)
    floors: list[Version] = []
    for base_python in base_pythons:
        spec = PythonSpec.from_string_spec(base_python)
        if spec.major is None or spec.minor is None:
            return ""  # target version is unknown, so we cannot be sure creation would fail
        target = _PyVersion(major=spec.major, minor=spec.minor)
        floor = min((d.dropped_in for d in _VIRTUALENV_DROPS if target <= d.newest_unsupported), default=None)
        if floor is None or installed_version < floor:
            return ""  # the installed virtualenv can still create this target
        floors.append(floor)
    if not floors:
        return ""
    return f"virtualenv<{min(floors)}"


def _shared_app_data() -> PyInfoCache:
    # Interpreter metadata cache, shared so tox discovery reuses what virtualenv already probed (and vice versa).
    return app_data.make_app_data(None, read_only=False, env=os.environ)


@dataclass(frozen=True, kw_only=True, order=True, slots=True)
class _PyVersion:
    # A ``(major, minor)`` Python version, ordered oldest-to-newest.
    major: int
    minor: int


@dataclass(frozen=True, kw_only=True, slots=True)
class _VirtualenvDrop:
    # A virtualenv release that dropped the ability to create environments for older Python versions.
    newest_unsupported: _PyVersion
    dropped_in: Version


# virtualenv releases that dropped the ability to *create* environments for a target Python, with the newest
# (major, minor) each stopped supporting -- https://virtualenv.pypa.io/en/latest/reference/compatibility.html
_VIRTUALENV_DROPS: Final[tuple[_VirtualenvDrop, ...]] = (
    _VirtualenvDrop(newest_unsupported=_PyVersion(major=3, minor=9), dropped_in=Version("21.16.0")),
    _VirtualenvDrop(newest_unsupported=_PyVersion(major=3, minor=8), dropped_in=Version("21.5.0")),
    _VirtualenvDrop(newest_unsupported=_PyVersion(major=3, minor=6), dropped_in=Version("20.22.0")),
)


__all__ = [
    "VirtualEnv",
]
