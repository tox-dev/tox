from __future__ import annotations

__lazy_modules__ = [
    "collections",
    "collections.abc",
    "functools",
    "hashlib",
    "json",
    "logging",
    "operator",
    "packaging.requirements",
    "packaging.utils",
    "pathlib",
    "tox.config.types",
    "tox.execute.request",
    "tox.tox_env.errors",
    "tox.tox_env.python.package",
    "tox.tox_env.python.pylock",
    "tox.util.redact",
    "urllib.error",
    "urllib.parse",
    f"{__spec__.parent}.req.file",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.req.util",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.req_file",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import hashlib
import json
import logging
import operator
import re
import sys
from abc import ABC, abstractmethod
from collections import defaultdict
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

from packaging.requirements import Requirement
from packaging.utils import NormalizedName, canonicalize_name

from tox.config.types import Command, InstallCommand, InstallLiteral, InstallPlaceholder
from tox.execute.request import StdinSource
from tox.tox_env.errors import Fail, Recreate
from tox.tox_env.installer import InstallArguments, Installer
from tox.tox_env.python.api import Python
from tox.tox_env.python.package import (
    EditableLegacyPackage,
    EditablePackage,
    PythonPackageToxEnv,
    SdistPackage,
    WheelPackage,
)
from tox.tox_env.python.pylock import Pylock
from tox.util.redact import redact_argv
from tox.util.typing_compat import override

from .req.file import spans_lines
from .req.util import check_url_directory, reads_as_path
from .req_file import PythonConstraints, PythonDeps

if TYPE_CHECKING:
    from tox.config.main import Config
    from tox.tox_env.package import Package
    from tox.util.json_types import JsonValue

    from .req.file import ParsedRequirement


class PythonInstallerListDependencies(Installer[Python], ABC):
    # keeps the existing signature
    """An installer that can list the packages installed in the environment.

    :param tox_env: the environment to install packages into
    :param with_list_deps: whether to list the installed packages

    """

    def __init__(self, tox_env: Python, with_list_deps: bool = True) -> None:  # ruff:ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default]  # public signature
        self._with_list_deps = with_list_deps
        super().__init__(tox_env)

    @override
    def _register_config(self) -> None:
        if self._with_list_deps:  # pragma: no branch  # other outcome untested
            self._env.conf.add_config(
                keys=["list_dependencies_command"],
                of_type=Command,
                default=Command(self.freeze_cmd()),
                desc="command used to list installed packages",
            )

    @abstractmethod
    def freeze_cmd(self) -> list[str]:
        """Get the command that lists the installed packages.

        :returns: the command

        """
        raise NotImplementedError

    @override
    def installed(self) -> list[str]:
        cmd = self._env.conf.get("list_dependencies_command", Command)
        result = self._env.execute(cmd=cmd.args, stdin=StdinSource.OFF, run_id="freeze", show=False, capture=True)
        result.assert_success()
        # str.splitlines() also breaks at characters such as U+2028 that pip freeze keeps inside a line
        return [line for line in result.out.replace("\r\n", "\n").split("\n") if line]


_AS_CONSTRAINT_PATTERN: Final[re.Pattern[str]] = re.compile(r"\[[^\]]*\]$")

_PIP_ENV_VAR_PATTERN: Final[re.Pattern[str]] = re.compile(r"\$\{([A-Z0-9_]+)\}")


class Pip(PythonInstallerListDependencies):
    """Pip is a python installer that can install packages as defined by PEP-508 and PEP-517."""

    @override
    def _register_config(self) -> None:
        super()._register_config()
        root = self._env.core["toxinidir"]
        self._env.conf.add_config(
            keys=["pip_pre"],
            of_type=bool,
            default=False,
            desc="install the latest available pre-release (alpha/beta/rc) of dependencies without a specified version",
        )
        self._env.conf.add_config(
            keys=["install_command"],
            of_type=Command,
            default=self.default_install_command,
            post_process=self.post_process_install_command,
            desc="command used to install packages",
        )
        self._env.conf.add_config(
            keys=["constraints"],
            of_type=PythonConstraints,
            factory=partial(
                PythonConstraints.factory, root, environment_provider=lambda: self._env.environment_variables
            ),
            default=PythonConstraints("", root),
            desc="constraints to apply to installed python dependencies",
        )
        self._env.conf.add_config(
            keys=["constrain_package_deps"],
            of_type=bool,
            default=False,
            desc="If true, apply constraints during install_package_deps.",
        )
        self._env.conf.add_config(
            keys=["use_frozen_constraints"],
            of_type=bool,
            default=False,
            desc="Use the exact versions of installed deps as constraints, otherwise use the listed deps.",
        )

    def default_install_command(  # override signature
        self,
        conf: Config,  # ruff:ignore[unused-method-parameter]  # override signature
        env_name: str | None,  # ruff:ignore[unused-method-parameter]  # override signature
    ) -> Command:
        # Python 2 spells isolation as -E
        """Get the default command that installs packages with pip.

        :param conf: the configuration of the environment
        :param env_name: the name of the environment

        :returns: the install command

        """
        isolated_flag = "-E" if self._env.base_python.version_info.major == 2 else "-I"  # ruff:ignore[magic-value-comparison]  # Python 2 only takes -E
        return InstallCommand([
            "python",
            isolated_flag,
            "-m",
            "pip",
            "install",
            InstallPlaceholder("{opts}"),
            InstallPlaceholder("{packages}"),
        ])

    def post_process_install_command(self, cmd: Command) -> Command:
        """Add the options that the configuration asks for to the install command.

        :param cmd: the install command

        :returns: the install command with the options

        """
        install_command = cmd.args
        pip_pre = self._env.conf.get("pip_pre", bool)
        if (opts_at := self.install_slot(cmd, "{opts}")) == len(install_command):
            if pip_pre:
                install_command.append("--pre")
        elif pip_pre:
            install_command[opts_at] = "--pre"
        else:
            install_command.pop(opts_at)
        return cmd

    @staticmethod
    def install_slot(command: Command, placeholder: str) -> int:
        """Find the first install placeholder, skipping literal arguments with the same text.

        Plugins that override ``post_process_install_command`` can use ``Pip.install_slot(cmd, "{opts}")`` to locate the
        options before changing ``cmd.args``.

        :param command: the install command
        :param placeholder: ``{opts}`` or ``{packages}``

        :returns: the index in ``command.args``, or ``len(command.args)`` if the placeholder is absent

        """
        return next(
            (
                index
                for index, arg in enumerate(command.args)
                if arg == placeholder and not isinstance(arg, InstallLiteral)
            ),
            len(command.args),
        )

    @override
    def freeze_cmd(self) -> list[str]:
        # The target may predate -I or be unavailable when tox prints the configuration.
        launcher = (
            "import sys; sys.path[:] = filter(None, sys.path); import runpy; "
            "runpy.run_module('pip', run_name='__main__', alter_sys=True)"
        )
        return ["python", "-Es", "-c", launcher, "freeze", "--all"]

    @override
    def install(self, arguments: InstallArguments, section: str, of_type: str) -> None:
        if isinstance(arguments, PythonDeps):
            self._install_requirement_file(arguments, section, of_type)
        elif isinstance(arguments, Pylock):
            self._install_pylock(arguments, section, of_type)
        elif isinstance(arguments, Sequence):
            self._install_list_of_deps(arguments, section, of_type)
        else:
            logging.warning("pip cannot install %r", arguments)
            raise SystemExit(1)

    def _install_requirement_file(self, arguments: PythonDeps, section: str, of_type: str) -> None:
        new_requirements: list[str] = []
        new_constraints: list[str] = []

        try:
            new_options, new_reqs = arguments.unroll()
        except (ValueError, URLError) as exception:
            msg = f"{arguments.redact(str(exception))} for tox env py within deps"
            raise Fail(msg) from None
        for req in new_reqs:
            (new_constraints if req.startswith("-c ") else new_requirements).append(req)

        try:
            _, new_reqs = self.constraints.unroll()
        except (ValueError, URLError) as exception:
            msg = f"{self.constraints.redact(str(exception))} for tox env py within constraints"
            raise Fail(msg) from None
        new_constraints.extend(new_reqs)

        constraint_options: Final[dict[str, bool]] = {
            "constrain_package_deps": self.constrain_package_deps,
            "use_frozen_constraints": self.use_frozen_constraints,
        }
        new: Final[dict[str, JsonValue]] = {
            "redaction_format": 2,
            "options": new_options,
            "requirements": new_requirements,
            "constraints": new_constraints,
            "constraint_options": constraint_options,
            **self._install_options(),
            **self._forced_root_pins(arguments),
        }
        if pins := self._masked_pins(arguments, self.constraints):
            new["masked_pins"] = sorted(pins)
        # if option or constraint change in any way recreate, if the requirements change only if some are removed
        with self._env.cache.compare(new, section, of_type) as (eq, old):
            if not eq and self._payload_changed(old, new):
                if old is not None:
                    self._check_masked_pins(pins, old.get("masked_pins"), old["requirements"], old["constraints"])
                    self._recreate_if_diff("install flag(s)", new_options, old["options"], lambda item: item)
                    self._recreate_if_constraints_changed(old["constraints"], new_constraints)
                    if missing_requirement := set(old["requirements"]) - set(new_requirements):
                        msg = f"requirements removed: {' '.join(missing_requirement)}"
                        raise Recreate(msg)
                    if (old_constraint_options := old.get("constraint_options")) != constraint_options:
                        msg = f"constraint options changed: old={old_constraint_options} new={constraint_options}"
                        raise Recreate(msg)
                    self._recreate_if_pip_pre_changed(old)
                    self._recreate_if_force_dep_changed(old, new)
                if args := arguments.as_root_args:  # pragma: no branch  # other outcome untested
                    args.extend(self.constraints.as_root_args)
                    self._execute_installer(args, of_type, redactors=(arguments.redact, self.constraints.redact))
                    self._write_combined_constraints(arguments)

    @property
    def constraints(self) -> PythonConstraints:
        """The constraints the packages are installed with."""
        return self._env.conf.get("constraints", PythonConstraints)

    @property
    def constrain_package_deps(self) -> bool:
        """Whether the dependencies of the package are constrained too."""
        return bool(self._env.conf["constrain_package_deps"])

    @property
    def use_frozen_constraints(self) -> bool:
        """Whether the constraints are frozen from the installed packages."""
        return bool(self._env.conf["use_frozen_constraints"])

    def _install_options(self) -> dict[str, JsonValue]:
        options: Final[dict[str, JsonValue]] = {"env": self._install_env_vars()}
        # Omit the default so caches written before tox tracked pip_pre still match.
        if self._env.conf["pip_pre"]:
            options["pip_pre"] = True
        return options

    def _install_env_vars(self) -> dict[str, str]:
        # Return env vars that affect pip resolution and should be part of the install cache key.
        pip_resolution_env_vars: frozenset[str] = frozenset({
            "PIP_CONSTRAINT",
            "PIP_EXTRA_INDEX_URL",
            "PIP_FIND_LINKS",
            "PIP_INDEX_URL",
            "PIP_NO_INDEX",
            "PIP_PRE",
            "PIP_REQUIRE_HASHES",
            "PIP_TRUSTED_HOST",
        })
        return {k: v for k, v in self._env.environment_variables.items() if k in pip_resolution_env_vars}

    def _forced_root_pins(self, arguments: PythonDeps) -> dict[str, JsonValue]:
        # Packaging and provisioning share the CLI options but install their own requirements.
        if isinstance(self._env, PythonPackageToxEnv) or self._env.name == self._env.core["provision_tox_env"]:
            return {}
        if not arguments.requirements:
            return {}
        forced = {str(req) for req in getattr(self._env.options, "force_dep", [])}
        if not forced:
            return {}
        # A forced URL may contain credentials.
        pins = sorted(forced.intersection(arguments.as_root_args))
        return {"force_dep": hashlib.sha256("\n".join(pins).encode()).hexdigest()}

    @staticmethod
    def _masked_pins(*sources: PythonDeps | PythonConstraints) -> dict[str, str]:
        masked_pins: dict[str, str] = {}
        for source in sources:
            for entry in source.requirements:
                requirement = entry.requirement
                if isinstance(requirement, Requirement) and requirement.specifier:
                    pin = str(requirement)
                    if source.redact(pin) != pin:
                        record = f"-c {pin}" if entry.options.get("is_constraint") else pin
                        masked_pins[hashlib.sha256(record.encode()).hexdigest()] = source.redact(str(entry))
        return masked_pins

    @staticmethod
    def _payload_changed(old: dict[str, JsonValue] | None, new: dict[str, JsonValue]) -> bool:
        if old is None:
            return True
        # an old cache that equals the new one but for its format holds no secret in clear, so the env stays
        if {**old, "redaction_format": new["redaction_format"]} == new:
            return False
        if old.get("redaction_format") != new["redaction_format"]:
            msg = "install cache format changed"
            raise Recreate(msg)
        return True

    @staticmethod
    def _check_masked_pins(
        pins: dict[str, str], previous: list[str] | None, requirements: list[str], constraints: list[str]
    ) -> None:
        if previous is None:
            # Older caches cannot distinguish versions with the same masked text.
            if set(pins.values()).intersection(requirements + constraints):
                msg = "missing masked dependency versions"
                raise Recreate(msg)
        elif set(previous).difference(pins):
            msg = "masked dependency version changed"
            raise Recreate(msg)

    @staticmethod
    def _recreate_if_diff(of_type: str, new_opts: list[str], old_opts: list[str], fmt: Callable[[str], str]) -> None:
        if old_opts == new_opts:
            return
        removed_opts = set(old_opts) - set(new_opts)
        removed = f" removed {', '.join(sorted(fmt(i) for i in removed_opts))}" if removed_opts else ""
        added_opts = set(new_opts) - set(old_opts)
        added = f" added {', '.join(sorted(fmt(i) for i in added_opts))}" if added_opts else ""
        msg = f"changed {of_type}{removed}{added}"
        raise Recreate(msg)

    @classmethod
    def _recreate_if_constraints_changed(cls, old: list[str], new: list[str]) -> None:
        cls._recreate_if_diff("constraint(s)", new, old, operator.itemgetter(slice(3, None)))

    def _recreate_if_pip_pre_changed(self, old: dict[str, JsonValue] | None) -> None:
        if old is not None and old.get("pip_pre", False) != self._env.conf["pip_pre"]:
            msg = "pip_pre changed"
            raise Recreate(msg)

    @staticmethod
    def _recreate_if_force_dep_changed(old: dict[str, JsonValue], new: dict[str, JsonValue]) -> None:
        if old.get("force_dep") != new.get("force_dep"):
            msg = "--force-dep changed"
            raise Recreate(msg)

    def _execute_installer(
        self, deps: Sequence[str], of_type: str, *, redactors: Sequence[Callable[[str], str]] = ()
    ) -> None:
        if of_type == "package_deps" and self.constrain_package_deps and not self._has_constraints:
            constraints_file = self.constraints_file()
            if constraints_file.exists():
                self._reject_pip_expansion(constraints_file)
                deps = [*deps, f"-c{constraints_file}"]

        outcome = self._env.execute(
            self.build_install_cmd(deps), stdin=StdinSource.OFF, run_id=f"install_{of_type}", redactors=redactors
        )
        outcome.assert_success()

        if (
            of_type == "deps"
            and self.constrain_package_deps
            and self.use_frozen_constraints
            and not self._has_constraints
        ):
            self._write_constraints(self.installed())

    @property
    def _has_constraints(self) -> bool:
        return bool(self.constraints.as_root_args)

    def constraints_file(self) -> Path:
        """The path of the file the constraints are written to.

        :returns: the path of the constraints file

        """
        return Path(self._env.env_dir) / "constraints.txt"

    def _reject_pip_expansion(self, constraints_file: Path) -> None:
        # the file holds final text, so pip expanding a ${NAME} left in it would be a second expansion
        environment: Final[dict[str, str]] = self._pip_environment()
        if names := sorted({
            name
            for name in _PIP_ENV_VAR_PATTERN.findall(constraints_file.read_text(encoding="utf-8"))
            if environment.get(name)
        }):
            references = ", ".join(f"${{{name}}}" for name in names)
            msg = f"{constraints_file} contains {references}, which pip would expand from the environment"
            raise Fail(msg)

    def _pip_environment(self) -> dict[str, str]:
        environment = self._env.environment_variables
        if sys.platform == "win32":
            # pip sees Windows environment variable names without case distinctions.
            return {name.upper(): value for name, value in environment.items()}
        return environment

    def build_install_cmd(self, args: Sequence[str]) -> list[str]:
        """Build the install command, placing the arguments where the ``{packages}`` placeholder is.

        :param args: the arguments to install

        :returns: the install command

        """
        command = self._env.conf.get("install_command", Command)
        install_command = command.args
        packages_at = self.install_slot(command, "{packages}")
        return install_command[:packages_at] + list(args) + install_command[packages_at + 1 :]

    def _write_constraints(self, constraints: Sequence[str]) -> None:
        # pip freeze emits editable installs as -e lines, which pip refuses in constraints files.
        constraints = [line for line in constraints if not line.startswith("-e ")]
        # pip treats a leading dash as an option, including after a line break in a frozen URL.
        if any(spans_lines(line) or line.lstrip().startswith("-") for line in constraints):
            msg = "a constraint cannot contain a line break, end in a backslash or start with a pip option"
            raise Fail(msg)
        # pip decodes the file as UTF-8, where text written in a locale encoding such as cp1252 can decode to U+2028
        self.constraints_file().write_text("\n".join(constraints), encoding="utf-8")

    def _write_combined_constraints(self, arguments: PythonDeps) -> None:
        if self.constrain_package_deps and not self.use_frozen_constraints and not self._has_constraints:
            combined_constraints: Final[list[str]] = [
                line for req in arguments.requirements if (line := self._as_constraint(req)) is not None
            ]
            combined_constraints.extend(
                str(req).removeprefix("-c ") for req in arguments.requirements if req.options.get("is_constraint")
            )
            combined_constraints.extend(str(req).removeprefix("-c ") for req in self.constraints.requirements)
            self._write_constraints(combined_constraints)

    @staticmethod
    def _as_constraint(req: ParsedRequirement) -> str | None:
        # pip rejects extras, editables and anything it cannot name (a directory or sdist) in a constraints file
        if req.options.get("is_constraint") or req.options.get("is_editable"):
            return None
        if isinstance(req.requirement, Requirement):
            named = Requirement(str(req.requirement))
            named.extras = set()
            line = str(named)
        elif not Pip._pip_can_name(line := _AS_CONSTRAINT_PATTERN.sub("", str(req.requirement))):
            return None
        return " ".join([line, *(f"--hash {value}" for value in req.options.get("hash", []))])

    @staticmethod
    def _pip_can_name(line: str) -> bool:
        # pip names a wheel from its file name and a URL from its egg fragment
        if "://" not in line:
            return line.endswith(".whl")
        url = urlsplit(line)
        return url.path.endswith(".whl") or "egg" in parse_qs(url.fragment)

    def _install_pylock(self, pylock: Pylock, section: str, of_type: str) -> None:
        new_reqs = sorted(pylock.install_lines())
        environment: Final[dict[str, str]] = self._pip_environment()
        referenced: Final[dict[str, str]] = {
            name: value
            for line in new_reqs
            for name in _PIP_ENV_VAR_PATTERN.findall(line)
            if (value := environment.get(name))
        }
        for name, value in referenced.items():
            if any(char.isspace() or not char.isprintable() for char in value):
                msg = f"pylock environment variable {name} contains whitespace or control characters"
                raise Fail(msg)
            if "#" in value:
                msg = f"pylock environment variable {name} contains a URL fragment delimiter (#)"
                raise Fail(msg)
        cache_value: Final[dict[str, JsonValue]] = {"req": new_reqs, "env": self._install_env_vars()}
        if referenced:
            cache_value["referenced_env"] = hashlib.sha256(json.dumps(referenced, sort_keys=True).encode()).hexdigest()
        with self._env.cache.compare(cache_value, section, of_type) as (eq, old):
            if not eq:
                old_req: list[str] = old["req"] if isinstance(old, dict) else (old or [])
                if missing := sorted(set(old_req) - set(new_reqs)):
                    msg = f"pylock dependencies removed: {' '.join(missing)}"
                    raise Recreate(msg)
                if new_deps := sorted(set(new_reqs) - set(old_req)) or new_reqs:
                    req_file = Path(self._env.env_dir) / "pylock.txt"
                    req_file.write_text("\n".join(new_deps), encoding="utf-8")
                    self._execute_installer(["--no-deps", "-r", str(req_file)], of_type)

    def _install_list_of_deps(
        self,
        arguments: Sequence[Requirement | Package],
        section: str,
        of_type: str,
    ) -> None:
        groups, config_settings = self._group_arguments(arguments, of_type)
        req_of_type = f"{of_type}_deps" if groups["pkg"] or groups["dev_pkg"] else of_type
        for value in groups.values():
            value.sort()
        requirements = {self._requirement_key(req): req for req in groups["req"]}
        cache_value: Final[dict[str, JsonValue]] = {"req": list(requirements), **self._install_options()}
        constraints: Final[list[str]] = self._constraint_lines() if requirements else []
        pins: Final[dict[str, str]] = self._masked_pins(self.constraints) if constraints else {}
        # record an empty list too, so the first line added to a constraints file is seen as a change
        if requirements:
            cache_value["constraints"] = constraints
        if pins:
            cache_value["masked_pins"] = sorted(pins)
        with self._env.cache.compare(cache_value, section, req_of_type) as (eq, old):
            if not eq:  # pragma: no branch  # other outcome untested
                self._recreate_if_pip_pre_changed(old)
                old_req: list[str] = old["req"] if isinstance(old, dict) else (old or [])
                # constraints have no effect while there is nothing to install, and a cache written before tox
                # tracked them has no record to compare against
                if isinstance(old, dict) and "constraints" in old and old_req and requirements:
                    old_constraints: Final[list[str]] = old["constraints"]
                    self._recreate_if_constraints_changed(old_constraints, constraints)
                    self._check_masked_pins(pins, old.get("masked_pins"), old_req, old_constraints)
                self._install_new_deps(requirements, old_req, req_of_type)
        self._install_packages(groups, config_settings, of_type)

    def _group_arguments(
        self, arguments: Sequence[Requirement | Package], of_type: str
    ) -> tuple[dict[str, list[str]], dict[str, str]]:
        groups: dict[str, list[str]] = defaultdict(list)
        config_settings: dict[str, str] = {}
        package_deps: list[Requirement] = []
        for arg in arguments:
            if isinstance(arg, Requirement):
                if of_type == "package_deps":  # deps-only passes the package metadata dependencies as requirements
                    package_deps.append(arg)
                else:
                    groups["req"].append(self._requirement_arg(arg))
            elif isinstance(arg, (WheelPackage, SdistPackage, EditablePackage)):
                package_deps.extend(arg.deps)
                groups["pkg"].append(str(arg.path))
                if isinstance(arg, SdistPackage) and arg.config_settings:
                    config_settings.update(arg.config_settings)
            elif isinstance(arg, EditableLegacyPackage):
                package_deps.extend(arg.deps)
                groups["dev_pkg"].append(arg.path.as_uri() if arg.path.name.endswith("]") else str(arg.path))
            else:
                logging.warning("pip cannot install %r", arg)
                raise SystemExit(1)
        groups["req"].extend(self._apply_force_deps(package_deps))
        return groups, config_settings

    def _requirement_arg(self, requirement: Requirement) -> str:
        arg: Final[str] = str(requirement)
        if requirement.specifier and reads_as_path(arg):
            msg: Final[str] = f"pip would install {arg} from a local path instead of a release"
            raise Fail(msg)
        try:
            check_url_directory(requirement, arg, self._env.core.get("tox_root", Path))
        except ValueError as exc:
            raise Fail(str(exc)) from exc
        return arg

    def _apply_force_deps(self, deps: Sequence[Requirement]) -> list[str]:
        forced: dict[NormalizedName, Requirement] = {
            canonicalize_name(r.name): r for r in getattr(self._env.options, "force_dep", [])
        }
        return [self._requirement_arg(forced.get(canonicalize_name(dep.name), dep)) for dep in deps]

    @staticmethod
    def _requirement_key(req: str) -> str:
        # Two private URLs can look identical after masking but need different installs.
        if "://" in req and (masked := redact_argv([req])[0]) != req:
            return f"{masked} #sha256={hashlib.sha256(req.encode()).hexdigest()}"
        return req

    def _constraint_lines(self) -> list[str]:
        # unroll rejects a file that only sets options, which pip accepts next to these requirements
        try:
            return [self.constraints.redact(str(req)) for req in self.constraints.requirements]
        except (ValueError, URLError) as exception:
            msg = f"{self.constraints.redact(str(exception))} for tox env {self._env.name} within constraints"
            raise Fail(msg) from None

    def _install_new_deps(self, req: dict[str, str], old_req: list[str], req_of_type: str) -> None:
        if miss := sorted(
            set(old_req) - set(req)
        ):  # no way yet to know what to uninstall here (transitive dependencies?)
            removed = ", ".join(item.partition(" #sha256=")[0] for item in redact_argv(miss))
            msg = f"dependencies removed: {removed}"
            raise Recreate(msg)  # pragma: no branch  # other outcome untested
        # other outcome untested
        if new_deps := sorted(req[key] for key in req.keys() - old_req) or list(req.values()):  # pragma: no branch
            new_deps.extend(self.constraints.as_root_args)
            self._execute_installer(new_deps, req_of_type, redactors=(self.constraints.redact,))

    def _install_packages(self, groups: dict[str, list[str]], config_settings: dict[str, str], of_type: str) -> None:
        cs_args = [f"--config-settings={k}={v}" for k, v in config_settings.items()]
        install_args = ["--force-reinstall", "--no-deps"]
        if groups["pkg"]:
            # we intentionally ignore constraints when installing the package itself
            # https://github.com/tox-dev/tox/issues/3550
            self._execute_installer(install_args + cs_args + groups["pkg"], of_type)
        if groups["dev_pkg"]:
            for entry in groups["dev_pkg"]:
                install_args.extend(("-e", str(entry)))
            # we intentionally ignore constraints when installing the package itself
            # https://github.com/tox-dev/tox/issues/3550
            self._execute_installer(install_args, of_type)


__all__ = [
    "Pip",
    "PythonInstallerListDependencies",
]
