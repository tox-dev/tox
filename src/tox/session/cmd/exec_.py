"""Execute a command in a tox environment."""

from __future__ import annotations

__lazy_modules__ = [
    "pathlib",
    "tox.config.loader.memory",
    "tox.config.types",
    "tox.report",
    "tox.session.env_select",
    "tox.util.typing_compat",
    f"{__spec__.parent}.run.common",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
    f"{__spec__.parent}.run.sequential",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

from pathlib import Path
from typing import TYPE_CHECKING

from tox.config.loader.memory import MemoryLoader
from tox.config.types import Command
from tox.plugin import impl
from tox.report import HandledError
from tox.session.env_select import CliEnv, register_env_select_flags
from tox.util.typing_compat import override

from .run.common import env_run_create_flags
from .run.sequential import run_sequential

if TYPE_CHECKING:
    from tox.config.cli.parser import ToxParser
    from tox.config.main import Config
    from tox.session.state import State


@impl
def tox_add_option(parser: ToxParser) -> None:
    """Add the ``exec`` sub-command to the command line parser.

    :param parser: the parser to add the sub-command to

    """
    our = parser.add_command("exec", ["e"], "execute an arbitrary command within a tox environment", exec_)
    our.epilog = "For example: tox exec -e py39 -- python --version"
    register_env_select_flags(our, default=CliEnv("py"), multiple=False)
    env_run_create_flags(our, mode="exec")


def exec_(state: State) -> int:
    """Run a command in the selected environment, without output capture.

    :param state: the state of the run

    :returns: the exit code

    :raises tox.report.HandledError: when not exactly one environment is selected

    """
    state.conf.options.skip_pkg_install = True  # avoid package install
    state.conf.options.no_capture = True  # always run interactively without output capture
    envs = list(state.envs.iter())
    if len(envs) != 1:
        msg = f"exactly one target environment allowed in exec mode but found {', '.join(envs)}"
        raise HandledError(msg)
    if not (pos_args := state.conf.pos_args(None)) or not Command(list(pos_args)).args:
        msg = "You must specify a command as positional arguments, use -- <command>"
        raise HandledError(msg)
    env_conf = state.envs[envs[0]].conf
    change_dir = env_conf.get("change_dir", Path) if env_conf["args_are_paths"] else None

    class ExecLoader(MemoryLoader):
        @override
        def load_raw(
            self, key: str, conf: Config | None, env_name: str | None
        ) -> object:  # simplint: ignore[imprecise-annotation]  # callers store any value in memory
            if key != "commands":
                return super().load_raw(key, conf, env_name)
            # read after setup like {posargs} in a run: setup may replace a symlinked change_dir the paths start from
            return [Command(list(state.conf.pos_args(change_dir, program_first=True) or ()))]

    env_conf.loaders.insert(
        0,
        ExecLoader(  # these configuration values are loaded from in-memory always (no file conf)
            commands_pre=[],
            commands=[],
            commands_post=[],
            # the one-off command runs once and its exit code is the result, whatever the environment's own run does
            commands_retry=0,
            ignore_outcome=False,
        ),
    )
    return run_sequential(state)
