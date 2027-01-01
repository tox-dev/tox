from __future__ import annotations

__lazy_modules__ = [
    "cachetools",
    "collections",
    "importlib.metadata",
    "itertools",
    "json",
    "logging",
    "packaging.requirements",
    "packaging.utils",
    "packaging.version",
    "pathlib",
    "tarfile",
    "threading",
    "tox.execute.pep517_backend",
    "tox.execute.request",
    "tox.tox_env.python.extras",
    "tox.util.file_view",
    "tox.util.path",
    "tox.util.redact",
    "zipfile",
    f"{__spec__.parent}.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import json
import logging
import os
import stat
import sys
import tarfile
from abc import ABC
from collections import defaultdict
from contextlib import contextmanager
from itertools import chain
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Any, Literal, NoReturn, SupportsIndex, cast
from zipfile import BadZipFile

from cachetools import cached
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import InvalidSdistFilename, parse_sdist_filename, parse_wheel_filename
from packaging.version import Version
from pyproject_api import (
    BackendFailed,
    CmdStatus,
    Frontend,
    MetadataForBuildEditableResult,
    MetadataForBuildWheelResult,
)
from pyproject_api import __version__ as pyproject_api_version

from tox.execute.pep517_backend import LocalSubProcessPep517Executor
from tox.execute.request import StdinSource
from tox.plugin import impl
from tox.tox_env.errors import Fail
from tox.tox_env.python.extras import resolve_extras_static
from tox.tox_env.python.package import (
    EditableLegacyPackage,
    EditablePackage,
    PythonPackageToxEnv,
    SdistPackage,
    SelfRequirements,
    WheelPackage,
)
from tox.tox_env.python.virtual_env.api import VirtualEnv
from tox.util.file_view import PACKAGE_STAGING_DIR, create_session_view
from tox.util.path import is_junction
from tox.util.redact import redact_argv
from tox.util.typing_compat import override

from .util import WheelDistribution, dependencies_with_extras, safe_extractall

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from tox.config.sets import EnvConfigSet
    from tox.execute.api import ExecuteStatus
    from tox.tox_env.api import ToxEnvCreateArgs
    from tox.tox_env.package import Package, PackageToxEnv
    from tox.tox_env.python.package import PythonPathPackageWithDeps
    from tox.tox_env.register import ToxEnvRegister
    from tox.tox_env.runner import RunToxEnv

from importlib.metadata import Distribution, PathDistribution

ConfigSettings = dict[str, Any] | None


class ToxBackendFailed(Fail, BackendFailed):
    """The build backend of a project failed.

    :param backend_failed: the failure reported by the build backend

    """

    def __init__(self, backend_failed: BackendFailed) -> None:
        Fail.__init__(self)
        result: dict[str, int | str | None] = {
            "code": backend_failed.code,
            "exc_type": backend_failed.exc_type,
            "exc_msg": backend_failed.exc_msg,
        }
        BackendFailed.__init__(
            self,
            result,
            backend_failed.out,
            backend_failed.err,
        )

    # `BackendFailed.__reduce__` rebuilds through this class's constructor with its own arguments, which this class does
    # not take; `pickle` and `copy` call `__reduce_ex__` first, so the override goes there.
    @override
    def __reduce_ex__(
        self,
        protocol: SupportsIndex,
    ) -> tuple[
        Callable[[dict[str, int | str | None], str, str], ToxBackendFailed],
        tuple[dict[str, int | str | None], str, str],
    ]:
        result: dict[str, int | str | None] = {"code": self.code, "exc_type": self.exc_type, "exc_msg": self.exc_msg}
        return _rebuild_backend_failed, (result, self.out, self.err)


def _rebuild_backend_failed(result: dict[str, int | str | None], out: str, err: str) -> ToxBackendFailed:
    return ToxBackendFailed(BackendFailed(result, out, err))


class _ToxCmdStatus(CmdStatus):
    def __init__(self, execute_status: ExecuteStatus) -> None:
        self._execute_status = execute_status

    @property
    @override
    def done(self) -> bool:
        # 1. process died
        status = self._execute_status
        if status.exit_code is not None:  # pragma: no branch  # other outcome untested
            return True  # pragma: no cover  # untested error path
        # 2. the backend output reported back that our command is done
        return b"\n" in status.out.rpartition(b"Backend: Wrote response ")[0]

    @override
    def out_err(self) -> tuple[str, str]:
        status = self._execute_status
        if status.outcome is None:  # interrupt before the outcome is set # pragma: no branch
            return "", ""  # pragma: no cover  # untested error path
        return status.outcome.out_err()


class Pep517VenvPackager(PythonPackageToxEnv, ABC):
    """local file system python virtual environment package builder.

    :param create_args: the arguments to create the environment with

    :var builds: the configuration sets to build, keyed by package name
    :var call_require_hooks: the packages whose build requirements come from the build backend hooks
    :var root: the project root the build reads from

    """

    def __init__(self, create_args: ToxEnvCreateArgs) -> None:
        super().__init__(create_args)
        self._frontend_: Pep517VirtualEnvFrontend | None = None
        self.builds: defaultdict[str, list[EnvConfigSet]] = defaultdict(list)
        self.call_require_hooks: set[str] = set()
        self._distribution_meta: PathDistribution | None = None
        self._package_dependencies: list[Requirement] | None = None
        self._package_name: str | None = None
        self._pkg_lock = RLock()  # can build only one package at a time
        self._package_paths: set[Path] = set()
        self._root: Path | None = None

    @contextmanager
    def root_at(self, value: Path) -> Generator[None, None, None]:
        """Point the builder at another source tree for the duration of one build, then restore the project root.

        :param value: the source tree to build from

        :yields: nothing, the builds in the block use the other tree

        """
        previous = self.root
        self.root = value
        try:
            yield
        finally:
            self.root = previous

    @property
    def root(self) -> Path:
        """The directory of the project to build, read from the ``package_root`` setting on first use."""
        if self._root is None:
            self._root = self.conf["package_root"]
        return self._root

    @root.setter
    def root(self, value: Path) -> None:
        # Recreating the frontend with a new root would orphan the current frontend.backend_executor, if any, making tox
        # hang upon exit waiting for its threads and subprocesses (#3512).
        # Therefore, we make sure to close the existing back-end executor in the case of an existing PEP 517 frontend.
        if self._frontend_ is not None:
            self._frontend_.backend_executor.close()

        self._root = value
        self._frontend_ = None  # force recreating the frontend with new root

    @staticmethod
    @override
    def id() -> str:
        return "virtualenv-pep-517"

    @override
    def register_config(self) -> None:
        super().register_config()
        self.conf.add_config(
            keys=["meta_dir"],
            of_type=Path,
            # add_config fixes the default callback signature
            default=lambda conf, name: self.env_dir / ".meta",  # ruff:ignore[unused-lambda-parameter]
            post_process=self._relative_to_tox_root,
            desc="directory where to put the project metadata files",
        )
        self.conf.add_config(
            keys=["pkg_dir"],
            of_type=Path,
            # add_config fixes the default callback signature
            default=lambda conf, name: self.env_dir / "dist",  # ruff:ignore[unused-lambda-parameter]
            post_process=self._relative_to_tox_root,
            desc="directory where to put project packages",
        )
        for key in ("sdist", "wheel", "editable"):
            self._add_config_settings(key)
        self.conf.add_config(
            keys=["fresh_subprocess"],
            of_type=bool,
            # lazy: building the frontend reads pyproject.toml, which must not happen during config registration
            default=lambda conf, name: self._frontend.backend.split(".")[0] == "setuptools",  # ruff:ignore[unused-lambda-parameter]
            desc="create a fresh subprocess for every backend request",
        )

    def _add_config_settings(self, build_type: str) -> None:
        # config settings passed to PEP-517-compliant build backend https://peps.python.org/pep-0517/#config-settings
        keys = {
            "sdist": ["get_requires_for_build_sdist", "build_sdist"],
            "wheel": ["get_requires_for_build_wheel", "prepare_metadata_for_build_wheel", "build_wheel"],
            "editable": ["get_requires_for_build_editable", "prepare_metadata_for_build_editable", "build_editable"],
        }
        for key in keys.get(build_type, []):
            self.conf.add_config(
                keys=[f"config_settings_{key}"],
                of_type=dict[str, str],
                default=None,
                desc=f"config settings passed to the {key} backend API endpoint",
            )

    @property
    def _frontend(self) -> Pep517VirtualEnvFrontend:
        if self._frontend_ is None:
            root = self.root
            # covers an unreadable file, invalid TOML and a build-system table PEP-518 rules out
            try:
                self._frontend_ = Pep517VirtualEnvFrontend(root, self)
            except (OSError, ValueError) as exc:
                msg = f"invalid pyproject.toml at {root / 'pyproject.toml'}: {exc}"
                raise Fail(msg) from exc
        return self._frontend_

    @override
    def register_run_env(self, run_env: RunToxEnv) -> Generator[tuple[str, str], PackageToxEnv, None]:
        yield from super().register_run_env(run_env)
        build_type = run_env.conf["package"]
        self.call_require_hooks.add("sdist" if build_type == "sdist-wheel" else build_type)
        self.builds[build_type].append(run_env.conf)

    @override
    def _setup_env(self) -> None:
        # Only reject deps for standard PEP-517 build types (sdist, wheel, editable).
        # Non-standard types like editable-legacy legitimately need deps (e.g. the wheel package)
        # since they run setup.py directly in the packaging environment rather than through
        # PEP-517 build isolation.
        standard_pep517_types = {"sdist", "wheel", "editable"}
        if self.conf["deps"] and self.call_require_hooks <= standard_pep517_types:
            msg = (
                f"PEP-517 packaging environment {self.conf.name!r} does not support the deps configuration. "
                f"Build dependencies should be specified in the [build-system] table of pyproject.toml "
                f"or by the build backend via get_requires_for_build hooks"
            )
            raise Fail(msg)
        super()._setup_env()
        if "sdist" in self.call_require_hooks or "external" in self.call_require_hooks:
            self._setup_build_requires("sdist")
        if "wheel" in self.call_require_hooks:
            self._setup_build_requires("wheel")
        if "editable" in self.call_require_hooks:
            if not self._frontend.optional_hooks["build_editable"]:
                raise _BuildEditableNotSupportedError
            self._setup_build_requires("editable")

    def _setup_build_requires(self, of_type: str) -> None:
        settings = self.conf.get_optional(f"config_settings_get_requires_for_build_{of_type}", dict[str, Any])
        requires = getattr(self._frontend, f"get_requires_for_build_{of_type}")(config_settings=settings).requires
        self._install(requires, PythonPackageToxEnv.__name__, f"requires_for_build_{of_type}")

    @override
    def _teardown(self) -> None:
        # building a frontend only to stop it would parse pyproject.toml again, which fails when it is invalid
        if (frontend := self._frontend_) is not None:
            executor = frontend.backend_executor
            try:
                if executor.is_alive:
                    frontend._send("_exit")  # try first on amicable shutdown  # ruff:ignore[private-member-access]
            except (SystemExit, BrokenPipeError, Fail):  # pragma: no cover  # if interrupted or backend dead, ignore
                pass
            finally:
                executor.close()
        for path in self._package_paths:
            if path.exists():
                logging.debug("delete package %s", path)
                try:
                    path.unlink()
                except OSError as exception:  # e.g. still open on Windows; cleanup must reach the wheel build envs
                    logging.warning("failed to delete package %s: %s", path, exception)
        super()._teardown()

    @override
    def perform_packaging(self, for_env: EnvConfigSet) -> list[Package]:
        """Build the package to install."""
        self_requirements = SelfRequirements()
        try:
            deps = self._load_deps(for_env, self_requirements)
        except _BuildEditableNotSupportedError:
            self._fallback_to_editable_legacy()
            deps = self._load_deps(for_env, self_requirements)
        if (of_type := for_env.get("package", str)) == "editable-legacy":
            self.setup()
            config_settings = self.conf.get_optional("config_settings_get_requires_for_build_sdist", dict[str, Any])
            sdist_requires = self._frontend.get_requires_for_build_sdist(config_settings=config_settings).requires
            deps = [*self.requires(), *sdist_requires, *deps]
            package: PythonPathPackageWithDeps = EditableLegacyPackage(self.root, deps)
        elif of_type == "sdist":
            self.setup()
            with self._pkg_lock:
                config_settings = self.conf["config_settings_build_sdist"]
                sdist = self._frontend.build_sdist(sdist_directory=self.pkg_dir, config_settings=config_settings).sdist
                sdist = create_session_view(sdist, self._package_temp_path, self.core["tox_root"])
                self._package_paths.add(sdist)
                package = SdistPackage(sdist, deps, config_settings=self.conf["config_settings_build_wheel"])
        elif of_type == "sdist-wheel":
            wheel = create_session_view(
                self._build_wheel_via_sdist(for_env), self._package_temp_path, self.core["tox_root"]
            )
            self._package_paths.add(wheel)
            package = WheelPackage(wheel, deps)
        elif of_type in {"wheel", "editable"}:
            if (w_env := self._wheel_build_envs.get(for_env["wheel_build_env"])) is not None and w_env is not self:
                with w_env.display_context(self._has_display_suspended):
                    return w_env.perform_packaging(for_env)
            else:
                try:
                    self.setup()
                except _BuildEditableNotSupportedError:
                    # deps resolved without the backend (e.g. static metadata), so the missing PEP-660 support
                    # surfaces only at setup - fall back and re-dispatch as editable-legacy
                    self._fallback_to_editable_legacy()
                    return self.perform_packaging(for_env)
                method = "build_editable" if of_type == "editable" else "build_wheel"
                config_settings = self.conf[f"config_settings_{method}"]
                with self._pkg_lock:
                    wheel = getattr(self._frontend, method)(
                        wheel_directory=self.pkg_dir,
                        metadata_directory=self.meta_folder_if_populated,
                        config_settings=config_settings,
                    ).wheel
                    wheel = create_session_view(wheel, self._package_temp_path, self.core["tox_root"])
                    self._package_paths.add(wheel)
                package = self._built_package(wheel, deps, for_env)
        else:  # pragma: no cover # for when we introduce new packaging types and don't implement
            msg = f"cannot handle package type {of_type}"
            raise TypeError(msg)  # pragma: no cover  # untested error path
        if self_requirements.references:
            package.version_constraints = self._local_version(package, for_env), self_requirements
        return [package]

    def _load_deps(self, for_env: EnvConfigSet, self_requirements: SelfRequirements | None) -> list[Requirement]:
        # first check if this is statically available via PEP-621
        deps = resolve_extras_static(self.root, for_env.get("extras", set[str]), self_requirements=self_requirements)
        if deps is None:
            deps = self._load_deps_from_built_metadata(for_env, self_requirements)
        return deps

    def _load_deps_from_built_metadata(
        self, for_env: EnvConfigSet, self_requirements: SelfRequirements | None
    ) -> list[Requirement]:
        # dependencies might depend on the python environment we're running in => if we build a wheel use that env
        # to calculate the package metadata, otherwise ourselves
        of_type = for_env.get("package", str)
        reqs: list[Requirement] | None = None
        name = ""
        available: set[str] | None = None
        # wheel packages - use wheel_build_env for metadata
        if (
            of_type in {"wheel", "editable"}
            and (w_env := self._wheel_build_envs.get(for_env["wheel_build_env"])) is not None
            and w_env is not self
        ):
            with w_env.display_context(self._has_display_suspended):
                if isinstance(w_env, Pep517VirtualEnvPackager):
                    reqs = w_env.get_package_dependencies(for_env)
                    name = w_env.get_package_name(for_env)
                    available = w_env.get_package_extras(for_env)
                else:
                    reqs = []
        if reqs is None:
            reqs = self.get_package_dependencies(for_env)
            name = self.get_package_name(for_env)
            available = self.get_package_extras(for_env)
        return dependencies_with_extras(
            reqs, for_env.get("extras", set[str]), name, available_extras=available, self_requirements=self_requirements
        )

    def get_package_dependencies(self, for_env: EnvConfigSet) -> list[Requirement]:
        """Get the dependencies of the package, for a run environment.

        :param for_env: the configuration of the run environment

        :returns: the dependencies

        :raises Fail: when the package metadata contains an invalid requirement

        """
        with self._pkg_lock:
            if self._package_dependencies is None:  # pragma: no branch  # other outcome untested
                self._ensure_meta_present(for_env)
                requires: list[str] = cast("PathDistribution", self._distribution_meta).requires or []
                try:
                    self._package_dependencies = [Requirement(i) for i in requires]
                except InvalidRequirement as exc:
                    msg = f"invalid Requires-Dist in package metadata: {redact_argv([str(exc)])[0]}"
                    raise Fail(msg) from None
        return self._package_dependencies

    def _ensure_meta_present(self, for_env: EnvConfigSet) -> None:
        if self._distribution_meta is not None:  # pragma: no branch  # other outcome untested
            return  # pragma: no cover  # untested error path
        # even if we don't build a wheel we need the requirements for it should we want to build its metadata
        target: Literal["editable", "wheel"] = "editable" if for_env["package"] == "editable" else "wheel"
        self.call_require_hooks.add(target)

        self.setup()
        hook = getattr(self._frontend, f"prepare_metadata_for_build_{target}")
        config = self.conf.get_optional(f"config_settings_prepare_metadata_for_build_{target}", dict[str, Any])
        result: MetadataForBuildWheelResult | MetadataForBuildEditableResult | None = hook(self.meta_folder, config)
        if result is None:
            config = self.conf[f"config_settings_build_{target}"]
            dist_info_path, _, __ = self._frontend.metadata_from_built(self.meta_folder, target, config)
            dist_info = str(dist_info_path)
        else:
            dist_info = str(result.metadata)
        self._distribution_meta = Distribution.at(dist_info)

    @property
    def meta_folder(self) -> Path:
        """The folder where the build metadata is written, from the ``meta_dir`` setting.

        :raises tox.tox_env.errors.Fail: when a file or link occupies the metadata folder or one of its parents

        """
        meta_folder = self.conf.get("meta_dir", Path)
        # the build frontend empties this folder before each metadata build, which would wipe a link's target
        if meta_folder.is_symlink() or (
            sys.platform == "win32" and meta_folder.exists() and self._is_windows_junction(meta_folder)
        ):
            msg = f"{meta_folder} is a link where the package metadata should live; delete it"
            raise Fail(msg)
        self._refuse_link_above(meta_folder)
        try:
            meta_folder.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError) as exc:
            msg = f"cannot create the metadata directory {meta_folder}: a file is in the way"
            raise Fail(msg) from exc
        return meta_folder

    @staticmethod
    def _is_windows_junction(path: Path) -> bool:
        # Linux type stubs omit the Windows-only stat fields.
        return (
            isinstance(reparse_tag := getattr(path.lstat(), "st_reparse_tag", None), int)
            and isinstance(junction_tag := getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None), int)
            and reparse_tag == junction_tag
        )

    def get_package_name(self, for_env: EnvConfigSet) -> str:
        """Get the name of the package, for a run environment.

        :param for_env: the configuration of the run environment

        :returns: the name of the package

        """
        with self._pkg_lock:
            if self._package_name is None:  # pragma: no branch  # other outcome untested
                self._ensure_meta_present(for_env)
                self._package_name = cast("PathDistribution", self._distribution_meta).metadata["Name"]
        return self._package_name

    def get_package_extras(self, for_env: EnvConfigSet) -> set[str]:
        """Get the extras of the package, for a run environment.

        :param for_env: the configuration of the run environment

        :returns: the extras

        """
        with self._pkg_lock:
            self._ensure_meta_present(for_env)
            return set(cast("PathDistribution", self._distribution_meta).metadata.get_all("Provides-Extra") or [])

    def _fallback_to_editable_legacy(self) -> None:
        self.call_require_hooks.remove("editable")
        targets = [e for e in self.builds.pop("editable") if e["package"] == "editable"]
        names = ", ".join(sorted({t.env_name for t in targets if t.env_name}))
        logging.error(
            "package config for %s is editable, however the build backend %s does not support PEP-660, falling "
            "back to editable-legacy - change your configuration to it",
            names,
            cast("Pep517VirtualEnvFrontend", self._frontend_).backend,
        )
        for env in targets:
            env._defined["package"].overwrite(  # ruff:ignore[private-member-access]  # internal access
                "editable-legacy"
            )
            self.builds["editable-legacy"].append(env)
        self._run_state["setup"] = False  # force setup again as we need to provision wheel to get dependencies

    @override
    def requires(self) -> tuple[Requirement, ...]:
        return self._frontend.requires

    @property
    def pkg_dir(self) -> Path:
        """The directory the package is built in, from the ``pkg_dir`` setting.

        :raises tox.tox_env.errors.Fail: when the directory, or a directory between it and the work dir or tox root, is
            a link

        """
        pkg_dir = self.conf.get("pkg_dir", Path)
        # the build backend replaces a same-named package in a link's target; links at or above the work dir, or on a
        # pkg_dir outside the tox root, are followed so users can keep .tox elsewhere
        roots = [
            root
            for root in (self.core.get("work_dir", Path), self.core.get("tox_root", Path))
            if pkg_dir.is_relative_to(root) and Path(os.path.normpath(pkg_dir)).is_relative_to(root)
        ]
        depth = len(pkg_dir.relative_to(max(roots, key=lambda root: len(root.parts))).parts) if roots else 0
        if link := next(
            (path for path in (pkg_dir, *pkg_dir.parents)[:depth] if path.is_symlink() or is_junction(path)), None
        ):
            msg = f"{link} is a link on the path where the built package should live ({pkg_dir}); delete it"
            raise Fail(msg)
        return pkg_dir

    @property
    def _package_temp_path(self) -> Path:
        return self.core.get("temp_dir", Path) / PACKAGE_STAGING_DIR

    def _build_wheel_via_sdist(self, for_env: EnvConfigSet) -> Path:
        # Build a wheel by first building an sdist, then building a wheel from it.
        self.setup()
        with self._pkg_lock:
            # Step 1: Build the sdist in this (parent) environment
            sdist_config = self.conf.get_optional("config_settings_build_sdist", dict[str, Any])
            sdist = self._frontend.build_sdist(sdist_directory=self.pkg_dir, config_settings=sdist_config).sdist
            logging.info("built sdist %s, now building wheel from it", sdist.name)

            # Step 2: Extract sdist to env_tmp_dir (auto-cleaned by tox lifecycle)
            (extract_dir := self.env_tmp_dir / "sdist-extract").mkdir(parents=True, exist_ok=True)
            with tarfile.open(str(sdist), "r:*") as tar:
                safe_extractall(tar, extract_dir)
            sdist_source_root = self._find_sdist_root(extract_dir)

            # Step 3: Get wheel_build_env child and point it at extracted sdist
            child_env = cast("Pep517VenvPackager", self._wheel_build_envs[for_env["wheel_build_env"]])
            with child_env.root_at(sdist_source_root):
                child_env.call_require_hooks.add("wheel")
                if child_env is self:
                    self._setup_build_requires("wheel")
                else:
                    child_env.setup()

                # Step 4: Build the wheel
                wheel_config = child_env.conf.get_optional("config_settings_build_wheel", dict[str, Any])
                return child_env._frontend.build_wheel(  # ruff:ignore[private-member-access]  # internal access
                    wheel_directory=child_env.pkg_dir,
                    metadata_directory=None,
                    config_settings=wheel_config,
                ).wheel

    @staticmethod
    def _find_sdist_root(extract_dir: Path) -> Path:
        # Find the source root inside an extracted sdist (standard sdists have a single top-level directory).
        extracted_items = list(extract_dir.iterdir())
        if len(extracted_items) == 1 and extracted_items[0].is_dir():
            return extracted_items[0]
        return extract_dir  # non-standard flat layout

    @property
    def meta_folder_if_populated(self) -> Path | None:
        """Return the populated metadata directory if this run generated it."""
        meta_folder = self.meta_folder
        if self._distribution_meta is not None and meta_folder.exists() and tuple(meta_folder.iterdir()):
            return meta_folder
        return None

    def _built_package(self, wheel: Path, deps: list[Requirement], for_env: EnvConfigSet) -> PythonPathPackageWithDeps:
        if for_env["package"] != "editable":
            return WheelPackage(wheel, deps)
        return EditablePackage(wheel, [*deps, *self._backend_added_deps(wheel, deps, for_env)])

    @staticmethod
    def _backend_added_deps(wheel: Path, deps: list[Requirement], for_env: EnvConfigSet) -> list[Requirement]:
        # PEP 660 lets a backend add runtime dependencies to an editable wheel, e.g. the import hook it relies on. The
        # static project metadata does not list them, and the wheel is installed without its dependencies.
        distribution = WheelDistribution(wheel)
        try:
            requires = [Requirement(requirement) for requirement in distribution.requires or []]
            name = parse_wheel_filename(wheel.name)[0]
        except (BadZipFile, OSError, ValueError) as exc:
            msg = f"could not read the metadata of {wheel}: {redact_argv([str(exc)])[0]}"
            raise Fail(msg) from None
        known = {str(dep) for dep in deps}  # a bare name in the project must not drop the backend's version constraint
        wheel_deps = dependencies_with_extras(requires, for_env.get("extras", set[str]), name)
        return [dep for dep in wheel_deps if str(dep) not in known]

    def _local_version(self, package: PythonPathPackageWithDeps, for_env: EnvConfigSet) -> str:
        if isinstance(package, (WheelPackage, EditablePackage)):
            return str(parse_wheel_filename(package.path.name)[1])
        if isinstance(package, SdistPackage):
            try:
                return str(parse_sdist_filename(package.path.name)[1])
            except InvalidSdistFilename:
                pass  # older build backends can use a non-standard sdist filename
        return self.get_package_version(for_env)

    def get_package_version(self, for_env: EnvConfigSet) -> str:
        """Get the package version from the build backend.

        :param for_env: the configuration of the run environment

        :returns: the package version

        """
        with self._pkg_lock:
            self._ensure_meta_present(for_env)
            return cast("PathDistribution", self._distribution_meta).version

    @override
    def load_deps_for_env(self, for_env: EnvConfigSet) -> list[Requirement]:
        return self._load_deps(for_env, None)


