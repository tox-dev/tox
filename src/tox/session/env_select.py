from __future__ import annotations

__lazy_modules__ = [
    "collections",
    "difflib",
    "importlib.util",
    "itertools",
    "pathlib",
    "tox.config.cli.parser",
    "tox.config.loader.ini.factor",
    "tox.config.main",
    "tox.config.source.discover",
    "tox.config.types",
    "tox.report",
    "tox.tox_env.api",
    "tox.tox_env.errors",
    "tox.tox_env.package",
    "tox.tox_env.python.api",
    "tox.tox_env.register",
    "tox.tox_env.runner",
]

import argparse
import logging
import re
from collections import Counter
from dataclasses import dataclass
from difflib import get_close_matches
from importlib.util import find_spec
from itertools import chain
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Final, NamedTuple, cast

from tox.config.cli.parser import Parsed
from tox.config.loader.ini.factor import extend_factors
from tox.config.main import Config
from tox.config.source.discover import discover_source
from tox.config.types import EnvList
from tox.report import HandledError
from tox.tox_env.api import ToxEnvCreateArgs
from tox.tox_env.errors import RunnerUnavailable, Skip
from tox.tox_env.package import PackageToxEnv
from tox.tox_env.python.api import PY_FACTORS_RE_EXPLICIT_VERSION, Python
from tox.tox_env.register import REGISTER
from tox.tox_env.runner import RunToxEnv
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from argparse import Action, ArgumentParser, Namespace
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from pathlib import Path
    from typing import Self

    from .state import State


_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


def register_env_select_flags(
    parser: ArgumentParser,
    default: CliEnv | None,
    # keeps the existing signature
    multiple: bool = True,  # ruff:ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default]
    # keeps the existing signature
    group_only: bool = False,  # ruff:ignore[boolean-annotated-positional-parameter, boolean-positional-parameter-default]
) -> argparse._ActionsContainer:
    """Register environment selection flags.

    :param parser: the parser to register to
    :param default: the default value for env selection
    :param multiple: allow selecting multiple environments
    :param group_only: only register group selection flags

    :returns: the argument group the flags are registered on

    """
    option_group: argparse._ActionsContainer
    if multiple:
        option_group = parser.add_argument_group("select target environment(s)")
        # _MutuallyExclusiveGroup is private in argparse https://github.com/python/cpython/issues/144812
        add_to: argparse._ActionsContainer = option_group.add_mutually_exclusive_group(required=False)
    else:
        option_group = parser
        add_to = parser
    if not group_only:
        if multiple:
            help_msg = "enumerate (ALL -> all environments, not set -> use <env_list> from config)"
        else:
            help_msg = "environment to run"
        action = add_to.add_argument("-e", dest="env", help=help_msg, default=default, action=_CliEnvAction)
        if find_spec("argcomplete"):
            cast("_CliEnvAction", action).completer = _env_completer
    if multiple:
        help_msg = "labels to evaluate"
        add_to.add_argument(
            "-m",
            dest="labels",
            metavar="label",
            help=help_msg,
            default=[],
            type=str,
            nargs="+",
            action=_CliLabelsAction,
        )
        help_msg = (
            "factors to evaluate (passing multiple factors means 'AND', passing this option multiple times means 'OR')"
        )
        add_to.add_argument(
            "-f",
            dest="factors",
            metavar="factor",
            help=help_msg,
            default=[],
            type=str,
            nargs="+",
            action=_CliFactorsAction,
        )
    help_msg = "exclude all environments selected that match this regular expression"
    option_group.add_argument("--skip-env", dest="skip_env", metavar="re", help=help_msg, default="", type=str)
    return add_to


class _CliEnvAction(argparse.Action):
    completer: Callable[[str, Action, ArgumentParser, Namespace], list[str]]

    @override
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        # argparse rejects -m and -f next to -e, so these hold defaults from TOX_LABELS, TOX_FACTORS or the user config
        for dest in ("labels", "factors"):
            if getattr(namespace, dest, None):
                setattr(namespace, dest, [])
        new = CliEnv(values)
        existing = getattr(namespace, self.dest, None)
        if existing is not None and isinstance(existing, CliEnv) and existing is not self.default:
            existing += new
        else:
            setattr(namespace, self.dest, new)


