from __future__ import annotations

__lazy_modules__ = ["importlib.util"]

import importlib.util
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType


def load_inline(path: Path) -> ModuleType | None:
    # nox uses here the importlib.machinery.SourceFileLoader but I consider this similarly good, and we can keep any
    # name for the tox file, its content will always be loaded in this module from a system point of view
    """Load the ``toxfile.py`` or ``☣.py`` module next to the project configuration.

    :param path: the path of the project configuration file

    :returns: the loaded module, or ``None`` when there is no such file

    """
    for name in ("toxfile", "☣"):
        candidate = path.parent / f"{name}.py"
        if candidate.exists():
            return _load_plugin(candidate)
    return None


def _load_plugin(path: Path) -> ModuleType:
    module_name = path.stem
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:  # pragma: no cover  # a .py file always has a source loader
        msg = f"cannot load {path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    in_folder = str(path.parent)
    # last on the path, so the standard library and installed modules win over same-named files next to the toxfile
    sys.path.append(in_folder)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[module_name]
        raise
    finally:
        del sys.path[len(sys.path) - 1 - sys.path[::-1].index(in_folder)]
    return module


__all__ = [
    "load_inline",
]
