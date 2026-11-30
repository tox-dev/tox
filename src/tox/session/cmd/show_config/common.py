from __future__ import annotations  # simplint: ignore[catch-all-module]  # shared show-config output

__lazy_modules__ = [
    "pathlib",
    "tox.config.loader.native",
    "tox.report",
]

import os
from pathlib import Path
from typing import TYPE_CHECKING

from tox.config.loader.native import to_native
from tox.report import HandledError

if TYPE_CHECKING:
    from collections.abc import Callable

    from tox.config.sets import ConfigSet
    from tox.session.state import State
    from tox.util.json_types import JsonValue


def build_structured_result(state: State) -> tuple[dict[str, JsonValue], bool]:
    """Build the configuration of the selected environments as nested dictionaries.

    :param state: the state of the run

    :returns: the configuration, and whether any value failed to load

    """
    keys: list[str] = state.conf.options.list_keys_only
    show_everything = state.conf.options.env.is_all
    has_exception = False
    result: dict[str, JsonValue] = {}

    envs: dict[str, JsonValue] = {}
    for name in state.envs.iter(package=True):
        tox_env = state.envs[name]
        env_data, exc = _collect_conf(tox_env.conf, keys)
        if not keys:
            env_data = {"type": type(tox_env).__name__, **env_data}
        if exc:
            has_exception = True
        envs[tox_env.conf.name] = env_data
    result["env"] = envs

    if show_everything or state.conf.options.show_core:
        tox_data, exc = _collect_conf(state.conf.core, keys)
        has_exception = has_exception or exc
        result["tox"] = tox_data

    return result, has_exception


def _collect_conf(conf: ConfigSet, keys: list[str]) -> tuple[dict[str, JsonValue], bool]:
    data: dict[str, JsonValue] = {}
    has_exception = False
    for key in keys or conf:
        if key not in conf:
            continue
        key = conf.primary_key(key)  # ruff:ignore[redefined-loop-name]  # loop rebinding intended
        try:
            data[key] = to_native(conf[key])
        except Exception as exception:
            if os.environ.get("_TOX_SHOW_CONFIG_RAISE"):  # pragma: no branch  # other outcome untested
                raise  # pragma: no cover  # untested error path
            data[key] = {"error": format_config_error(exception)}
            has_exception = True
    if (unused := conf.unused()) and not keys:
        data["unused"] = sorted(unused)
    return data, has_exception


def format_config_error(exception: Exception) -> str:
    """Describe an error raised while loading a configuration value.

    :param exception: the error

    :returns: the description of the error

    """
    if isinstance(exception, UnicodeDecodeError):
        return f"UnicodeDecodeError at byte {exception.start}"
    return repr(exception)


def write_output(
    output: str,
    output_file: Path | None,
    is_colored: bool,  # ruff:ignore[boolean-type-hint-positional-argument]  # keeps the signature
    colorize: Callable[[str], str],
) -> None:
    """Write the output to a file, or print it to the terminal.

    :param output: the text to write
    :param output_file: the file to write to, ``None`` to print instead
    :param is_colored: whether the output is printed in color
    :param colorize: the function that adds the color to the text

    """
    if output_file is not None:
        write_output_file(Path(output_file), output)
    else:
        print(colorize(output) if is_colored else output)  # ruff:ignore[print]  # terminal output


def write_output_file(output_file: Path, output: str) -> None:
    """Write the output to a file, creating its directory when needed.

    :param output_file: the file to write to
    :param output: the text to write

    :raises tox.report.HandledError: when the file cannot be written

    """
    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(f"{output}\n", encoding="utf-8")
    except OSError as exception:
        msg = f"could not write the configuration to {output_file}: {exception}"
        raise HandledError(msg) from exception


__all__ = [
    "build_structured_result",
    "format_config_error",
    "write_output",
    "write_output_file",
]
