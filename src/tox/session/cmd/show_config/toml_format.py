from __future__ import annotations

__lazy_modules__ = [
    "colorama",
    "tomli_w",
    f"{__spec__.parent}.common",  # ty: ignore[missing-union-attribute]  # imported modules have a spec
]

import re
from typing import TYPE_CHECKING, Final

import tomli_w
from colorama import Fore

from .common import build_structured_result, write_output

if TYPE_CHECKING:
    from tox.session.state import State

_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    ^ \[ .* ] $     # section header like [env.py]
    """,
    re.MULTILINE | re.VERBOSE,
)
_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    ^ ( [a-zA-Z0-9_-]+        # bare key
      | " (?: [^"\\] | \\. )* "  # quoted key, including escaped characters
      )
    (?= [ ]* = )            # leave the separator unchanged
    """,
    re.MULTILINE | re.VERBOSE,
)


def show_config_toml(state: State) -> int:
    """Show the configuration in the TOML format.

    :param state: the state of the run

    :returns: the exit code

    """
    result, has_exception = build_structured_result(state)
    output = tomli_w.dumps(result).removesuffix("\n")
    write_output(output, state.conf.options.output_file, state.conf.options.is_colored, colorize)
    return -1 if has_exception else 0


def colorize(text: str) -> str:
    """Add the color to the headers and keys of a TOML output.

    :param text: the TOML text

    :returns: the colored text

    """  # simplint: ignore[function-docstring] existing formatter docs
    delimiter: str | None = None
    lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if delimiter is None:
            colored = _HEADER_RE.sub(lambda match: f"{Fore.YELLOW}{match.group()}{Fore.RESET}", line)
            lines.append(_KEY_RE.sub(rf"{Fore.GREEN}\1{Fore.RESET}", colored))
        else:
            lines.append(line)
        delimiter = _update_multiline_state(line, delimiter)
    return "".join(lines)


def _update_multiline_state(line: str, delimiter: str | None) -> str | None:
    index = 0
    length = len(line)
    while index < length:
        if delimiter is not None:
            if delimiter == '"""' and line[index] == "\\":
                index += 2
                continue
            if line.startswith(delimiter, index):
                index += 3
                delimiter = None
                continue
            index += 1
            continue
        char = line[index]
        if char == "#":
            break
        if char in {'"', "'"}:
            triple = char * 3
            if line.startswith(triple, index):
                delimiter = triple
                index += 3
                continue
            index = _skip_single_line_string(line, index, char)
            continue
        index += 1
    return delimiter


def _skip_single_line_string(line: str, index: int, quote: str) -> int:
    index += 1
    length = len(line)
    while index < length:
        char = line[index]
        if quote == '"' and char == "\\":
            index += 2
            continue
        if char == quote:
            return index + 1
        index += 1
    return length


__all__ = [
    "show_config_toml",
]
