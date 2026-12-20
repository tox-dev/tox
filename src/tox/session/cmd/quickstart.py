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

from tox.config.source import find_source_in_directory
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
    try:
        refusal = _refusal(root, tox_ini)
        if refusal is None:
            root.mkdir(parents=True, exist_ok=True)
            with tox_ini.open("x", encoding="utf-8") as config_file:
                config_file.write(content)
    except HandledError as exception:
        refusal = f"{exception}, refusing to create {tox_ini}"
    except OSError as exception:
        if isinstance(exception, FileExistsError) and exception.filename == str(tox_ini):
            refusal = f"{tox_ini} already exist, refusing to overwrite"
        else:
            where = f": {exception.filename}" if exception.filename not in {None, str(tox_ini)} else ""
            refusal = f"could not create {tox_ini}{where}: {exception.strerror}"
    if refusal is not None:
        print(refusal)  # ruff:ignore[print]  # terminal output
        return 1

    print(f"tox {__version__} quickstart utility, created {tox_ini}:")  # ruff:ignore[print]  # terminal output
    print(content, end="")  # ruff:ignore[print]  # terminal output
    return 0


def _refusal(root: Path, tox_ini: Path) -> str | None:
    if tox_ini.is_symlink() and not tox_ini.exists():  # writing through a broken link would reach its target
        return f"{tox_ini} is a symbolic link, refusing to overwrite"
    if tox_ini.exists():
        return f"{tox_ini} already exist, refusing to overwrite"
    if (root.exists() or root.is_symlink()) and not root.is_dir():
        return f"{root} is not a directory, refusing to create {tox_ini}"
    if root.is_dir() and (source := find_source_in_directory(root)) is not None:
        return f"{source.path} configures tox, refusing to create {tox_ini}"
    return None