class CliEnv:  # ruff:ignore[eq-without-hash]  # mutable value type
    """The user's selection of tox test environments via ``-e`` or ``env_list`` config.

    It is in one of three forms:

    - Specific environments. Pass a list of names or a comma-separated string. The selection copies the list, so you can
      change either one independently. For a string, tox strips spaces around the commas.

    The other two forms are:

    - "ALL" which is all environments defined by the tox configuration. This is instantiated with ``ALL`` either alone
      or as any element of a comma-separated list; any other environment names are ignored. `is_all()` will be true and
      as a sequence it will be empty. This prints in string representation as ``ALL``.
    - The default environments as chosen by tox configuration. This is instantiated with `None` as the parameter,
      `is_default_list()` will be true, and as a sequence this will be empty. This prints in string representation as
      ``<env_list>``.

    :param value: the selection as given on the command line or in the configuration

    """

    def __init__(self, value: list[str] | str | None = None) -> None:
        if isinstance(value, str):
            raw = value
            try:
                value = list(extend_factors(raw)) or None
            except ValueError:
                value = [v.strip() for v in raw.split(",") if v.strip()] or None
        elif value is not None:
            value = value.copy()
        self._names: list[str] | None = value

    def __iter__(self) -> Iterator[str]:
        if not self.is_all and self._names is not None:  # pragma: no branch  # other outcome untested
            yield from self._names

    @property
    def is_all(self) -> bool:
        """Whether all environments were requested with ``ALL``."""
        return self._names is not None and "ALL" in self._names

    def __bool__(self) -> bool:
        """A `CliEnv` is `True` if it's not the default set of environments.

        :returns: whether the selection names environments other than the defaults

        """
        return bool(self._names)

    @override
    def __str__(self) -> str:
        return "ALL" if self.is_all else ("<env_list>" if self.is_default_list else ",".join(self))

    @property
    def is_default_list(self) -> bool:
        """Whether no environments were requested, so the default list applies."""
        return not (self._names or [])

    @override
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({'' if self.is_default_list else repr(str(self))})"

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CliEnv):
            return NotImplemented
        return self._names == other._names

    @override
    def __ne__(self, other: object) -> bool:
        return not (self == other)

    def __iadd__(self, other: CliEnv) -> Self:
        if other._names is not None:
            if self._names is None:
                self._names = list(other._names)
            else:
                self._names.extend(other._names)
        return self


def _env_completer(
    prefix: str,  # ruff:ignore[unused-function-parameter]  # interface signature
    action: Action,  # ruff:ignore[unused-function-parameter]  # interface signature
    parser: ArgumentParser,  # ruff:ignore[unused-function-parameter]  # interface signature
    parsed_args: Namespace,
) -> list[str]:
    from tox.plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]  # circular import

    project = getattr(parsed_args, "completion_project", None)
    if project is not None and project[1] is None:
        return []
    root_dir: Final[Path | None] = getattr(parsed_args, "root_dir", None)
    try:
        source, selected = project or (
            discover_source(getattr(parsed_args, "config_file", None), root_dir),
            Parsed(override=[], root_dir=root_dir, work_dir=None),
        )
        conf = Config.make(selected, None, source, chain.from_iterable(MANAGER.tox_extend_envs()))
    except HandledError:
        return []
    else:
        return ["ALL", *conf]


class _CliLabelsAction(argparse.Action):
    @override
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[str] | None,
        option_string: str | None = None,
    ) -> None:
        namespace.factors = []
        # the first -m replaces any default from TOX_LABELS or the user config, later ones accumulate like -f
        if namespace.labels is self.default:
            namespace.labels = list(values) if values is not None else []
        elif values is not None:
            namespace.labels = [*namespace.labels, *values]


class _CliFactorsAction(argparse._AppendAction):  # ruff:ignore[private-member-access]  # argparse has no public class
    @override
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[str] | None,
        option_string: str | None = None,
    ) -> None:
        namespace.labels = []
        # argparse copies the default on the first append, so later -f flags accumulate in a separate list.
        if namespace.factors is self.default:
            namespace.factors = []
        super().__call__(parser, namespace, values, option_string)


_DEFAULT_ENV: Final[str] = "py"  #: run when no environment is selected
_PY_PRE_RELEASE_FACTOR: Final[re.Pattern[str]] = re.compile(
    r"""
    alpha       # alpha release
    | beta      # beta release
    | rc \. \d+ # release candidate with number
    """,
    re.VERBOSE,
)


