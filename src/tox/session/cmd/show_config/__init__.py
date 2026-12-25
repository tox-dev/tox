"""The ``config`` command that prints the materialized configuration."""

from __future__ import annotations

__lazy_modules__ = [
    "pathlib",
    "tox.session.cmd.run.common",
    "tox.session.env_select",
    "tox.util.path",
]

import argparse
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Literal,
    get_args,
)

from tox.plugin import impl
from tox.session.cmd.run.common import env_run_create_flags
from tox.session.env_select import CliEnv, register_env_select_flags
from tox.util.path import ensure_private_work_dir
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tox.config.cli.parser import ToxParser
    from tox.session.state import State

ConfigFormat = Literal["ini", "json", "toml"]
"""The formats the configuration can be shown in."""


@impl
def tox_add_option(parser: ToxParser) -> None:
    """Add the ``config`` sub-command to the command line parser.

    :param parser: the parser to add the sub-command to

    """
    our = parser.add_command("config", ["c"], "show tox configuration", show_config)
    our.add_argument(
        "-k",
        nargs="+",
        action=_ConfigKeysAction,
        of_type=list[str],
        help="list only the specified configuration keys (may be repeated)",
        dest="list_keys_only",
        default=[],
        metavar="key",
    )
    our.add_argument(
        "--core",
        action="store_true",
        help="show core options (by default is hidden unless -e ALL is passed)",
        dest="show_core",
    )
    our.add_argument(
        "--format",
        choices=get_args(ConfigFormat),
        default="ini",
        help="output format (default: %(default)s)",
        dest="config_format",
    )
    our.add_argument(
        "-o",
        "--output-file",
        of_type=Path,
        default=None,
        help="write output to file instead of stdout",
        dest="output_file",
    )
    register_env_select_flags(our, default=CliEnv())
    env_run_create_flags(our, mode="config")


def show_config(state: State) -> int:
    """Show the configuration in the format selected on the command line.

    :param state: the state of the run

    :returns: the exit code

    """  # simplint: ignore[function-docstring] existing command docs
    from .ini import show_config_ini  # ruff:ignore[import-outside-top-level]  # avoids an import cycle
    from .json_format import show_config_json  # ruff:ignore[import-outside-top-level]  # avoids an import cycle
    from .toml_format import show_config_toml  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    if (output_file := state.conf.options.output_file) is not None:
        ensure_private_work_dir(Path(output_file), state.conf.core["work_dir"])
    fmt: ConfigFormat = state.conf.options.config_format
    if fmt == "ini":
        return show_config_ini(state)
    log = state.log_handler
    with log.suspend_out_err(output_file is None, (log.stderr, log.stderr)):
        return show_config_json(state) if fmt == "json" else show_config_toml(state)


class _ConfigKeysAction(argparse.Action):
    @override
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[str] | None,
        option_string: str | None = None,
    ) -> None:
        # argparse shares the default list across parses, so the first -k needs its own list.
        if namespace.list_keys_only is self.default:
            namespace.list_keys_only = []
        namespace.list_keys_only.extend(values)


__all__ = [
    "tox_add_option",
]
