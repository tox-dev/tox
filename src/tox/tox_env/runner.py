from __future__ import annotations

__lazy_modules__ = [
    "hashlib",
    "logging",
    "pathlib",
    "tox.config.types",
    "tox.execute",
    "tox.session.cmd.run.single",
    "tox.util.path",
    f"{__spec__.parent}.errors",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.package",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import logging
import os
import re
from abc import ABC, abstractmethod
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Final

from tox.config.types import Command, EnvList
from tox.execute import Outcome
from tox.session.cmd.run.single import run_command_set
from tox.util.path import ensure_empty_dir, is_junction
from tox.util.typing_compat import override

from .api import ToxEnv, ToxEnvCreateArgs
from .errors import Fail
from .package import Package, PackageToxEnv, PathPackage
from .util import add_change_dir_conf, add_commands_conf, add_ignore_errors_conf

if TYPE_CHECKING:
    from collections.abc import Iterable

    from tox.journal import EnvJournal


_ENSURE_ONE_LINE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
                \s+     # one or more whitespace characters
                """,
    flags=re.VERBOSE,
)


class RunToxEnv(ToxEnv, ABC):
    """The base of the tox environments that run commands.

    :param create_args: the arguments the environment is created with

    :var package_env: the packaging environment the run environment uses, ``None`` when it uses none

    """

    def __init__(self, create_args: ToxEnvCreateArgs) -> None:
        self.package_env: PackageToxEnv | None = None
        self._packages: list[Package] = []
        super().__init__(create_args)
        self._package_envs: list[PackageToxEnv | Exception] | None = None

    @property
    @override
    def environment_variables(self) -> dict[str, str]:
        environment_variables = super().environment_variables
        if self.package_env is not None and self._packages:
            # if package(s) have been built insert them as environment variable
            environment_variables["TOX_PACKAGE"] = os.pathsep.join(str(i) for i in self._packages)
        return environment_variables

    @override
    def register_config(self) -> None:
        def ensure_one_line(value: str) -> str:
            return _ENSURE_ONE_LINE_PATTERN.sub(" ", value.replace("\r", "").replace("\n", " "))

        self.conf.add_config(
            keys=["description"],
            of_type=str,
            default="",
            desc="description attached to the tox environment",
            post_process=ensure_one_line,
        )
        self.conf.add_config(
            "depends",
            of_type=EnvList,
            desc="tox environments that this environment depends on (must be run after those)",
            default=EnvList([]),
        )
        super().register_config()
        self.conf.add_config(
            keys=["commands_pre"],
            of_type=list[Command],
            default=[],
            desc="the commands to be called before testing",
        )
        add_commands_conf(self.conf)
        self.conf.add_config(
            keys=["commands_post"],
            of_type=list[Command],
            default=[],
            desc="the commands to be called after testing",
        )
        self.conf.add_config(
            keys=["interrupt_post_commands"],
            of_type=bool,
            default=False,
            desc="run commands_post even after interrupt (SIGINT), allow second interrupt to cancel",
        )
        self.conf.add_config(
            keys=["recreate_commands"],
            of_type=list[Command],
            default=[],
            desc="commands to run before the environment is removed during recreation (e.g. cache cleanup)",
        )
        add_change_dir_conf(self.conf, self.core)
        self.conf.add_config(
            keys=["args_are_paths"],
            of_type=bool,
            default=True,
            desc="if True rewrite relative posargs paths from cwd to change_dir",
        )
        add_ignore_errors_conf(self.conf)
        self.conf.add_config(
            keys=["commands_retry"],
            of_type=int,
            default=0,
            desc="number of times to retry a failed command (0 means no retries)",
            post_process=_validate_commands_retry,
        )
        self.conf.add_config(
            keys=["ignore_outcome"],
            of_type=bool,
            default=False,
            desc="if set to true a failing result of this testenv will not make tox fail (instead just warn)",
        )
        self.conf.add_config(
            keys=["fail_fast"],
            of_type=bool,
            default=False,
            desc="if set to true, tox will stop executing remaining environments when this environment fails",
        )

    @override
    def _teardown(self) -> None:
        super()._teardown()
        self._call_pkg_envs("teardown_env", self.conf)

    def _call_pkg_envs(self, method_name: str, *args: object, suspend: bool | None = None) -> None:
        if suspend is None:
            suspend = self._has_display_suspended
        for package_env in self.package_envs:
            with package_env.display_context(suspend=suspend):
                _call_guarded(package_env, method_name, *args)

    @property
    def package_envs(self) -> Iterable[PackageToxEnv]:
        """The packaging environments the run environment uses, followed by the ones they depend on."""
        if self.package_env is not None:
            yield self.package_env
            yield from self.package_env.child_pkg_envs(self.conf)

    @override
    def interrupt(self) -> None:
        super().interrupt()
        # the interrupt arrives on the main thread while the run thread may be collecting and closing the captured
        # output, so log on the live streams rather than into a buffer that is about to disappear
        self._call_pkg_envs("interrupt", suspend=False)

    def get_package_env_types(self) -> tuple[str, str] | None:
        """Get the packaging environment types the run environment uses.

        :returns: the names of the packaging environment type and its name, or ``None`` when there is none

        """
        if not self._register_package_conf():
            return None

        has_external_pkg = self.conf["package"] == "external"
        self.core.add_config(
            keys=["package_env", "isolated_build_env"],
            of_type=str,
            default=self._default_package_env,
            desc="tox environment used to package",
        )
        self.conf.add_config(
            keys=["package_env"],
            of_type=str,
            default=f"{self.core['package_env']}{'_external' if has_external_pkg else ''}",
            desc="tox environment used to package",
        )
        is_external = self.conf["package"] == "external"
        self.conf.add_constant(
            keys=["package_tox_env_type"],
            desc="tox package type used to generate the package",
            value=self._external_pkg_tox_env_type if is_external else self._package_tox_env_type,
        )
        return self.conf.get("package_env", str), self.conf.get("package_tox_env_type", str)

    def _register_package_conf(self) -> bool:
        # If this returns True package_env and package_tox_env_type configurations must be defined.
        self.core.add_config(
            keys=["no_package", "skipsdist"],
            of_type=bool,
            default=False,
            desc="is there any packaging involved in this project",
        )
        if self.core.get("no_package", bool) is True:
            return False
        self.conf.add_config(
            keys="skip_install",
            of_type=bool,
            default=False,
            desc="skip installation",
        )
        return not self.conf.get("skip_install", bool)

    @property
    def _default_package_env(self) -> str:
        return ".pkg"

    @property
    @abstractmethod
    def _external_pkg_tox_env_type(self) -> str:
        raise NotImplementedError

    @property
    @abstractmethod
    def _package_tox_env_type(self) -> str:
        raise NotImplementedError

    @override
    def _clean(self, transitive: bool = False) -> None:
        env_dir: Final[Path] = self.env_dir
        # a link is not an environment tox built: running in it would put the logs into the link's target
        if (
            not self._run_state["clean"]
            and not (env_dir.is_symlink() or is_junction(env_dir))
            and env_dir.exists()
            and self.conf.get("recreate_commands", list[Command])
        ):
            # recreate_commands log into env_log_dir before the base class checks the links above it
            self._refuse_link_above(self.env_log_dir)
            try:
                self._run_recreate_commands()
            except Exception:
                logging.warning("recreate_commands failed, continuing with recreation", exc_info=True)
        super()._clean(transitive)
        if transitive:
            for pkg_env in self.package_envs:
                if pkg_env.conf.get("recreate", bool):
                    with pkg_env.display_context(suspend=self._has_display_suspended):
                        if not self.options.recreate:
                            pkg_env._check_env_record()  # ruff:ignore[private-member-access]  # shared cleanup contract
                        pkg_env._clean()  # ruff:ignore[private-member-access]  # internal access

    def _run_recreate_commands(self) -> None:
        # the previous run's logs are about to go anyway, and emptying drops a link planted in place of the log folder
        ensure_empty_dir(self.env_log_dir)
        chdir = self.conf.get("change_dir", Path)
        chdir.mkdir(exist_ok=True, parents=True)
        env_dir = self.env_dir
        old_paths = self._paths_private
        self._paths_private = [p for p in (env_dir / "bin", env_dir / "Scripts") if p.exists()]
        try:
            outcomes: list[Outcome] = []
            exit_code = run_command_set(self, "recreate_commands", chdir, ignore_errors=True, outcomes=outcomes)
            if exit_code != Outcome.OK:
                logging.warning("recreate_commands failed with exit code %d, continuing with recreation", exit_code)
        finally:
            self._paths_private = old_paths

    @override
    def _setup_with_env(self) -> None:
        if self.package_env is not None:
            skip_pkg_install: bool = getattr(self.options, "skip_pkg_install", False) or getattr(
                self.options, "skip_env_install", False
            )
            if skip_pkg_install is True:
                logging.warning("skip building and installing the package")
            else:
                self._setup_pkg()

    def _setup_pkg(self) -> None:
        self._packages = self._build_packages()
        if not self.options.package_only:
            self._install(self._packages, RunToxEnv.__name__, "package")
        self._handle_journal_package(self.journal, self._packages)

    @abstractmethod
    def _build_packages(self) -> list[Package]:
        # :returns: a list of packages installed in the environment
        raise NotImplementedError

    @staticmethod
    def _handle_journal_package(journal: EnvJournal, packages: list[Package]) -> None:
        if not journal:
            return
        installed_meta = []
        for package in packages:
            if isinstance(package, PathPackage):
                pkg = package.path
                of_type = "file" if pkg.is_file() else ("dir" if pkg.is_dir() else "N/A")
                meta = {"basename": pkg.name, "type": of_type}
                if of_type == "file":
                    meta["sha256"] = sha256(pkg.read_bytes()).hexdigest()
            else:
                raise NotImplementedError
            installed_meta.append(meta)
        if installed_meta:
            journal["installpkg"] = installed_meta[0] if len(installed_meta) == 1 else installed_meta

    def mark_active(self) -> None:
        """Mark the run environment as active in its packaging environments."""
        for pkg_env in self.package_envs:
            pkg_env.mark_active_run_env(self)


def _validate_commands_retry(value: int) -> int:
    # a negative count leaves no attempt, so no command would run and the environment would still pass
    if value < 0:
        msg = f"commands_retry must be 0 or more, got {value}"
        raise Fail(msg)
    return value


def _call_guarded(package_env: PackageToxEnv, method_name: str, *args: object) -> None:
    try:
        getattr(package_env, method_name)(*args)
    except (Fail, OSError):  # one package env failing must not leak the others' resources
        logging.warning("failed to %s package environment %s", method_name, package_env.name, exc_info=True)


__all__ = [
    "RunToxEnv",
]
