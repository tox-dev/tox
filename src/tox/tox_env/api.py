"""Defines the abstract base traits of a tox environment."""

from __future__ import annotations

__lazy_modules__ = [
    "fnmatch",
    "re",
    "string",
    "tox.config.set_env",
    "tox.execute.request",
    "tox.report",
    "tox.util.file_view",
    "tox.util.path",
    "tox.util.redact",
    "tox.util.venv_redirect",
    f"{__spec__.parent}.errors",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.info",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import fnmatch
import logging
import os
import re
import string
import sys
from abc import ABC, abstractmethod
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final, NamedTuple, cast

from tox.config.set_env import SetEnv
from tox.execute.request import EnvironmentDirectoryPattern, ExecuteRequest
from tox.report import HandledError
from tox.util.file_view import ensure_private_path
from tox.util.path import (
    check_work_dir_link,
    ensure_cachedir_tag,
    ensure_empty_dir,
    ensure_gitignore,
    ensure_private_dir,
    is_junction,
    unlink_if_link,
)
from tox.util.redact import redact_argv, redact_value
from tox.util.typing_compat import override
from tox.util.venv_redirect import forget_venv_redirect, normalize_venv_path, release_venv_redirect

from .errors import Fail, Recreate, Skip
from .info import Info

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence
    from io import BytesIO

    from tox.config.cli.parser import Parsed
    from tox.config.main import Config
    from tox.config.sets import CoreConfigSet, EnvConfigSet
    from tox.execute.api import Execute, ExecuteStatus, Outcome, StdinSource
    from tox.journal import EnvJournal
    from tox.report import OutErr, ToxHandler

    from .installer import InstallArguments, Installer

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


class ToxEnvCreateArgs(NamedTuple):
    """Arguments to pass on when creating a tox environment.

    :param conf: the configuration of the environment
    :param core: the core configuration of tox
    :param options: the parsed command line options
    :param journal: the journal the environment records its results in
    :param log_handler: the handler that reports the output of the environment

    """

    conf: EnvConfigSet
    core: CoreConfigSet
    options: Parsed
    journal: EnvJournal
    log_handler: ToxHandler


class ToxEnv(ABC):  # ruff:ignore[too-many-public-methods]  # public facade
    """A tox environment."""

    _needs_python_record: ClassVar[bool] = False
    _locks_before_setup: ClassVar[bool] = False

    def __init__(self, create_args: ToxEnvCreateArgs) -> None:
        """Create a new tox environment.

        :param create_args: tox env create args

        """
        self.journal: EnvJournal = create_args.journal  #: handler to the tox reporting system
        self.conf: EnvConfigSet = create_args.conf  #: the config set to use for this environment
        self.core: CoreConfigSet = create_args.core  #: the core tox config set
        self.options: Parsed = create_args.options  #: CLI options
        self.log_handler: ToxHandler = create_args.log_handler  #: handler to the tox reporting system

        #: encode the run state of various methods (setup/clean/etc)
        self._run_state = {"setup": False, "setup_complete": False, "clean": False, "teardown": False}
        self._paths_private: list[Path] = []  #: a property holding the PATH environment variables
        self._hidden_outcomes: list[Outcome] | None = []
        self._env_vars = _EnvVars()
        self._suspended_out_err: OutErr | None = None
        self._interruption = _Interruption()
        self._log_id = 0

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.conf['env_name']})"

    @property
    def _has_display_suspended(self) -> bool:
        return self._suspended_out_err is not None

    @property
    def interrupt_requested(self) -> bool:
        """Whether the environment was asked to stop."""
        return self._interruption.requested

    @property
    def setup_complete(self) -> bool:
        """Whether setup completed successfully during this invocation."""
        return self._run_state["setup_complete"]

    @staticmethod
    @abstractmethod
    def id() -> str:
        """The identifier of the tox environment type, used to select it in the configuration.

        :returns: the identifier

        """
        raise NotImplementedError

    def _install(self, arguments: InstallArguments, section: str, of_type: str) -> None:
        from tox.plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

        MANAGER.tox_on_install(self, arguments, section, of_type)
        self.installer.install(arguments, section, of_type)

    @property
    @abstractmethod
    def installer(self) -> Installer[ToxEnv]:
        """The installer that installs the packages of the environment."""
        raise NotImplementedError

    def register_config(self) -> None:
        """Register the configuration keys every tox environment has, such as its name and labels."""
        self.conf.add_constant(
            keys=["env_name", "envname"],
            desc="the name of the tox environment",
            value=self.conf.name,
        )
        self.conf.add_config(
            keys=["labels"],
            of_type=set[str],
            default=set(),
            desc="labels attached to the tox environment",
        )
        self.conf.add_config(
            keys=["env_dir", "envdir"],
            of_type=Path,
            # add_config fixes the default callback signature
            default=lambda conf, name: conf.core.get("work_dir", Path) / self.name,  # ruff:ignore[unused-lambda-parameter]
            post_process=self._relative_to_tox_root,
            desc="directory assigned to the tox environment",
        )
        self.conf.add_config(
            keys=["env_tmp_dir", "envtmpdir"],
            of_type=Path,
            # add_config fixes the default callback signature
            default=lambda conf, name: conf.core.get("work_dir", Path) / self.name / "tmp",  # ruff:ignore[unused-lambda-parameter]
            post_process=self._relative_to_tox_root,
            desc="a folder that is always reset at the start of the run",
        )
        self.conf.add_config(
            keys=["env_log_dir", "envlogdir"],
            of_type=Path,
            # add_config fixes the default callback signature
            default=lambda conf, name: conf.core.get("work_dir", Path) / self.name / "log",  # ruff:ignore[unused-lambda-parameter]
            post_process=self._relative_to_tox_root,
            desc="a folder for logging where tox will put logs of tool invocation",
        )
        self.executor.register_conf(self)
        self.conf.configure_set_env_loaders(self._default_set_env, self._exported_set_env)
        self.conf.add_config(
            keys=["platform"],
            of_type=str,
            default="",
            desc="run on platforms that match this regular expression (empty means any platform)",
        )

        def pass_env_post_process(values: list[str]) -> list[str]:
            values.extend(self._default_pass_env())
            return validate_pass_env(sorted(set(values)), "pass_env")

        def disallow_pass_env_post_process(values: list[str]) -> list[str]:
            return validate_pass_env(values, "disallow_pass_env")

        def validate_pass_env(values: list[str], key: str) -> list[str]:
            whitespace = set(string.whitespace)
            if invalid := [v for v in values if not whitespace.isdisjoint(v)]:
                invalid_repr = ", ".join(map(repr, invalid))
                msg = (
                    f"{key} values cannot contain whitespace, use comma to have multiple values in a single line,"
                    f" invalid values found {invalid_repr}"
                )
                raise Fail(msg)
            return values

        self.conf.add_config(
            keys=["pass_env", "passenv"],
            of_type=list[str],
            default=[],
            desc="environment variables to pass on to the tox environment",
            post_process=pass_env_post_process,
        )
        self.conf.add_config(
            keys=["disallow_pass_env"],
            of_type=list[str],
            default=[],
            desc="environment variable patterns to exclude after pass_env glob expansion",
            post_process=disallow_pass_env_post_process,
        )
        self.conf.add_config(
            "parallel_show_output",
            of_type=bool,
            default=False,
            desc="if set to True the content of the output will always be shown  when running in parallel mode",
        )
        self.conf.add_config(
            "recreate",
            of_type=bool,
            default=self._recreate_default,
            desc="always recreate virtual environment if this option is true, otherwise leave it up to tox",
        )
        self.conf.add_config(
            "allowlist_externals",
            of_type=list[str],
            default=[],
            desc="external command glob to allow calling",
        )
        assert self.installer is not None  # ruff:ignore[assert] # trigger installer creation to allow config registration

    @property
    def name(self) -> str:
        """The name of the tox environment, such as ``py313``."""
        return self.conf.get("env_name", str)

    def _relative_to_tox_root(self, value: Path) -> Path:
        if not value.is_absolute():
            value = self.core.get("tox_root", Path) / value
        return value

    @property
    @abstractmethod
    def executor(self) -> Execute:
        """The executor that runs the commands of the environment."""
        raise NotImplementedError

    def _default_set_env(self) -> dict[str, str]:  # ruff:ignore[unused-self]  # override keeps self
        return {}

    def _exported_set_env(self) -> dict[str, Callable[[], str]]:
        # Feeds set_env, so tox config shows what commands get. PATH and TOX_PACKAGE stay out: the virtual environment
        # paths need the interpreter resolved and the package needs a build, neither of which tox config should pay for.
        return {
            "TOX_ENV_NAME": lambda: self.name,
            "TOX_WORK_DIR": lambda: str(self.core["work_dir"]),
            "TOX_ENV_DIR": lambda: str(self.conf["env_dir"]),
        }

    def _default_pass_env(self) -> list[str]:  # ruff:ignore[unused-self]  # override keeps self
        env = [
            "https_proxy",  # HTTP proxy configuration
            "http_proxy",  # HTTP proxy configuration
            "no_proxy",  # HTTP proxy configuration
            "LANG",  # localization
            "LANGUAGE",  # localization
            "CURL_CA_BUNDLE",  # curl certificates
            "SSL_CERT_FILE",  # https certificates
            "CC",  # C compiler command
            "CFLAGS",  # C compiler flags
            "CCSHARED",  # compiler flags used to build a shared library
            "CXX",  # C++ compiler command
            "CPPFLAGS",  # C++ compiler flags
            "LD_LIBRARY_PATH",  # location of libs
            "LDFLAGS",  # linker flags
            "HOME",  # needed for `os.path.expanduser()` on non-Windows systems
            "FORCE_COLOR",  # force color output
            "NO_COLOR",  # disable color output
            "NETRC",  # used by pip and netrc modules
            "PYTHON_GIL",  # allows controlling python gil
        ]
        if sys.stdout.isatty():  # if we're on a interactive shell pass on the TERM and TERMINFO
            env.extend(("TERM", "TERMINFO"))  # needed when TERM isn't in system terminfo db
        if sys.platform == "win32":  # pragma: win32 cover
            env.extend(
                [
                    "TEMP",  # temporary file location
                    "TMP",  # temporary file location
                    "USERPROFILE",  # needed for `os.path.expanduser()`
                    "PATHEXT",  # needed for discovering executables
                    "MSYSTEM",  # controls paths printed format
                    "WINDIR",  # base path to system executables and DLLs
                ],
            )
        else:  # pragma: win32 no cover
            env.extend(
                [
                    "TMPDIR",  # temporary file location
                    "NIX_LD",  # nix-ld loader
                    "NIX_LD_LIBRARY_PATH",  # nix-ld library path
                    "SSH_AGENT_PID",  # ssh-agent process ID
                    "SSH_AUTH_SOCK",  # ssh-agent socket path
                ],
            )
        return env

    def _recreate_default(  # override signature
        self,
        conf: Config,  # ruff:ignore[unused-method-parameter]  # override signature
        value: str | None,  # ruff:ignore[unused-method-parameter]  # override signature
    ) -> bool:
        return self.options.recreate

    def setup(self) -> None:
        """Setup the tox environment.

        :raises tox.tox_env.errors.Fail: when a link on the way to the work directory leads to a directory tox did not
            create

        """
        if self._run_state["setup"] is False:  # pragma: no branch  # other outcome untested
            self._platform_check()
            if link_msg := work_dir_link_error(self.core, self.options):
                raise Fail(link_msg)
            # before recreate_commands or setup create it as a parent with the umask: group-writable environments must
            # stay unreachable
            ensure_tox_dir(self.core.get("work_dir", Path), self.core.get("tox_root", Path))
            recreate = self.conf.get("recreate", bool)
            if not (recreate and self.options.recreate):
                self._check_env_record()
            if recreate:
                self._clean(transitive=True)
            try:
                self._setup_env()
                self._setup_with_env()
            except Recreate as exception:  # once we might try over
                if recreate:  # pragma: no cover  # setup already retried
                    return
                logging.warning("recreate env because %s", redact_argv([str(exception.args[0])])[0])
                self._clean(transitive=False)
                self._setup_env()
                self._setup_with_env()
            else:
                self._done_with_setup()
            finally:
                self._run_state["setup"] = True
            self._run_state["setup_complete"] = True

    def _platform_check(self) -> None:
        if platform_str := self.conf.get("platform", str):
            try:
                match = re.fullmatch(platform_str, self.runs_on_platform)
            except re.error as exc:
                msg = f"invalid platform regular expression {platform_str!r}: {exc}"
                raise HandledError(msg) from exc
            if match is None:
                msg = f"platform {self.runs_on_platform} does not match {platform_str}"
                raise Skip(msg)

    @property
    @abstractmethod
    def runs_on_platform(self) -> str:
        """The platform the environment runs on, such as ``unix`` or ``win32``."""
        raise NotImplementedError

    def _check_env_record(self) -> None:
        env_dir: Final[Path] = self.env_dir
        self._refuse_link_above(env_dir)
        if env_dir.is_symlink() or is_junction(env_dir) or not env_dir.is_dir():
            return
        for directory in (self.env_tmp_dir, self.env_log_dir):
            self._refuse_link_above(directory)
        if self.cache.has_env_record(python=self._needs_python_record):
            return
        # Setup empties both. Their defaults ignore env_dir, so tox devenv leaves them here without a record.
        leftovers: Final[set[Path]] = {
            directory
            for directory in (self.env_tmp_dir, self.env_log_dir)
            if directory.is_dir() and not directory.is_symlink() and not is_junction(directory)
        }
        # Packaging and provisioning take a lock inside the environment before setup.
        accepts_lock = self._locks_before_setup or self.conf.name == self.core["provision_tox_env"]
        if any(
            not accepts_lock or entry.name != "file.lock" or entry.is_symlink() or not entry.is_file()
            for entry in env_dir.iterdir()
            if entry not in leftovers
        ):
            advice = (
                "Environment recreation is disabled. Inspect the directory and move it aside."
                if self.options.recreate
                else "Inspect the directory before running tox with --recreate."
            )
            msg = f"{env_dir} has no usable .tox-info.json. {advice}"
            raise HandledError(msg)

    @property
    def env_dir(self) -> Path:
        """The environment folder of the tox environment."""
        return self.conf.get("env_dir", Path)

    def _refuse_link_above(self, directory: Path) -> None:
        # emptying a directory replaces a link at its last component but follows one above it; the work dir vouches for
        # what sits below it and may itself be a link, the project root for the rest of the project
        tox_root: Final[Path] = self.core.get("tox_root", Path)
        work_dir: Final[Path] = Path(os.path.normpath(self.core.get("work_dir", Path)))
        plain: Final[Path] = Path(os.path.normpath(directory))
        base: Final[Path] = work_dir if plain.is_relative_to(work_dir) else tox_root
        candidates: Final[list[Path]] = [parent for parent in plain.parents if base in parent.parents]
        # a ``..`` resolves against the target of a link it climbs out of, which the normalized path no longer names
        parts: Final[tuple[str, ...]] = directory.parts
        pending = 0
        for index in range(len(parts) - 1, 0, -1):
            if parts[index] == "..":
                pending += 1
            elif pending:
                pending -= 1
                climbed = Path(*parts[: index + 1])
                if tox_root in Path(os.path.normpath(climbed)).parents:
                    candidates.append(climbed)
        for parent in candidates:
            if parent.is_symlink() or is_junction(parent):
                msg = f"{parent} is a link where this environment should keep its files; delete it"
                raise Fail(msg)

    @property
    def env_tmp_dir(self) -> Path:
        """The temp folder of the tox environment."""
        return self.conf.get("env_tmp_dir", Path)

    @property
    def env_log_dir(self) -> Path:
        """The log folder of the tox environment."""
        return self.conf.get("env_log_dir", Path)

    @property
    def cache(self) -> Info:
        """The cache of the environment, which stores the state of its last setup."""
        return Info(self.env_dir)

    # base signature shared by subclasses
    def _clean(self, transitive: bool = False) -> None:  # ruff:ignore[unused-method-parameter, boolean-annotated-positional-parameter, boolean-positional-parameter-default]
        if self._run_state["clean"]:  # pragma: no branch  # other outcome untested
            return  # pragma: no cover  # untested error path
        env_dir: Final[Path] = self.env_dir
        self._refuse_link_above(env_dir)
        if env_dir.exists() or env_dir.is_symlink() or is_junction(env_dir):
            ensure_tox_dir(self.core.get("work_dir", Path), self.core.get("tox_root", Path))
            _LOGGER.warning("remove tox env folder %s", env_dir)
            # retract the redirect so nothing points at the environment while it rebuilds
            if self.core.get_optional("venv_redirect", bool) is not False:
                forget_venv_redirect(self.core.get("tox_root", Path), env_dir)
            ensure_empty_dir(env_dir, except_filename="file.lock")
        self._log_id = 0  # we deleted logs, so start over counter
        self.cache.reset()
        self._run_state.update({"setup": False, "setup_complete": False, "clean": True})

    def _setup_env(self) -> None:
        self._prepare_env_dir()
        conf = {"name": self.conf.name, "type": type(self).__name__}
        with self.cache.compare(conf, ToxEnv.__name__) as (eq, old):
            if eq is False and old is not None:  # pragma: no branch  # recreate if already created and not equals
                msg = f"env type changed from {old} to {conf}"
                raise Recreate(msg)
        self._handle_env_tmp_dir()
        self._handle_core_tmp_dir()
        ensure_empty_dir(self.env_log_dir)

    def _prepare_env_dir(self) -> None:
        if self.env_dir.is_symlink() or is_junction(self.env_dir):
            link_msg: Final[str] = f"{self.env_dir} is a link where this environment should live; delete it"
            raise Fail(link_msg)
        for directory in (self.env_dir, self.env_tmp_dir, self.env_log_dir):
            self._refuse_link_above(directory)
        if self.env_dir.is_file() and not release_venv_redirect(
            self.env_dir,
            lambda target: target.is_relative_to(normalize_venv_path(self.core.get("work_dir", Path))),
        ):
            msg = f"{self.env_dir} is a file where this environment should live and not a redirect tox wrote; delete it"
            raise Fail(msg)

    def _handle_env_tmp_dir(self) -> None:
        env_tmp_dir: Final[Path] = self.env_tmp_dir
        if (
            env_tmp_dir.is_symlink()
            or is_junction(env_tmp_dir)
            or (env_tmp_dir.exists() and (not env_tmp_dir.is_dir() or next(env_tmp_dir.iterdir(), None) is not None))
        ):
            _LOGGER.debug("clear env temp folder %s", env_tmp_dir)
            ensure_empty_dir(env_tmp_dir)
        env_tmp_dir.mkdir(parents=True, exist_ok=True)

    def _handle_core_tmp_dir(self) -> None:
        temp_dir: Final[Path] = self.core.get("temp_dir", Path)
        if self.core.get("work_dir", Path) in temp_dir.parents:
            unlink_if_link(temp_dir)
        ensure_private_dir(temp_dir)
        ensure_cachedir_tag(self.core["work_dir"])
        ensure_gitignore(self.core.get("work_dir", Path))

    def _setup_with_env(self) -> None:  # ruff:ignore[empty-method-without-abstract-decorator] # empty abstract base class
        pass

    def _done_with_setup(self) -> None:  # ruff:ignore[empty-method-without-abstract-decorator] # empty abstract base class
        ...

    def teardown(self) -> None:
        """Tear the environment down, once, and notify the plugins that it is torn down."""
        if not self._run_state["teardown"]:
            try:
                self._teardown()
            finally:
                # avoids an import cycle
                from tox.plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]

                MANAGER.tox_env_teardown(self)
                self._run_state["teardown"] = True

    def _teardown(self) -> None:  # ruff:ignore[empty-method-without-abstract-decorator] # empty abstract base class
        pass

    def execute(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        cmd: Sequence[Path | str],
        stdin: StdinSource,
        show: bool | None = None,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        cwd: Path | None = None,
        run_id: str = "",
        executor: Execute | None = None,
        *,
        capture: bool = False,
        redactors: Sequence[Callable[[str], str]] = (),
    ) -> Outcome:
        """Execute a command and wait for its outcome.

        :param cmd: executable and arguments
        :param stdin: permitted standard input source
        :param show: whether to display output, or ``None`` to follow verbosity
        :param cwd: working directory, or ``None`` for the project root
        :param run_id: label for command logs
        :param executor: executor override, or ``None`` for this environment's executor
        :param capture: capture output even in no-capture mode
        :param redactors: additional length-preserving masks for displayed arguments

        :returns: completed command outcome

        :raises SystemExit: if execution was interrupted
        :raises ValueError: if the command is empty
        :raises RuntimeError: when the execution produced no outcome

        """
        with self.execute_async(
            cmd, stdin, show, cwd, run_id, executor, capture=capture, redactors=redactors
        ) as status:
            while status.wait() is None:
                pass  # pragma: no cover  # untested error path
        if status.outcome is None:  # pragma: no cover # this should not happen
            raise RuntimeError  # pragma: no cover  # untested error path
        return status.outcome

    @contextmanager
    def execute_async(  # ruff:ignore[too-many-parameters]  # public signature
        self,
        cmd: Sequence[Path | str],
        stdin: StdinSource,
        show: bool | None = None,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        cwd: Path | None = None,
        run_id: str = "",
        executor: Execute | None = None,
        *,
        capture: bool = False,
        redactors: Sequence[Callable[[str], str]] = (),
    ) -> Generator[ExecuteStatus, None, None]:
        """Run a command while exposing its execution status.

        :param cmd: executable and arguments
        :param stdin: permitted standard input source
        :param show: whether to display output, or ``None`` to follow verbosity
        :param cwd: working directory, or ``None`` for the project root
        :param run_id: label for command logs
        :param executor: executor override, or ``None`` for this environment's executor
        :param capture: capture output even in no-capture mode
        :param redactors: additional length-preserving masks for displayed arguments

        :raises SystemExit: if execution was interrupted
        :raises ValueError: if the command is empty

        :yields: context manager yielding the command's execution status

        """
        interruption = self._interruption
        if interruption.stopped:
            raise SystemExit(-2)  # pragma: no cover  # untested error path
        if cwd is None:
            cwd = cast("Path", self.core["tox_root"])
        if show is None:
            show = self.options.verbosity > 3  # ruff:ignore[magic-value-comparison]  # fixed protocol value
        request = ExecuteRequest(
            cmd,
            cwd,
            self.environment_variables,
            stdin,
            run_id,
            allow=self._allow_externals,
            capture=capture,
            redactors=redactors,
        )
        if request.cwd == _CWD:
            repr_cwd = ""
        else:
            try:
                repr_cwd = f" {_CWD.relative_to(cwd)}"
            except ValueError:
                repr_cwd = f" {cwd}"
        _LOGGER.warning("%s%s> %s", run_id, repr_cwd, request.shell_cmd_redacted)
        out_err = self.log_handler.stdout, self.log_handler.stderr
        if executor is None:
            executor = self.executor
        with self._execute_call(executor, out_err, request, show) as execute_status:
            execute_id = id(execute_status)
            try:
                interruption.running[execute_id] = execute_status
                if interruption.stopped:
                    # an interrupt that arrived while the command was starting did not see it in running
                    execute_status.interrupt()
                yield execute_status
            finally:
                interruption.running.pop(execute_id)
        if show and self._hidden_outcomes is not None and execute_status.outcome is not None:
            # if it gets canceled before even starting
            self._hidden_outcomes.append(execute_status.outcome)
        if self.journal and execute_status.outcome is not None:
            self.journal.add_execute(execute_status.outcome, run_id)
        self._log_execute(request, execute_status)

    @property
    def environment_variables(self) -> dict[str, str]:
        """The environment variables the commands of the environment run with."""
        if self._env_vars.resolving:
            # Re-entrant call: set_env resolution triggered a substitution (e.g. {env_site_packages_dir})
            # that requires the virtualenv session, which needs environment_variables to be built first.
            # Return pass_env + PATH without set_env to break the cycle.
            result = self._load_pass_env(self.conf["pass_env"])
            result["PATH"] = self._make_path()
            return result

        pass_env = self.conf.get("pass_env", list[str])
        self._env_vars.resolving = True
        try:
            set_env = self.conf.get("set_env", SetEnv)
        finally:
            self._env_vars.resolving = False
        if self._env_vars.pass_env == pass_env and not set_env.changed and self._env_vars.values is not None:
            return self._env_vars.values

        result = self._load_pass_env(pass_env)
        if disallow := self.conf["disallow_pass_env"]:
            disallow_patterns = [re.compile(fnmatch.translate(e), re.IGNORECASE) for e in disallow]
            result = {k: v for k, v in result.items() if not any(p.match(k) for p in disallow_patterns)}
        # load/paths_env might trigger a load of the environment variables, set result here, returns current state
        self._env_vars.values, self._env_vars.pass_env, set_env.changed = result, pass_env.copy(), False
        # set PATH here in case setting and environment variable requires access to the environment variable PATH
        result["PATH"] = self._make_path()
        self._env_vars.resolving = True
        set_path = False
        try:
            for key in set_env:
                name = "PATH" if sys.platform == "win32" and key.upper() == "PATH" else key
                result[name] = set_env.load(key)
                set_path = set_path or name == "PATH"
        finally:
            self._env_vars.resolving = False
        # if set_env modified PATH, re-prepend virtual-env paths (deduped) so they always come first
        if self._paths and set_path:
            result["PATH"] = self._make_path(result["PATH"])
        if (ci := os.environ.get("CI")) is not None:
            result["__TOX_ENVIRONMENT_VARIABLE_ORIGINAL_CI"] = ci
        return result

    @staticmethod
    def _load_pass_env(pass_env: list[str]) -> dict[str, str]:
        patterns = [re.compile(fnmatch.translate(e), re.IGNORECASE) for e in pass_env]
        result: dict[str, str] = {e: v for e, v in os.environ.items() if any(p.match(e) for p in patterns)}
        return result

    def _make_path(self, existing: str | None = None) -> str:
        values = dict.fromkeys(str(i) for i in self._paths)
        if existing is None:
            existing = os.environ.get("PATH", "")
        if existing:
            values.update(dict.fromkeys(existing.split(os.pathsep)))
        return os.pathsep.join(values)

    @property
    def _paths(self) -> list[Path]:
        return self._paths_private

    @_paths.setter
    def _paths(self, value: list[Path]) -> None:
        self._paths_private = value
        # Invalidate cached env vars so they rebuild on next access, preserving set_env PATH modifications.
        self._env_vars.values = None

    @property
    def _allow_externals(self) -> list[str]:
        result: list[str] = [EnvironmentDirectoryPattern(str(path)) for path in self._paths]
        result.extend(i.strip() for i in self.conf["allowlist_externals"])
        return result

    @contextmanager
    def _execute_call(
        self,
        executor: Execute,
        out_err: OutErr,
        request: ExecuteRequest,
        show: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> Generator[ExecuteStatus, None, None]:
        with executor.call(
            request=request,
            env=self,
            show=show,
            out_err=out_err,
        ) as execute_status:
            yield execute_status

    def _log_execute(self, request: ExecuteRequest, status: ExecuteStatus) -> None:
        self._log_id += 1
        self._write_execute_log(self.name, self.env_log_dir / f"{self._log_id}-{request.run_id}.log", request, status)

    @staticmethod
    def _write_execute_log(env_name: str, log_file: Path, request: ExecuteRequest, status: ExecuteStatus) -> None:
        if not log_file.parent.exists():
            log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("wt", encoding="utf-8") as file:
            file.write(f"name: {env_name}\n")
            file.write(f"run_id: {request.run_id}\n")
            msg = "".join(
                f"env {env_key}: {redact_value(name=env_key, value=env_value)}\n"
                for env_key, env_value in sorted(request.env.items())
            )
            file.write(msg)
            for meta_key, meta_value in status.metadata.items():
                file.write(f"metadata {meta_key}: {meta_value}\n")
            file.write(f"cwd: {request.cwd}\n")
            file.write(f"allow: {':'.join(['*'] if request.allow is None else request.allow)}\n")
            file.write(f"cmd: {request.shell_cmd_redacted}\n")
            file.write(f"exit_code: {status.exit_code}\n")
        with log_file.open("ab") as file_b:
            if status.out:
                file_b.write(status.out)
            if status.err:  # pragma: no branch  # other outcome untested
                file_b.write(os.linesep.encode())
                file_b.write(b"standard error:")
                file_b.write(os.linesep.encode())
                file_b.write(status.err)

    def interrupt(self) -> None:
        """Interrupt the execution of a tox environment."""
        if self._interruption.requested:
            logging.warning("second interrupt received for tox environment: %s - forcing full stop", self.conf.name)
            self._interruption.forced = True
        else:
            logging.warning("interrupt tox environment: %s", self.conf.name)
            self._interruption.requested = True
        for status in list(self._interruption.running.values()):
            status.interrupt()

    @contextmanager
    # keeps the existing signature
    def allow_post_commands_after_interrupt(self, enabled: bool) -> Generator[None, None, None]:  # ruff:ignore[boolean-annotated-positional-parameter]
        """Context manager to allow commands_post execution after interrupt when enabled.

        :param enabled: whether ``commands_post`` may run after an interrupt

        :yields: nothing, ``commands_post`` runs inside the block

        """
        if enabled and self._interruption.requested and not self._interruption.forced:
            self._interruption.allow_execution = True
        try:
            yield
        finally:
            self._interruption.allow_execution = False

    @contextmanager
    def display_context(  # keeps the signature
        self,
        suspend: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> Generator[None, None, None]:
        """Context manager that suspends the display of the environment output, when asked to.

        :param suspend: whether to suspend the display

        :yields: ``None``, the block runs with the display in the requested state

        """
        with self._log_context(), self.log_handler.suspend_out_err(suspend, self._suspended_out_err) as out_err:
            if suspend:  # only set if suspended
                self._suspended_out_err = out_err
            yield

    @contextmanager
    def _log_context(self) -> Generator[None, None, None]:
        with self.log_handler.with_context(self.conf.name):
            yield

    def close_and_read_out_err(self) -> tuple[bytes, bytes] | None:
        """Close the suspended output and read what it captured.

        :returns: the captured standard output and standard error, or ``None`` when nothing was suspended

        """
        if self._suspended_out_err is None:  # pragma: no branch  # other outcome untested
            return None  # pragma: no cover  # untested error path
        (out, err), self._suspended_out_err = self._suspended_out_err, None
        out_b, err_b = cast("BytesIO", out.buffer).getvalue(), cast("BytesIO", err.buffer).getvalue()
        out.close()
        err.close()
        return out_b, err_b


class _EnvVars:
    __slots__ = ("pass_env", "resolving", "values")

    def __init__(self) -> None:
        # The variables last built, cached until `pass_env` or `set_env` changes.
        self.values: dict[str, str] | None = None
        self.pass_env: list[str] = []
        # Set while `set_env` resolves, which can ask for the variables again.
        self.resolving = False


class _Interruption:
    __slots__ = ("allow_execution", "forced", "requested", "running")

    def __init__(self) -> None:
        self.running: dict[int, ExecuteStatus] = {}
        self.requested = False
        # A second interrupt stops everything, `commands_post` included.
        self.forced = False
        self.allow_execution = False

    @property
    def stopped(self) -> bool:
        return self.forced or (self.requested and not self.allow_execution)


def work_dir_link_error(core: CoreConfigSet, options: Parsed) -> str | None:
    """Check the links on the way to the work directory, see :func:`tox.util.path.check_work_dir_link`.

    :param core: the core configuration
    :param options: the parsed command line options

    :returns: why tox must not use the work directory, ``None`` when it may

    """
    # loading the configuration resolves a --workdir through its links, so check the path as given
    work_dir: Final[Path] = options.work_dir.absolute() if options.work_dir else core["work_dir"]
    return check_work_dir_link(work_dir, core["tox_root"])


def ensure_tox_dir(path: Path, trust_root: Path) -> None:
    """Create a directory tox owns, and its parents, readable only by the current user.

    :param path: the directory to create
    :param trust_root: the project directory, whose writers may also change the directory

    :raises tox.report.HandledError: when a file is where the directory, or one of its parents, should be, or when an
        account that cannot change the project can change the directory

    """
    try:
        ensure_private_dir(path)
    except (FileExistsError, NotADirectoryError) as exception:
        msg = f"cannot create the directory {path}: a file is in the way"
        raise HandledError(msg) from exception
    if sys.platform != "win32":
        # an existing directory is kept as found, and tox runs the environments it holds
        try:
            ensure_private_path(path, trust_root, os.geteuid(), "directory")
        except PermissionError as exception:
            raise HandledError(str(exception)) from exception


_CWD: Final[Path] = Path.cwd()


__all__ = [
    "ToxEnv",
    "ToxEnvCreateArgs",
    "ensure_tox_dir",
    "redact_value",
    "work_dir_link_error",
]