class EnvSelector:
    """Select the environments of a run from the command line, the configuration and the environment.

    :param state: the state of the run

    :var on_empty_fallback_py: whether to fall back to the ``py`` environment when none is selected

    """

    def __init__(self, state: State) -> None:
        # needs core to load the default tox environment list
        # to load the package environments of a run environments we need the run environment builder
        # to load labels we need core + the run environment
        self.on_empty_fallback_py = True
        self._warned_about: set[str] = set()  #: shared set of skipped environments that were already warned about
        self._state = state
        self._defined_envs_: dict[str, _ToxEnvInfo] | None = None
        self._pkg_env_counter: Counter[str] = Counter()
        self._unavailable_envs: dict[str, str] = {}  #: name -> runner name for unavailable environments
        from tox.plugin.manager import MANAGER  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

        self._manager = MANAGER
        self._log_handler = self._state._options.log_handler  # ruff:ignore[private-member-access]  # internal access
        self._journal = self._state._journal  # ruff:ignore[private-member-access]  # internal access
        self._provision: tuple[bool, str] | None = None

        self._state.conf.core.add_config("labels", dict[str, EnvList], {}, "core labels")
        tox_env_filter_regex = getattr(state.conf.options, "skip_env", "").strip()
        self._filter_re = self._compile_filter(tox_env_filter_regex) if tox_env_filter_regex else None

    @staticmethod
    def _compile_filter(pattern: str) -> re.Pattern[str]:
        try:
            return re.compile(pattern)
        except re.error as exc:
            msg = f"invalid environment skip filter {pattern!r}: {exc}"
            raise HandledError(msg) from exc

    def __getitem__(self, item: str) -> RunToxEnv | PackageToxEnv:
        """:param item: the name of the environment

        :returns: the tox environment

        """
        env = self._defined_envs[item].env
        assert env is not None  # ruff:ignore[assert]  # invariant, narrows type
        return env

    @property
    def _defined_envs(self) -> dict[str, _ToxEnvInfo]:
        # The problem of classifying run/package environments:
        # There can be two type of tox environments: run or package. Given a tox environment name there's no easy way to
        # find out which it is.  Intuitively, a run environment is any environment not used for packaging by another run
        # environment. To find out what are the packaging environments for a run environment, you have to first
        # construct it. This implies a two-phase solution: construct all environments and query their packaging
        # environments. The run environments are the ones not marked as of packaging type.
        #
        # This requires being able to change tox environments types, if it was earlier discovered as a run environment
        # and is marked as packaging, we need to redefine it. E.g., when it shows up in config as [testenv:.package]
        # and afterward by a run env is marked as package_env.

        if self._defined_envs_ is not None:
            return self._defined_envs_
        self._defined_envs_ = {}
        failed: dict[str, Exception] = {}
        env_name_to_active = self._env_name_to_active()
        for name, is_active in env_name_to_active.items():
            if name in self._pkg_env_counter:  # already marked as packaging, nothing to do here
                continue
            with self._log_handler.with_context(name):
                defined = self._define_run_env(name, is_active=is_active)
            if defined is None:
                continue
            run_env, pkg_name_type = defined
            if pkg_name_type is not None:
                self._define_pkg_env(run_env, name, pkg_name_type, env_name_to_active, failed)
        # report the first failure in definition order - later ones may be fallout from it
        if (first_failed := next((name for name in failed if name not in self._defined_envs_), None)) is not None:
            raise failed[first_failed]
        for name, count in self._pkg_env_counter.items():
            if not count:
                self._defined_envs_.pop(name)  # pragma: no cover  # setup not built by tests

        # reorder to as defined rather as found
        order = chain(env_name_to_active, (i for i in self._defined_envs_ if i not in env_name_to_active))
        self._defined_envs_ = {name: self._defined_envs_[name] for name in order if name in self._defined_envs_}
        self._finalize_config()
        self._mark_active()
        self._ensure_no_empty_factor(name for name, env_info in self._defined_envs_.items() if env_info.is_active)
        return self._defined_envs_

    def _env_name_to_active(self) -> dict[str, bool]:
        env_name_to_active_map = {}
        for a_collection, is_active in self._collect_names():
            for name in a_collection:
                self._ensure_env_name_is_path_safe(name)
                if name not in env_name_to_active_map:
                    env_name_to_active_map[name] = is_active
        # for factor/label selection update the active flag
        if (
            not (getattr(self._state.conf.options, "labels", []) or getattr(self._state.conf.options, "factors", []))
            # if no active environment is defined fallback to py
            and self.on_empty_fallback_py
            and not any(env_name_to_active_map.values())
        ):
            env_name_to_active_map[_DEFAULT_ENV] = True
        return env_name_to_active_map

    def _collect_names(self) -> Iterator[tuple[Iterable[str], bool]]:
        # :returns: sources of tox environments defined with name and if is marked as target to run
        if self._provision is not None:  # pragma: no branch
            yield (self._provision[1],), False
            if self._provision[0]:
                # The provisioned tox may support configuration that this version does not.
                return
        env_list, everything_active = self._state.conf.core.get("env_list", EnvList), False
        if self._cli_envs is None or self._cli_envs.is_default_list:
            yield env_list, True
        elif self._cli_envs.is_all:
            everything_active = True
        else:
            self._ensure_envs_valid()
            yield self._cli_envs, True
        yield self._state.conf, everything_active
        label_envs = dict.fromkeys(
            chain.from_iterable(self._state.conf.core.get("labels", dict[str, EnvList]).values())
        )
        if label_envs:
            yield label_envs.keys(), False

    @property
    def _cli_envs(self) -> CliEnv | None:
        return getattr(self._state.conf.options, "env", None)

    def _ensure_envs_valid(self) -> None:
        factors = self._combinable_factors()
        invalid_envs: dict[str, str | None] = {}
        for env in self._cli_envs or []:
            if env.startswith(".pkg_external") or env in factors.known_envs:
                continue
            # an empty factor (py310-, py310--lint) is a stray dash, so suggest from the name without it
            stripped = "-".join(filter(None, env.split("-")))
            if (normalized_env := self._normalize_env_name(stripped)) != env and normalized_env in factors.known_envs:
                invalid_envs[env] = normalized_env
                continue
            is_invalid, suggestion = self._invalid_env_suggestion(stripped, normalized_env, factors)
            if is_invalid:
                invalid_envs[env] = suggestion
            elif stripped != env:
                invalid_envs[env] = stripped
        if invalid_envs:
            self._raise_invalid_envs(invalid_envs)

    def _combinable_factors(self) -> _CombinableFactors:
        known_envs = set(self._state.conf)
        env_list = set(self._state.conf.core.get("env_list", EnvList))
        # factors that can be freely combined: from env_list entries and known env names themselves
        combinable = set(chain.from_iterable(env.split("-") for env in env_list))
        combinable.update(known_envs)
        combinable.add(".pkg")
        # section header env names are valid only as whole identifiers (not split into factors)
        section_envs: set[str] = set()
        for section in self._state.conf.sections():
            if hasattr(section, "is_test_env") and not section.is_test_env:
                continue
            section_envs.update(getattr(section, "names", [section.name]))
        # env names from factor conditionals: their individual factors are freely combinable
        combinable.update(chain.from_iterable(env.split("-") for env in known_envs - env_list - section_envs))
        # broader pool for suggestions includes factors from all known env names
        all_factors = set(chain.from_iterable(env.split("-") for env in known_envs))
        all_factors.update(combinable)
        return _CombinableFactors(known_envs, combinable, all_factors)

    @staticmethod
    def _normalize_env_name(env_name: str) -> str:
        factors = env_name.split("-")
        normalized_factors = []
        for factor in factors:
            if Python.extract_base_python(factor) is not None:
                normalized_factors.append(factor.replace(".", ""))
            else:
                normalized_factors.append(factor)
        return "-".join(normalized_factors)

    def _invalid_env_suggestion(
        self, env: str, normalized_env: str, factors: _CombinableFactors
    ) -> tuple[bool, str | None]:
        names = env.split("-")
        # a version such as cpython-3.12.1 is read with the factor before it
        invalid = {
            factor
            for previous, factor in zip(["", *names], names, strict=False)
            if not (factors.is_combinable(factor) or PY_FACTORS_RE_EXPLICIT_VERSION.match(f"{previous}-{factor}"))
        }
        if not invalid:
            return False, None

        all_factors = factors.all_factors
        matches = {factor: get_close_matches(factor, all_factors, n=len(all_factors)) for factor in invalid}
        known_envs = factors.known_envs
        if suggestion := self._suggest_known_env(env, normalized_env, matches, known_envs):
            return True, suggestion

        corrections: dict[str, str] = {}
        for factor, close in matches.items():
            combinable = (match for match in close if all(factors.is_combinable(part) for part in match.split("-")))
            if (candidate := next(combinable, None)) is None:
                return True, None
            corrections[factor] = candidate
        suggestion = "-".join(corrections.get(factor, factor) for factor in names)
        if suggestion not in known_envs and (normalized := self._normalize_env_name(suggestion)) in known_envs:
            return True, normalized
        return True, suggestion

    def _suggest_known_env(
        self, env: str, normalized_env: str, matches: dict[str, list[str]], known_envs: set[str]
    ) -> str | None:
        matching_factors: list[tuple[str | None, set[str]]] = [
            (factor, set(matches[factor])) if factor in matches else (None, {factor, normalized})
            for factor, normalized in zip(env.split("-"), normalized_env.split("-"), strict=True)
        ]
        candidates = [name for name in known_envs if self._matches_known_env(name.split("-"), matching_factors)]
        closest = get_close_matches(env, candidates, n=1, cutoff=0)
        return closest[0] if closest else None

    @staticmethod
    def _matches_known_env(parts: list[str], matching_factors: list[tuple[str | None, set[str]]]) -> bool:
        offsets = {0}
        for index, (misspelled, alternatives) in enumerate(matching_factors):
            # Each remaining requested factor needs at least one component.
            last_end = len(parts) - len(matching_factors) + index + 1
            next_offsets = {start + 1 for start in offsets if start < last_end and parts[start] in alternatives}
            if misspelled is not None:
                for start in offsets:
                    for end in range(start + 2, last_end + 1):
                        if get_close_matches(misspelled, ["-".join(parts[start:end])], n=1):
                            next_offsets.add(end)
            if not next_offsets:
                return False
            offsets = next_offsets
        return len(parts) in offsets

    @staticmethod
    def _raise_invalid_envs(invalid_envs: dict[str, str | None]) -> None:
        msg = "provided environments not found in configuration file:\n"
        first = True
        for env, suggestion in invalid_envs.items():
            if not first:
                msg += "\n"
            first = False
            msg += env
            if suggestion:
                msg += f" - did you mean {suggestion}?"
        raise HandledError(msg)

    @staticmethod
    def _ensure_env_name_is_path_safe(name: str) -> None:
        # A traversal name can make recreation remove paths outside work_dir; a blank one names no environment.
        if not name.strip() or name in {".", ".."} or PurePath(name).name != name:
            msg = f"environment name {name!r} is not a valid single path component"
            raise HandledError(msg)

    def _define_run_env(self, name: str, *, is_active: bool) -> tuple[RunToxEnv, tuple[str, str] | None] | None:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        try:
            run_env = self._build_run_env(name)
            if run_env is None:
                return None
            self._defined_envs_[name] = _ToxEnvInfo(env=run_env, is_active=is_active)
            pkg_name_type = run_env.get_package_env_types()
        except RunnerUnavailable as exc:
            _LOGGER.warning(
                "environment %s marked as unavailable, runner %r is not available",
                name,
                str(exc),
            )
            self._unavailable_envs[name] = str(exc)
            self._defined_envs_[name] = _ToxEnvInfo(env=None, is_active=is_active)
            return None
        return run_env, pkg_name_type

    def _build_run_env(self, name: str) -> RunToxEnv | None:
        if self._provision is not None and self._provision[0] is False and name == self._provision[1]:
            # ignore provision env unless this is a provision run
            return None
        if self._provision is not None and self._provision[0] and name != self._provision[1]:
            # ignore other envs when this is a provision run
            return None
        env_conf = self._state.conf.get_env(name, package=False)
        desc = "the tox execute used to evaluate this environment"
        env_conf.add_config(keys="runner", desc=desc, of_type=str, default=self._state.conf.options.default_runner)
        runner_name = env_conf.get("runner", str)
        try:
            runner = REGISTER.runner(runner_name)
        except KeyError as exc:
            is_provision = self._provision is not None and name == self._provision[1]
            is_explicitly_requested = (
                self._cli_envs is not None and not self._cli_envs.is_all and name in self._cli_envs
            )
            if is_provision:
                raise
            if is_explicitly_requested:
                msg = f"runner {runner_name!r} for environment {name!r} is not available (plugin may not be installed)"
                raise HandledError(msg) from exc
            raise RunnerUnavailable(runner_name) from exc
        journal = self._journal.get_env_journal(name)
        args = ToxEnvCreateArgs(env_conf, self._state.conf.core, self._state.conf.options, journal, self._log_handler)
        run_env = runner(args)
        run_env.register_config()
        self._manager.tox_add_env_config(env_conf, self._state)
        return run_env

    def _define_pkg_env(
        self,
        run_env: RunToxEnv,
        name: str,
        pkg_name_type: tuple[str, str],
        env_name_to_active: dict[str, bool],
        failed: dict[str, Exception],
    ) -> None:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        # build package env and assign it, then register the run environment which can trigger generation
        # of additional run environments
        start_package_env_use_counter = self._pkg_env_counter.copy()
        start_defined = set(self._defined_envs_)
        try:
            run_env.package_env = self._build_pkg_env(pkg_name_type, name, env_name_to_active)
        except Exception as exception:  # ruff:ignore[catch-exception-or-base-exception]  # failure must not stop run
            # if it's not a run environment, wait to see if ends up being a packaging one -> rollback
            failed[name] = exception
            # only remove envs created during this attempt: pre-existing ones (e.g. a shared package
            # env) are still referenced by earlier run environments and must survive
            for key in (set(self._defined_envs_) - start_defined) | {name}:
                del self._defined_envs_[key]
                self._state.conf.clear_env(key)
            self._pkg_env_counter = start_package_env_use_counter
            return
        try:
            for env in run_env.package_envs:
                # check if any packaging envs are already run and remove them
                other_env_info = self._defined_envs_.get(env.name)
                if other_env_info is not None and isinstance(other_env_info.env, RunToxEnv):
                    del self._defined_envs_[env.name]  # pragma: no cover  # untested error path
                    for pkg_env in other_env_info.env.package_envs:  # pragma: no cover  # setup not built by tests
                        self._pkg_env_counter[pkg_env.name] -= 1  # pragma: no cover  # setup not built by tests
        except Exception:  # ruff:ignore[catch-exception-or-base-exception]  # failure must not stop run
            assert self._defined_envs_[name].package_skip is not None  # ruff:ignore[assert]  # invariant, narrows type

    def _build_pkg_env(self, name_type: tuple[str, str], run_env_name: str, active: dict[str, bool]) -> PackageToxEnv:
        name, core_type = name_type
        with self._log_handler.with_context(name):
            self._ensure_env_name_is_path_safe(name)
            if run_env_name == name:
                msg = f"{run_env_name} cannot self-package"
                raise HandledError(msg)
            missing_active = self._cli_envs is not None and self._cli_envs.is_all
            package_tox_env: PackageToxEnv | None = None
            try:
                package_tox_env = self._get_package_env(core_type, name, run_env_name, active.get(name, missing_active))
                self._pkg_env_counter[name] += 1
                if (
                    child_name_type := self._register_child_packages(package_tox_env, run_env_name, active)
                ) is not None:
                    name_type = child_name_type
            except Skip as exception:
                assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
                self._defined_envs_[run_env_name].package_skip = (name_type[0], exception)
                if package_tox_env is None:
                    # Skip escaped env creation itself (e.g. from a plugin hook): hand back the env when it got
                    # registered before the skip, otherwise let the caller treat this as a creation failure
                    info = self._defined_envs_.get(name)
                    if info is None:
                        raise  # pragma: no cover # needs a plugin packager whose registration raises Skip
                    package_tox_env = cast("PackageToxEnv", info.env)
                    self._pkg_env_counter[name] += 1
            return package_tox_env

    def _get_package_env(  # keeps the signature
        self,
        packager: str,
        name: str,
        run_env_name: str,
        is_active: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
    ) -> PackageToxEnv:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        if name in set(self._state.conf.core.get("env_list", EnvList).envs):
            # an env cannot both be asked to run and serve as a builder - fail here with the full picture rather
            # than late at execution with "cannot run packaging environment"
            msg = (
                f"{name} is listed in env_list but is used as a package environment by {run_env_name}; "
                f"remove it from env_list or rename the package environment"
            )
            raise HandledError(msg)
        if name in self._defined_envs_:
            env = self._defined_envs_[name].env
            if isinstance(env, PackageToxEnv):
                if env.id() != packager:  # pragma: no branch # same env name is used by different packaging
                    # conflicting packagers, not reached in tests
                    msg = f"{name} is already defined as a {env.id()}, cannot be {packager} too"  # pragma: no cover
                    raise HandledError(msg)  # pragma: no cover  # untested error path
                return env
            self._state.conf.clear_env(name)
        package_type = REGISTER.package(packager)
        pkg_conf = self._state.conf.get_env(name, package=True)
        journal = self._journal.get_env_journal(name)
        args = ToxEnvCreateArgs(pkg_conf, self._state.conf.core, self._state.conf.options, journal, self._log_handler)
        try:
            pkg_env: PackageToxEnv = package_type(args)
            pkg_env.register_config()
        except Exception:
            # drop the partially registered config set so the next run env needing this package env starts clean,
            # instead of hitting a duplicate-configuration error that masks this failure (#3987)
            self._state.conf.clear_env(name)
            raise
        self._defined_envs_[name] = _ToxEnvInfo(env=pkg_env, is_active=is_active)
        self._manager.tox_add_env_config(pkg_conf, self._state)
        return pkg_env

    def _register_child_packages(
        self, package_tox_env: PackageToxEnv, run_env_name: str, active: dict[str, bool]
    ) -> tuple[str, str] | None:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        child_package_envs = package_tox_env.register_run_env(cast("RunToxEnv", self._defined_envs_[run_env_name].env))
        name_type: tuple[str, str] | None = None
        try:
            name_type = next(child_package_envs)
            while True:
                # a child naming the parent itself (e.g. the wheel tag matches the package env) needs no build and
                # must not re-register the run environment with it; _build_pkg_env already counts each built child
                child_pkg_env = (
                    package_tox_env
                    if name_type[0] == package_tox_env.name
                    else self._build_pkg_env(name_type, run_env_name, active)
                )
                name_type = child_package_envs.send(child_pkg_env)
        except StopIteration:
            pass
        return name_type

    def _finalize_config(self) -> None:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        for tox_env in self._defined_envs_.values():
            if tox_env.env is not None:  # skip unavailable environments
                tox_env.env.conf.mark_finalized()
        self._state.conf.core.mark_finalized()

    def _mark_active(self) -> None:
        labels = set(getattr(self._state.conf.options, "labels", []))
        factors = self._parse_factors()

        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        if labels or factors:
            for env_info in self._defined_envs_.values():
                env_info.is_active = False  # if any was selected reset
            # ignore labels and factors when provisioning will occur
            provisioning = self._provision is not None and self._provision[0]
            if labels and not provisioning:
                self._ensure_labels_valid(labels)
                _activate_by_labels(self._defined_envs_, labels, self._state.conf.core["labels"])
            if factors:  # if matches mark it active
                if not provisioning:
                    self._ensure_factors_valid(factors)
                _activate_by_factors(self._defined_envs_, factors)

    def _parse_factors(self) -> tuple[set[str], ...]:
        # factors is a list of lists, from the combination of nargs="+" and action="append"
        # also parse hyphenated factors into lists of factors
        # so that `-f foo-bar` and `-f foo bar` are treated equivalently
        raw_factors = getattr(self._state.conf.options, "factors", [])
        return tuple({f for factor in factor_list for f in factor.split("-")} for factor_list in raw_factors)

    def _ensure_labels_valid(self, labels: set[str]) -> None:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        known = set(self._state.conf.core["labels"])
        for env_info in self._defined_envs_.values():
            if env_info.env is not None:
                known.update(env_info.env.conf["labels"])
        # an environment whose runner is missing never registers its labels, so any unknown label may be one of them
        if not (unknown := sorted(labels - known)) or self._unavailable_envs:
            return
        msg = "provided labels not found in configuration file:"
        for label in unknown:
            msg += f"\n{label}"
            if suggestion := get_close_matches(label, sorted(known), n=1):
                msg += f" - did you mean {suggestion[0]}?"
        raise HandledError(msg)

    def _ensure_factors_valid(self, factors: tuple[set[str], ...]) -> None:
        assert self._defined_envs_ is not None  # ruff:ignore[assert]  # invariant, narrows type
        known = {factor for name in self._defined_envs_ for factor in name.split("-")}
        unknown = sorted(set().union(*factors) - known - {""})
        # an empty factor (py310-, py310--lint) is a stray dash, so suggest the value without it
        stray = sorted({
            value for values in self._state.conf.options.factors for value in values if "" in value.split("-")
        })
        if not (unknown or stray):
            return
        msg = "provided factors not found in any environment name:"
        for factor in unknown:
            msg += f"\n{factor}"
            if suggestion := get_close_matches(factor, sorted(known), n=1):
                msg += f" - did you mean {suggestion[0]}?"
        for value in stray:
            msg += f"\n{value}"
            if (parts := [part for part in value.split("-") if part]) and known.issuperset(parts):
                msg += f" - did you mean {'-'.join(parts)}?"
        raise HandledError(msg)

    @staticmethod
    def _ensure_no_empty_factor(names: Iterable[str]) -> None:
        # a stray dash (py310-, py310--lint) is a typo even in a name the configuration defines, where tox would
        # otherwise create and run an environment under the misspelled name
        lines = []
        for name in names:
            if "" in (factors := name.split("-")):
                line = f"environment name {name!r} has an empty factor"
                lines.append(f"{line} - did you mean {fixed}?" if (fixed := "-".join(filter(None, factors))) else line)
        if lines:
            raise HandledError("\n".join(lines))

    def iter(
        self,
        *,
        only_active: bool = True,
        package: bool = False,
    ) -> Iterator[str]:
        """Get tox environments.

        :param only_active: active environments are marked to be executed in the current target
        :param package: return package environments

        :yields: an iteration of tox environments

        """
        for name, env_info in self._defined_envs.items():
            if only_active and not env_info.is_active:
                continue
            if env_info.env is None:
                continue
            if not package and not isinstance(env_info.env, RunToxEnv):
                continue
            if self._filter_re is not None and self._filter_re.match(name):
                if name not in self._warned_about:
                    self._warned_about.add(name)
                    _LOGGER.warning("skip environment %s, matches filter %r", name, self._filter_re.pattern)
                continue
            yield name

    def unavailable_envs(self) -> dict[str, str]:
        """Get dict of unavailable environment names to runner names.

        :returns: dict mapping environment name to runner name

        """
        _ = self._defined_envs  # ensure _defined_envs is initialized
        return self._unavailable_envs.copy()

    def ensure_only_run_env_is_active(self) -> None:
        """Ensure that no packaging environment is selected to run.

        :raises tox.report.HandledError: when a packaging environment is selected

        """
        envs, active = self._defined_envs, self._env_name_to_active()
        if invalid := [n for n, a in active.items() if a and isinstance(envs[n].env, PackageToxEnv)]:
            msg = f"cannot run packaging environment(s) {','.join(invalid)}"
            raise HandledError(msg)

    def _mark_provision(  # keeps the signature
        self,
        on: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
        provision_tox_env: str,  # keeps the signature
    ) -> None:
        self._provision = on, provision_tox_env


