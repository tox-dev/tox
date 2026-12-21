from __future__ import annotations  # simplint: ignore[catch-all-module]  # shared environment config

__lazy_modules__ = [
    "pathlib",
    "tox.config.types",
    "tox.report",
]

from pathlib import Path
from typing import TYPE_CHECKING

from tox.config.types import Command
from tox.report import HandledError

if TYPE_CHECKING:
    from tox.config.sets import CoreConfigSet, EnvConfigSet


def add_change_dir_conf(config: EnvConfigSet, core: CoreConfigSet) -> None:
    """Add the ``change_dir`` setting to the configuration of an environment.

    :param config: the configuration of the environment
    :param core: the core configuration

    """

    def _post_process_change_dir(value: Path) -> Path:
        if not value.is_absolute():
            value = (core.get("tox_root", Path) / value).resolve()
        return value

    config.add_config(
        keys=["change_dir", "changedir"],
        of_type=Path,
        # add_config fixes the default callback signature
        default=lambda conf, name: conf.core.get("tox_root", Path),  # ruff:ignore[unused-lambda-parameter]
        desc="change to this working directory when executing the test command",
        post_process=_post_process_change_dir,
    )
    config.add_config(
        keys=["args_are_paths"],
        of_type=bool,
        default=True,
        desc="if True rewrite relative posargs paths from cwd to change_dir",
    )


def create_change_dir(config: EnvConfigSet) -> Path:
    """Create the ``change_dir`` of an environment when it does not exist yet.

    :param config: the configuration of the environment

    :returns: the directory the commands of the environment run in

    :raises tox.report.HandledError: when the directory cannot be created

    """
    change_dir = config.get("change_dir", Path)
    try:
        change_dir.mkdir(exist_ok=True, parents=True)
    except OSError as exception:
        msg = f"cannot create change_dir {change_dir}: {exception.strerror}"
        raise HandledError(msg) from exception
    return change_dir


def add_commands_conf(config: EnvConfigSet) -> None:
    """Add the ``commands`` setting to the configuration of an environment.

    :param config: the configuration of the environment

    """
    config.add_config(
        keys=["commands"],
        of_type=list[Command],
        default=[],
        desc="the commands to be called for testing",
    )


def add_ignore_errors_conf(config: EnvConfigSet) -> None:
    """Add the ``ignore_errors`` setting to the configuration of an environment.

    :param config: the configuration of the environment

    """
    config.add_config(
        keys=["ignore_errors"],
        of_type=bool,
        default=False,
        desc="when executing the commands keep going even if a sub-command exits with non-zero exit code",
    )


__all__ = [
    "add_change_dir_conf",
    "add_commands_conf",
    "add_ignore_errors_conf",
    "create_change_dir",
]