class Pep517VirtualEnvFrontend(Frontend):
    """The frontend that runs the PEP 517 build backend in a virtualenv.

    :param root: the directory of the project to build
    :param env: the packaging environment

    """

    def __init__(self, root: Path, env: Pep517VenvPackager) -> None:
        super().__init__(*Frontend.create_args_from_folder(root))
        self._tox_env = env
        self._backend_executor_: LocalSubProcessPep517Executor | None = None
        into: dict[str, str | list[str]] = {}

        for hook in chain(
            (f"get_requires_for_build_{build_type}" for build_type in ["editable", "wheel", "sdist"]),
            (f"prepare_metadata_for_build_{build_type}" for build_type in ["editable", "wheel"]),
            (f"build_{build_type}" for build_type in ["editable", "wheel", "sdist"]),
        ):  # wrap build methods in a cache wrapper

            def key(  # interface signature
                *args: object,  # ruff:ignore[unused-function-parameter]  # interface signature
                bound_return: str = hook,
                **kwargs: object,  # ruff:ignore[unused-function-parameter]  # interface signature
            ) -> str:
                return bound_return

            setattr(self, hook, cached(into, key=key)(getattr(self, hook)))

    @override
    def _send(  # type: ignore[override]  # ty: ignore[incompatible-method-override]  # both results unpack to three fields
        self,
        cmd: str,
        **kwargs: Any,
    ) -> tuple[
        Any, str, str  # simplint: ignore[imprecise-annotation]  # the backend error compares values of any type
    ]:
        try:
            if self._can_skip_prepare(cmd):
                # will need to build wheel either way, avoid prepare
                return (
                    None,
                    "",
                    "",
                )
            return super()._send(cmd, **kwargs)
        except BackendFailed as exception:
            raise exception if isinstance(exception, ToxBackendFailed) else ToxBackendFailed(exception) from exception

    def _can_skip_prepare(self, cmd: str) -> bool:
        # given we'll build a wheel we might skip the prepare step
        return cmd in {"prepare_metadata_for_build_wheel", "prepare_metadata_for_build_editable"} and (
            "wheel" in self._tox_env.builds or "editable" in self._tox_env.builds
        )

    @contextmanager
    @override
    def _send_msg(
        self,
        cmd: str,
        result_file: Path,
        msg: str,
    ) -> Generator[_ToxCmdStatus]:
        try:
            with self._tox_env.execute_async(
                cmd=self.backend_cmd,
                cwd=self._root,
                stdin=StdinSource.API,
                show=None,
                run_id=cmd,
                executor=self.backend_executor,
            ) as execute_status:
                execute_status.write_stdin(f"{msg}{os.linesep}")
                yield _ToxCmdStatus(execute_status)
            if execute_status.outcome is not None:  # pragma: no branch  # other outcome untested
                execute_status.outcome.assert_success()
        finally:
            if self._tox_env.conf["fresh_subprocess"]:
                self.backend_executor.close()

    @property
    def backend_cmd(self) -> Sequence[str]:
        """The command that starts the build backend."""
        return ["python", *self.backend_args]

    @property
    def backend_executor(self) -> LocalSubProcessPep517Executor:
        """The executor that runs the build backend.

        :raises Fail: if the installed pyproject-api cannot represent a backend path

        """
        if self._backend_executor_ is None:
            environment_variables = self._tox_env.environment_variables.copy()
            paths = [str(path) for path in self._backend_paths]
            if split_path := next((path for path in paths if os.pathsep in path), None):
                if Version(pyproject_api_version) < Version("1.13"):
                    msg = (
                        f"backend-path {split_path!r} contains the path separator {os.pathsep!r}. "
                        "Upgrade pyproject-api to 1.13 or later in the environment running tox."
                    )
                    raise Fail(msg)
                environment_variables["_PYPROJECT_API_BACKEND_PATH"] = json.dumps(paths)
            elif backend := os.pathsep.join(paths).strip():
                environment_variables["PYTHONPATH"] = backend
            self._backend_executor_ = LocalSubProcessPep517Executor(
                colored=self._tox_env.options.is_colored,
                cmd=self.backend_cmd,
                env=environment_variables,
                cwd=self._root,
            )

        return self._backend_executor_

    @override
    def _unexpected_response(
        self,
        cmd: str,
        got: Any,
        expected_type: Any,
        out: str,
        err: str,
    ) -> NoReturn:
        try:
            super()._unexpected_response(cmd, got, expected_type, out, err)
        except BackendFailed as exception:
            raise exception if isinstance(exception, ToxBackendFailed) else ToxBackendFailed(exception) from exception
        msg = "super()._unexpected_response did not raise"
        raise RuntimeError(msg)

    @contextmanager
    @override
    def _wheel_directory(self) -> Generator[Path]:
        yield self._tox_env.pkg_dir  # use our local wheel directory for building wheel


class _BuildEditableNotSupportedError(RuntimeError):
    # raised when build editable is not supported.
    ...


class Pep517VirtualEnvPackager(Pep517VenvPackager, VirtualEnv):
    """local file system python virtual environment via the virtualenv package."""

    @staticmethod
    @override
    def id() -> str:
        return "virtualenv-pep-517"


@impl
def tox_register_tox_env(register: ToxEnvRegister) -> None:
    register.add_package_env(Pep517VirtualEnvPackager)


__all__ = [
    "Pep517VenvPackager",
    "Pep517VirtualEnvFrontend",
    "Pep517VirtualEnvPackager",
    "ToxBackendFailed",
]