class _CombinableFactors(NamedTuple):
    known_envs: set[str]
    combinable: set[str]
    all_factors: set[str]

    def is_combinable(self, factor: str) -> bool:
        return (
            factor in self.combinable
            or factor == _DEFAULT_ENV
            # a factor base_python cannot read would silently run on the fallback interpreter
            or Python.extract_base_python(factor) is not None
            or _PY_PRE_RELEASE_FACTOR.fullmatch(factor) is not None
        )


@dataclass(slots=True, kw_only=True)  # simplint: ignore[dataclass-frozen]  # fields change as environments are defined
class _ToxEnvInfo:
    env: PackageToxEnv | RunToxEnv | None  #: the tox environment (None if runner unavailable)
    is_active: bool  #: a flag indicating if the environment is marked as active in the current run
    package_skip: tuple[str, Skip] | None = None  #: if set the creation of the packaging environment failed


def _activate_by_labels(
    defined_envs: dict[str, _ToxEnvInfo], labels: set[str], label_envs: dict[str, list[str]]
) -> None:
    for label in labels:
        for env_name in label_envs.get(label, []):
            defined_envs[env_name].is_active = True
    for env_info in defined_envs.values():
        if env_info.env is not None and labels.intersection(env_info.env.conf["labels"]):
            env_info.is_active = True


def _activate_by_factors(defined_envs: dict[str, _ToxEnvInfo], factors: tuple[set[str], ...]) -> None:
    for name, env_info in defined_envs.items():
        for factor_set in factors:
            if factor_set.issubset(set(name.split("-"))):
                env_info.is_active = True
                break


__all__ = [
    "CliEnv",
    "EnvSelector",
    "register_env_select_flags",
]
