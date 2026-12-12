"""Shell word expansion for project selection during completion."""

from __future__ import annotations

__lazy_modules__ = [
    "shlex",
    "typing",
]

import os
import re
import shlex
from typing import Final

_PART: Final[re.Pattern[str]] = re.compile(
    r"""
    '(?P<single>[^']*)'?                      # An open quote may run up to the cursor.
    | "(?P<double>(?:\\.|[^"\\])*(?:\\$)?)"?
    | \\.?                                    # An escaped quote or space belongs to the word.
    | [ \t]+
    | [^ \t"'\\]+
    """,
    re.DOTALL | re.VERBOSE,
)
_SPECIAL: Final[re.Pattern[str]] = re.compile(
    r"""
    \\.?                                     # Escapes in double quotes precede variable expansion.
    | \$(?:\{(?P<braced>[a-zA-Z_]\w*)\}|(?P<plain>[a-zA-Z_]\w*)|(?=[{[(0-9@*#$?!-]))
    | [][`?*{}()<>;&|!\n]                  # The shell may reinterpret these outside quotes.
    """,
    re.ASCII | re.DOTALL | re.VERBOSE,
)
_FIELD_SPLIT_OR_GLOB: Final[re.Pattern[str]] = re.compile(r"[ \t\n*?\[]")


def expand_completion_line(line: str) -> str | None:
    """Expand the shell words used for configuration discovery.

    :param line: the command line or its prefix up to the completion cursor

    :returns: input for argcomplete's lexer, or ``None`` when the shell must resolve an expression

    """
    result: list[str] = []
    word: list[str] = []
    for match in _PART.finditer(line):
        part = match[0]
        if part[0] in " \t":
            result.append(part)
            word.clear()
            continue
        word_end = match.end() == len(line) or line[match.end()] in " \t"
        value = _expand_part(match, word_start=not word, word_end=word_end)
        if value is None:
            return None
        result.append(shlex.quote(value))
        word.append(value)
        if word_end and "".join(word) == "--":
            return "".join(result) + line[match.end() :]
    return "".join(result)


def _expand_part(match: re.Match[str], *, word_start: bool, word_end: bool) -> str | None:
    if (single := match["single"]) is not None:
        return single
    if (quoted := match["double"]) is not None:
        return _expand_text(quoted, quoted=True)
    part = match[0]
    if part.startswith("\\"):
        return part[1:] if part[1:] not in {"", "\n"} else None
    if (word_start and part.startswith("#")) or (
        part.endswith("$") and match.string[match.end() : match.end() + 1] in {"'", '"'}
    ):
        return None
    prefix = ""
    if word_start and part.startswith("~"):
        home, slash, part = part.partition("/")
        if home != "~" or (not slash and not word_end) or (path := os.environ.get("HOME")) is None:
            return None
        prefix = path + slash
    suffix = _expand_text(part, quoted=False)
    return None if suffix is None else prefix + suffix


def _expand_text(text: str, *, quoted: bool) -> str | None:
    result: list[str] = []
    end = 0
    for match in _SPECIAL.finditer(text):
        result.append(text[end : match.start()])
        part = match[0]
        if (name := match["braced"] or match["plain"]) is not None:
            value = os.environ.get(name)
            # An unquoted variable can disappear, split into several arguments or match files.
            if value is None or (not quoted and (not value or _FIELD_SPLIT_OR_GLOB.search(value))):
                return None
        elif part == "\\\n":
            value = ""
        elif part.startswith("\\") and quoted:
            value = part[1:] if part[1:] in {"$", "`", '"', "\\"} else part
        elif quoted and part not in {"$", "`"}:
            value = part
        else:
            return None
        result.append(value)
        end = match.end()
    result.append(text[end:])
    return "".join(result)


__all__ = [
    "expand_completion_line",
]
