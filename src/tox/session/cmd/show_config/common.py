from __future__ import annotations  # simplint: ignore[catch-all-module]  # shared show-config output

__lazy_modules__ = [
    "pathlib",
    "tox.config.loader.native",
    "tox.report",
    "tox.util.redact",
]

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Final

from tox.config.loader.native import to_native
from tox.report import HandledError
from tox.util.redact import redact_argv, redact_exception, redact_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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
        runner_type = type(tox_env).__name__
        env_data, exc = _collect_conf(tox_env.conf, keys, {"type": runner_type})
        if not keys:
            env_data = {"type": runner_type, **env_data}
        if exc:
            has_exception = True
        envs[tox_env.conf.name] = env_data
    result["env"] = envs

    if show_everything or state.conf.options.show_core:
        tox_data, exc = _collect_conf(state.conf.core, keys, {})
        has_exception = has_exception or exc
        result["tox"] = tox_data

    return result, has_exception


def _collect_conf(conf: ConfigSet, keys: list[str], extra: Mapping[str, str]) -> tuple[dict[str, JsonValue], bool]:
    data: dict[str, JsonValue] = {}
    has_exception = False
    for key in keys or conf:
        if key not in conf:
            if key in extra:
                data[key] = extra[key]
            continue
        key = conf.primary_key(key)  # ruff:ignore[redefined-loop-name]  # loop rebinding intended
        try:
            data[key] = _mask_shown_value(to_native(conf[key]))
        except Exception as exception:
            if os.environ.get("_TOX_SHOW_CONFIG_RAISE"):  # pragma: no branch  # other outcome untested
                raise  # pragma: no cover  # untested error path
            data[key] = {"error": redact_exception(exception)}
            has_exception = True
    if (unused := conf.unused()) and not keys:
        data["unused"] = sorted(unused)
    return data, has_exception


def _mask_shown_value(value: JsonValue) -> JsonValue:
    """Mask the secrets in a value that ``tox config`` shows.

    :param value: the native value of a configuration key

    :returns: the value with the secret-named entries and the secrets inside its strings masked

    """
    if isinstance(value, dict):
        return {
            key: redact_value(key, item) if isinstance(item, str) else _mask_shown_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask_shown_value(item) for item in value]
    if isinstance(value, str):
        return redact_argv([value])[0]
    return value


_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"^(\s*)([A-Za-z_][\w.-]*)=(.*)$")


def mask_shown_text(text: str) -> str:
    """Mask the secrets in a rendered value that ``tox config`` shows.

    :param text: the rendered value

    :returns: the text with the secret-named assignments and the secrets inside each line masked

    """
    lines: list[str] = []
    for line in text.splitlines():
        if match := _ASSIGNMENT.match(line):
            indent, name, value = match[1], match[2], match[3]
            line = f"{indent}{name}={redact_value(name, value)}"
        lines.append(redact_argv([line])[0])
    return "\n".join(lines)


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
    "mask_shown_text",
    "write_output",
    "write_output_file",
]
