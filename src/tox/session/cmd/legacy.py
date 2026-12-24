from __future__ import annotations

__lazy_modules__ = [
    "packaging.requirements",
    "packaging.utils",
    "pathlib",
    "tox.config.cli.parser",
    "tox.config.loader.memory",
    "tox.config.set_env",
    "tox.report",
    "tox.session.env_select",
    "tox.tox_env.python.pip.req_file",
    f"{__spec__.parent}.devenv",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.list_env",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.run.common",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.run.parallel",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.run.sequential",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.show_config",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from pathlib import Path
from typing import TYPE_CHECKING

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import NormalizedName, canonicalize_name

from tox.config.cli.parser import DEFAULT_VERBOSITY, Parsed, ToxParser
from tox.config.loader.memory import MemoryLoader
from tox.config.set_env import SetEnv
from tox.plugin import impl
from tox.report import HandledError
from tox.session.env_select import CliEnv, EnvSelector, register_env_select_flags
from tox.tox_env.python.pip.req_file import PythonDeps

from .devenv import devenv
from .list_env import list_env
from .run.common import env_run_create_flags
from .run.parallel import OFF_VALUE, parallel_flags, run_parallel
from .run.sequential import run_sequential
from .show_config import show_config

if TYPE_CHECKING:
    from tox.config.sets import EnvConfigSet
    from tox.session.state import State


@impl
def tox_add_option(parser: ToxParser) -> None:
    """Add the ``legacy`` sub-command, with the options of the older command line, to the command line parser.

    :param parser: the parser to add the sub-command to

    """
    our = parser.add_command("legacy", ["le"], "legacy entry-point command", legacy)
    our.add_argument(
        "--help-ini",
        "--hi",
        action="store_true",
        help="show live configuration (by default env_list, with -a all env, specific via TOXENV/-e)",
        dest="show_config",
    )
    our.add_argument(
        "--showconfig",
        action="store_true",
        help="show live configuration (by default env_list, with -a all env, specific via TOXENV/-e)",
        dest="show_config",
    )
    our.add_argument(
        "-a",
        "--listenvs-all",
        action="store_true",
        help="show list of all defined environments (with description if verbose)",
        dest="list_envs_all",
    )
    our.add_argument(
        "-l",
        "--listenvs",
        action="store_true",
        help="show list of test environments (with description if verbose)",
        dest="list_envs",
    )
    our.add_argument(
        "--devenv",
        help="sets up a development environment at ENVDIR based on the env's tox configuration specified by "
        "`-e` (-e defaults to py)",
        dest="devenv_path",
        metavar="ENVDIR",
        default=None,
        of_type=Path,
    )
    register_env_select_flags(our, default=CliEnv())
    env_run_create_flags(our, mode="legacy")
    # a text default makes TOX_PARALLEL and the user config read as text and parsed like -p, as for tox p
    parallel_flags(our, default_parallel=str(OFF_VALUE), no_args=True)
    our.add_argument(
        "--pre",
        action="store_true",
        help="deprecated use PIP_PRE in set_env instead - install pre-releases and development versions of "
        "dependencies; this will set PIP_PRE=1 environment variable",
    )
    our.add_argument(
        "--force-dep",
        action="append",
        metavar="req",
        default=[],
        help="Forces a certain version of one of the dependencies when configuring the virtual environment. REQ "
        "Examples 'pytest<6.1' or 'django>=2.2'.",
        type=Requirement,
    )
    our.add_argument(
        "--sitepackages",
        action="store_true",
        help="deprecated use VIRTUALENV_SYSTEM_SITE_PACKAGES=1, override sitepackages setting to True in all envs",
        dest="site_packages",
    )
    our.add_argument(
        "--alwayscopy",
        action="store_true",
        help="deprecated use VIRTUALENV_ALWAYS_COPY=1, override always copy setting to True in all envs",
        dest="always_copy",
    )


def legacy(state: State) -> int:
    """Run the command that the legacy options select, such as showing the configuration or listing the environments.

    :param state: the state of the run

    :returns: the exit code

    :raises tox.report.HandledError: when ``--devenv`` is combined with ``-m`` or ``-f``

    """
    option = state.conf.options
    if option.show_config:
        option.list_keys_only = []
        option.show_core = not bool(option.env)
        option.config_format = "ini"
        option.output_file = None
        if option.list_envs_all and not (option.env or option.labels or option.factors):
            option.env = CliEnv(["ALL"])
    if option.list_envs or option.list_envs_all:
        state.envs.on_empty_fallback_py = False
        option.list_no_description = option.verbosity <= DEFAULT_VERBOSITY
        option.list_default_only = not option.list_envs_all
        option.show_core = False

    if option.devenv_path and not (option.show_config or option.list_envs or option.list_envs_all):
        return _legacy_devenv(state, option)

    _handle_legacy_only_flags(option, state.envs)

    if option.show_config:
        return show_config(state)
    if option.list_envs or option.list_envs_all:
        return list_env(state)
    if option.parallel != 0:  # only 0 means sequential
        return run_parallel(state)
    return run_sequential(state)


def _legacy_devenv(state: State, option: Parsed) -> int:
    if option.labels or option.factors:
        msg = "--devenv cannot be used with -m or -f, use -e to select an environment"
        raise HandledError(msg)
    if option.env.is_default_list:
        option.env = CliEnv(["py"])
    option.devenv_path = Path(option.devenv_path)
    # these two are read while the environments are built, so they have to be in place before devenv builds them
    virtualenv_flags = {"system_site_packages": option.site_packages, "always_copy": option.always_copy}
    overrides = {key: True for key, enabled in virtualenv_flags.items() if enabled}
    if overrides:
        for name in option.env:
            state.conf.memory_seed_loaders[name].append(MemoryLoader(**overrides))
    # the other flags build the environments, so they wait until devenv has selected one and moved it to ENVDIR
    return devenv(state, configure=lambda: _handle_legacy_only_flags(option, state.envs))


def _handle_legacy_only_flags(option: Parsed, envs: EnvSelector) -> None:
    override = {}
    if getattr(option, "site_packages", False):
        override["system_site_packages"] = True
    if getattr(option, "always_copy", False):
        override["always_copy"] = True
    set_env = {}
    if getattr(option, "pre", False):
        set_env["PIP_PRE"] = "1"
    forced = {canonicalize_name(j.name): j for j in getattr(option, "force_dep", [])}
    if override or set_env or forced:
        for env in envs.iter(only_active=True, package=False):
            env_conf = envs[env].conf
            if override:
                env_conf.loaders.insert(0, MemoryLoader(**override))
            if set_env:
                env_conf.get("set_env", SetEnv).update(set_env, override=True)
            if forced:
                _force_root_deps(env_conf, forced)


def _force_root_deps(env_conf: EnvConfigSet, forced: dict[NormalizedName, Requirement]) -> None:
    as_root_args = env_conf.get("deps", PythonDeps).as_root_args
    replaced: set[NormalizedName] = set()
    for at, entry in enumerate(as_root_args):
        # plain requirements sort first; after them come editables, options and option values that can read as a name
        if entry.startswith("-"):
            break
        try:
            req = Requirement(entry)
        except InvalidRequirement:
            continue
        if (name := canonicalize_name(req.name)) in forced:
            as_root_args[at] = str(forced[name])
            replaced.add(name)
    as_root_args.extend(str(forced_req) for name, forced_req in forced.items() if name not in replaced)
