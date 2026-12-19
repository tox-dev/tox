from __future__ import annotations  # simplint: ignore[catch-all-module]  # shared show-config output

__lazy_modules__ = [
    "copy",
    "pathlib",
    "tox.config.loader.native",
    "tox.config.set_env",
    "tox.config.types",
    "tox.report",
    "tox.util.redact",
]

import os
from copy import copy
from pathlib import Path
from typing import TYPE_CHECKING

from tox.config.loader.native import to_native
from tox.config.set_env import SetEnv
from tox.config.types import Command
from tox.report import HandledError
from tox.util.redact import redact_argv, redact_exception, redact_value

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import TypeGuard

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
        key = conf.primary_key(key)  # ruff:ignore[redefined-for-or-with-target]  # loop rebinding intended
        try:
            data[key] = _shown_value(conf, key)
        except Exception as exception:
            if os.environ.get("_TOX_SHOW_CONFIG_RAISE"):  # pragma: no branch  # other outcome untested
                raise  # pragma: no cover  # untested error path
            data[key] = {"error": redact_exception(exception)}
            has_exception = True
    if (unused := conf.unused()) and not keys:
        data["unused"] = sorted(unused)
    return data, has_exception


def _shown_value(conf: ConfigSet, key: str) -> JsonValue:
    value = conf[key]
    if needs_mask_before_rendering(value):
        return to_native(mask_before_rendering(value))
    return _mask_strings(to_native(value))


def needs_mask_before_rendering(value: object) -> TypeGuard[SetEnv | Command | list[Command]]:
    """Check whether rendering would lose variable names or argument boundaries.

    :param value: the configuration value to display

    :returns: whether to mask the value before converting it to text

    """
    return isinstance(value, (SetEnv, Command)) or (
        isinstance(value, list) and all(isinstance(item, Command) for item in value)
    )


def mask_before_rendering(value: SetEnv | Command | list[Command]) -> dict[str, str] | Command | list[Command]:
    """Mask environment values and command arguments before quoting or joining them.

    :param value: the environment or commands to display

    :returns: a copy with secrets masked for display

    """
    if isinstance(value, SetEnv):
        return {key: redact_argv([redact_value(key, value.load(key))])[0] for key in sorted(value)}
    if isinstance(value, Command):
        return _masked_command(value)
    return [_masked_command(command) for command in value]


def _masked_command(command: Command) -> Command:
    masked = copy(command)
    masked.args = redact_argv(command.args)
    return masked


def _mask_strings(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {key: _mask_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_strings(item) for item in value]
    if isinstance(value, str):
        return redact_argv([value])[0]
    return value


def write_output(
    output: str,
    output_file: Path | None,
    is_colored: bool,  # ruff:ignore[boolean-annotated-positional-parameter]  # keeps the signature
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
    "mask_before_rendering",
    "needs_mask_before_rendering",
    "write_output",
    "write_output_file",
]
