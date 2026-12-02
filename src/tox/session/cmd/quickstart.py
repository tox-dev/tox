from __future__ import annotations

__lazy_modules__ = [
    "packaging.version",
    "pathlib",
    "textwrap",
    "tox.config.source",
    "tox.report",
    "tox.version",
]

import sys
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

from packaging.version import Version

from tox.config.source import discover_source
from tox.plugin import impl
from tox.report import HandledError
from tox.version import version as __version__

if TYPE_CHECKING:
    from tox.config.cli.parser import ToxParser
    from tox.session.state import State


@impl
def tox_add_option(parser: ToxParser) -> None:
    """Add the ``quickstart`` sub-command to the command line parser.

    :param parser: the parser to add the sub-command to

    """
    from tox.config.cli.parser import CORE  # ruff:ignore[import-outside-top-level]  # avoids an import cycle

    our = parser.add_command(
        "quickstart",
        ["q"],
        "Command line script to quickly create a tox config file for a Python project",
        quickstart,
        inherit=frozenset({CORE}),
    )
    our.add_argument(
        "quickstart_root",
        metavar="root",
        default=Path().absolute(),
        nargs="?",
        help="folder to create the tox.ini file",
        type=Path,
    )


def quickstart(state: State) -> int:
    """Create a tox config file for a Python project.

    :param state: the state of the run

    :returns: the exit code

    """
    root = state.conf.options.quickstart_root.absolute()
    tox_ini = root / "tox.ini"
    if (existing := tox_ini if tox_ini.exists() else _find_config(root)) is not None:
        reason = (
            "already exist, refusing to overwrite"
            if existing == tox_ini
            else f"configures tox, refusing to create {tox_ini}"
        )
        print(f"{existing} {reason}")  # ruff:ignore[print]  # terminal output
        return 1
    version = str(Version(__version__.split("+")[0]))
    text = f"""
        [tox]
        env_list =
            py{"".join(str(i) for i in sys.version_info[0:2])}
        minversion = {version}

        [testenv]
        description = run the tests with pytest
        package = wheel
        wheel_build_env = .pkg
        deps =
            pytest>=6
        commands =
            pytest {{tty:--color=yes}} {{posargs}}
    """
    content = dedent(text).lstrip()

    print(f"tox {__version__} quickstart utility, will create {tox_ini}:")  # ruff:ignore[print]  # terminal output
    print(content, end="")  # ruff:ignore[print]  # terminal output

    root.mkdir(parents=True, exist_ok=True)
    tox_ini.write_text(content)
    return 0


def _find_config(root: Path) -> Path | None:
    if not root.is_dir():
        return None
    try:
        return discover_source(root, None).path
    except HandledError:
        return None
