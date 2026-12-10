from __future__ import annotations

__lazy_modules__ = [
    "itertools",
    "logging",
    "pathlib",
    "tox.config.types",
    "tox.report",
]

import logging
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Final

from tox.config.types import MissingRequiredConfigKeyError
from tox.report import HandledError

from .legacy_toml import LegacyToml
from .setup_cfg import SetupCfg
from .toml_pyproject import TomlPyProject
from .toml_tox import TomlTox
from .tox_ini import ToxIni

if TYPE_CHECKING:
    from .api import Source

_SOURCE_TYPES: Final[tuple[type[Source], ...]] = (
    ToxIni,
    SetupCfg,
    TomlPyProject,
    LegacyToml,
    TomlTox,
)


def discover_source(config_file: Path | None, root_dir: Path | None) -> Source:
    """Discover a source for configuration.

    :param config_file: the file storing the source
    :param root_dir: the root directory as set by the user (None means not set)

    :returns: the source of the config

    :raises HandledError: when a configuration file exists but cannot be loaded, or none is found

    """
    if config_file is None:
        src = _locate_source()
        if src is None:
            src = _create_default_source(root_dir)
    elif config_file.is_dir():
        src = find_source_in_directory(config_file)
        if src is None:
            msg = f"could not find any config file in {config_file}"
            raise HandledError(msg)
    else:
        src = _load_exact_source(config_file)
    return src


def _locate_source() -> Source | None:
    folder = Path.cwd()
    for base in chain([folder], folder.parents):
        for src_type in _SOURCE_TYPES:
            candidate: Path = base / src_type.FILENAME
            if candidate.exists():
                try:
                    return src_type(candidate)
                except MissingRequiredConfigKeyError as exc:
                    msg = f"{src_type.__name__} skipped loading {candidate.resolve()} due to {exc}"
                    logging.info(msg)
                except (ValueError, OSError) as exc:
                    msg = f"{src_type.__name__} failed loading {candidate.resolve()} due to {exc}"
                    raise HandledError(msg) from exc
    return None


def _create_default_source(root_dir: Path | None) -> Source:
    if root_dir is None:  # if set use that
        empty = Path.cwd()
        for base in chain([empty], empty.parents):
            if (base / "pyproject.toml").exists():
                empty = base
                break
    else:  # if not set use where we find pyproject.toml in the tree or cwd
        empty = root_dir
    names = " or ".join({i.FILENAME: None for i in _SOURCE_TYPES})
    logging.warning("No loadable %s found, assuming empty tox.ini at %s", names, empty)
    return ToxIni(empty / "tox.ini", content="")


def find_source_in_directory(directory: Path) -> Source | None:
    """Find the first tox configuration in a single directory.

    :param directory: the directory to search

    :returns: the source of the config, or None if no file configures tox

    :raises HandledError: when a candidate cannot be loaded

    """
    for src_type in _SOURCE_TYPES:
        candidate: Path = directory / src_type.FILENAME
        if not candidate.exists():
            continue
        try:
            return src_type(candidate)
        except MissingRequiredConfigKeyError:
            continue
        except (ValueError, OSError) as exc:
            msg = f"{src_type.__name__} failed loading {candidate.resolve()} due to {exc}"
            raise HandledError(msg) from exc
    return None


def _load_exact_source(config_file: Path) -> Source:
    # if the filename matches to the letter some config file name do not fallback to other source types
    if not config_file.exists():
        msg = f"config file {config_file} does not exist"
        raise HandledError(msg)
    # a renamed file, such as a copy of tox.toml, is read in the format its suffix names
    for src_type in [s for s in _SOURCE_TYPES if config_file.name == s.FILENAME] or [
        s for s in _SOURCE_TYPES if s.FILENAME.endswith(".toml") == (config_file.suffix == ".toml")
    ]:
        try:
            return src_type(config_file)
        except MissingRequiredConfigKeyError:
            pass
        except (ValueError, OSError) as exc:
            msg = f"{src_type.__name__} failed loading {config_file.resolve()} due to {exc}"
            raise HandledError(msg) from exc
    msg = f"could not recognize config file {config_file}"
    raise HandledError(msg)


__all__ = [
    "discover_source",
    "find_source_in_directory",
]
