from __future__ import annotations

__lazy_modules__ = [
    "colorama",
    "pathlib",
    "textwrap",
    "tox.config.loader.stringify",
    "tox.util.redact",
    f"{__spec__.parent}.common",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import os
import sys
from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

from colorama import Fore

from tox.config.loader.stringify import stringify
from tox.util.redact import redact_argv, redact_exception

from .common import mask_before_rendering, needs_mask_before_rendering, write_output_file

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tox.config.sets import ConfigSet
    from tox.session.state import State
    from tox.tox_env.api import ToxEnv


def show_config_ini(state: State) -> int:
    """Show the configuration in the ini format.

    :param state: the state of the run

    :returns: the exit code

    """
    output_file = state.conf.options.output_file
    # color belongs to the terminal only - a file must hold plain text
    is_colored = state.conf.options.is_colored and output_file is None
    keys: list[str] = state.conf.options.list_keys_only
    # the terminal streams each line as its value materializes (evaluation can be slow); a file is written whole
    lines: list[str] = []
    emit: Callable[[str], None] = lines.append if output_file is not None else _write_line
    has_exception = False
    is_first = True

    def _emit_env(tox_env: ToxEnv) -> None:
        nonlocal has_exception, is_first
        if not is_first:
            emit("")
        is_first = False
        emit(_colored(f"[testenv:{tox_env.conf.name}]", Fore.YELLOW, enabled=is_colored))
        runner_type = type(tox_env).__name__
        if not keys:
            emit(_key_value("type", runner_type, is_colored=is_colored))
        if _emit_conf(emit, tox_env.conf, keys, {"type": runner_type}, is_colored=is_colored):
            has_exception = True

    for name in state.envs.iter(package=True):
        _emit_env(state.envs[name])

    if state.conf.options.env.is_all or state.conf.options.show_core:
        emit("")
        emit(_colored("[tox]", Fore.YELLOW, enabled=is_colored))
        if _emit_conf(emit, state.conf.core, keys, {}, is_colored=is_colored):
            has_exception = True
    if output_file is not None:
        write_output_file(Path(output_file), "\n".join(lines))
    return -1 if has_exception else 0


def _write_line(line: str) -> None:
    sys.stdout.write(f"{line}\n")


def _colored(msg: str, color: str, *, enabled: bool) -> str:
    return f"{color}{msg}{Fore.RESET}" if enabled else msg


def _key_value(key: str, value: str, *, is_colored: bool, multi_line: bool = False) -> str:
    if multi_line:
        return f"{_colored(key, Fore.GREEN, enabled=is_colored)} =\n{indent(value, prefix='  ')}"
    return f"{_colored(key, Fore.GREEN, enabled=is_colored)} = {value}"


def _emit_conf(
    emit: Callable[[str], None], conf: ConfigSet, keys: Sequence[str], extra: Mapping[str, str], *, is_colored: bool
) -> bool:
    has_exception = False
    selected: dict[str, None] = {}
    for key in keys:
        if key in conf:
            selected[conf.primary_key(key)] = None
        elif key in extra:
            selected[key] = None
    for key in selected if keys else conf:
        if key not in conf:
            emit(_key_value(key, extra[key], is_colored=is_colored))
            continue
        try:
            as_str, multi_line = _stringify_config(conf, key)
        except Exception as exception:  # because e.g. the interpreter cannot be found
            if os.environ.get("_TOX_SHOW_CONFIG_RAISE"):  # pragma: no branch  # other outcome untested
                raise  # pragma: no cover  # untested error path
            as_str = _colored(f"# Exception: {redact_exception(exception)}", Fore.LIGHTRED_EX, enabled=is_colored)
            multi_line = False
            has_exception = True
        if multi_line and "\n" not in as_str:
            multi_line = False
        emit(_key_value(key, as_str, is_colored=is_colored, multi_line=multi_line))
    if (unused := conf.unused()) and not keys:
        emit(_colored(f"# !!! unused: {', '.join(unused)}", Fore.CYAN, enabled=is_colored))
    return has_exception


def _stringify_config(conf: ConfigSet, key: str) -> tuple[str, bool]:
    value = conf[key]
    if needs_mask_before_rendering(value):
        return stringify(mask_before_rendering(value))
    text, multi_line = stringify(value)
    return "\n".join(redact_argv(text.split("\n"))), multi_line


__all__ = [
    "show_config_ini",
]
