"""Expand tox factor expressions to tox environment list."""

from __future__ import annotations

__lazy_modules__ = [
    "bisect",
    "itertools",
    "operator",
    "python_discovery",
    "sysconfig",
]

import re
import sys
import sysconfig
from bisect import bisect_left
from itertools import groupby, product
from operator import itemgetter
from typing import TYPE_CHECKING, Final

from python_discovery import KNOWN_ARCHITECTURES, normalize_isa

if TYPE_CHECKING:
    from collections.abc import Iterator

LATEST_PYTHON_MINOR_MIN: Final[int] = 11
"""Lowest Python 3 minor version used when an open version range has no lower bound."""
LATEST_PYTHON_MINOR_MAX: Final[int] = 15
"""Highest Python 3 minor version used when an open version range has no upper bound."""


def filter_for_env(value: str, name: str | None) -> str:
    """Keep the lines that apply to an environment, and drop the lines of factors that do not match it.

    :param value: the value with factor conditions
    :param name: the environment name, ``None`` when unknown

    :returns: the value with only the lines that apply to the environment

    """
    current = active_factors(name)
    overall: list[str] = []
    active_continuation = False
    pending_skip = False
    # a kept line ends an open continuation when the lines after it are all dropped factor lines
    open_continuation_dropped = False
    for factors, content in expand_factors(value):
        if factors is None:
            if pending_skip and not active_continuation and not content.endswith("\\"):
                pending_skip = False
                continue
            if content:
                overall.append(content)
                open_continuation_dropped = False
            active_continuation = content.endswith("\\") if content else active_continuation
            pending_skip = False
        elif any(all((a_name in current) ^ negate for a_name, negate in group) for group in factors):
            overall.append(content)
            open_continuation_dropped = False
            active_continuation = content.endswith("\\")
            pending_skip = False
        else:
            open_continuation_dropped = active_continuation
            pending_skip = content.endswith("\\")
    if open_continuation_dropped:
        overall[-1] = overall[-1][:-1]
    return "\n".join(overall)


def active_factors(env_name: str | None) -> set[str]:
    """Factors that hold for an environment: those in its name, the platform and the machine ISA.

    :param env_name: the name of the environment, or ``None`` when it has no name

    :returns: the factors that hold for the environment

    """
    env_factors = set(env_name.split("-")) if env_name is not None else set()
    current = set(env_factors)
    current.add(sys.platform)
    parts = sysconfig.get_platform().rsplit("-", 1)
    if len(parts) > 1:
        machine_isa = normalize_isa(parts[-1])
        # Add machine ISA implicitly only when the env name does not already contain
        # an architecture factor; when it does the explicit ISA takes precedence and
        # adding the machine ISA would cause cross-architecture conflicts (#3903).
        if not (env_factors & KNOWN_ARCHITECTURES) and not any(normalize_isa(f) == machine_isa for f in env_factors):
            current.add(machine_isa)
    return current


def expand_factors(value: str) -> Iterator[tuple[list[list[tuple[str, bool]]] | None, str]]:
    """Split a value into its lines, each with the factor groups in front of its content.

    :param value: the value to split

    :yields: for each line, its factor groups (``None`` when the line has no factor prefix) and its content

    """
    for line in value.split("\n"):
        factors: list[list[tuple[str, bool]]] | None = None
        marker_search = _MARKER_SEARCH_PATTERN.search(line)
        marker_at, content = marker_search.start() if marker_search else -1, line
        if marker_at != -1:
            try:
                factors = list(_find_factor_groups(line[:marker_at].strip(), condition=True))
            except ValueError:
                pass  # when cannot extract factors keep the entire line
            else:
                content = line[marker_at + 1 :].strip()
        yield factors, content


def _find_factor_groups(value: str, *, condition: bool = False) -> Iterator[list[tuple[str, bool]]]:
    # Transform '{py,!pi}-{a,b},c' to [{'py', 'a'}, {'py', 'b'}, {'pi', 'a'}, {'pi', 'b'}, {'c'}].
    value = expand_ranges(value)
    for env in _expand_env_with_negation(value):
        factors = env.split("-")
        if condition and not all(_FACTOR_RE.fullmatch(factor) for factor in factors):
            raise ValueError(env)
        yield [_name_with_negate(factor) for factor in factors]


def expand_ranges(value: str) -> str:
    """Expand ranges in env expressions.

    Supports closed ranges ``{10-13}``, right-open ``{10-}`` (upper bound = :data:`LATEST_PYTHON_MINOR_MAX`), and
    left-open ``{-13}`` (lower bound = :data:`LATEST_PYTHON_MINOR_MIN`).

    :param value: the text with the ranges to expand

    :returns: the text with the numeric ranges expanded

    """

    def _expand(match: re.Match[str]) -> str:
        src, start_, end_, open_start, open_end = match.group("src", "start", "end", "open_start", "open_end")
        delimiter = match.group()[-1]  # the ',' or '}' that terminated the match
        if src and start_ and end_:
            start, end = int(start_), int(end_)
            direction = 1 if start < end else -1
            expansion = ",".join(str(x) for x in range(start, end + direction, direction))
        elif open_start:
            expansion = ",".join(map(str, open_minor_range(start=int(open_start))))
        elif open_end:
            expansion = ",".join(map(str, open_minor_range(stop=int(open_end))))
        else:  # a single number, leave untouched
            return match.group()
        return f"{match['space']}{expansion}{delimiter}"

    return _EXPAND_RANGES_PATTERN.sub(_expand, value)


def open_minor_range(start: int | None = None, stop: int | None = None) -> list[int]:
    """Expand an open Python 3 minor version range into the minor versions it covers.

    A bound may use the compact spelling (310 for Python 3.10); the supported window then shifts into that space,
    so ``start=310`` expands to 310 up to the compact form of the highest supported minor version.

    :param start: the first minor version, the lowest supported one when ``None``
    :param stop: the last minor version, the highest supported one when ``None``

    :returns: the minor versions in the range

    """
    # a three-digit bound uses the compact spelling (310 for Python 3.10), so shift the supported window into that
    # space: py{310-} expands to 310..315 and py{-312} to 311, 312 instead of collapsing to 310 alone or expanding
    # to every number from 11 to 312
    explicit = start if stop is None else stop
    offset = explicit - explicit % 100 if explicit is not None else 0
    first = LATEST_PYTHON_MINOR_MIN + offset if start is None else start
    last = LATEST_PYTHON_MINOR_MAX + offset if stop is None else stop
    # an explicit bound outside the supported window still names a version, so keep it rather than expand to nothing
    return list(range(first, last + 1)) or [last if start is None else first]


def _expand_env_with_negation(value: str) -> Iterator[str]:
    # Transform '{py,!pi}-{a,b},c' to ['py-a', 'py-b', '!pi-a', '!pi-b', 'c'].
    for key, group in groupby(
        _EXPAND_ENV_WITH_NEGATION_PATTERN.split(value),
        key=bool,
    ):
        # a blank entry between commas names no environment, the same as an empty one
        if key and (joined := "".join(group).strip()):
            elements = _ELEMENTS_PATTERN.split(joined)
            for variant in product(*[[i.strip() for i in elem.split(",")] for elem in elements]):
                variant_str = "".join(variant)
                if "{" in variant_str or "}" in variant_str:
                    raise ValueError(variant_str)
                yield variant_str


def _name_with_negate(factor: str) -> tuple[str, bool]:
    negated = factor.startswith("!")
    return (factor[1:] if negated else factor), negated


def check_range_substitutions(value: str, inline: list[tuple[int, int]]) -> None:
    """Reject ranges that would add entries through an inline substitution.

    :param value: the environment expression
    :param inline: ordered spans of substitutions within entries

    :raises ValueError: if an inline substitution forms a numeric range

    """
    for match in _EXPAND_RANGES_PATTERN.finditer(value):
        if "-" not in match["src"]:
            continue
        # An empty replacement at either boundary can expose an open range.
        index = bisect_left(inline, match.start("src"), key=itemgetter(1))
        if index < len(inline) and inline[index][0] <= match.end("src"):
            msg = "a substitution within an entry cannot form a numeric range"
            raise ValueError(msg)


_EXPAND_RANGES_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
        (?<! [^,{}\n] ) (?P<space> \s* )  # a range starts an entry or follows a brace group
        (?P<src>                # outer capture group
            (?:
                (?P<start> \d+ ) - (?P<end> \d+ ) # closed range: start-end
                |
                (?P<open_start> \d+ ) -  # right-open range: start-
            )
            |
            (?<= [{,] ) - (?P<open_end> \d+ )  # left-open range: -end (preceded by { or ,)
            |
            \d+                 # single number
        )
        (?: , | \} )            # followed by comma or closing brace
        """,
    flags=re.VERBOSE,
)


_EXPAND_ENV_WITH_NEGATION_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
            ( (?: \{ [^}]+ \} )+ )  # one or more brace groups
            |                        # or
            ,                        # comma separator
            """,
    flags=re.VERBOSE,
)

_ELEMENTS_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
                \{          # opening brace
                ( [^}]+ )   # capture contents
                \}          # closing brace
                """,
    flags=re.VERBOSE,
)


_MARKER_SEARCH_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
            :           # colon separator
            ( \s | $ )  # followed by whitespace or end of string
            """,
    re.VERBOSE,
)


def find_envs(value: str) -> Iterator[str]:
    """Find the distinct environment names declared through factors.

    :param value: the value to search

    :yields: each environment name once, in order of appearance

    """
    seen = set()
    for factors, _ in expand_factors(value):
        if factors is not None:
            for group in factors:
                if (env := _explode_factor(group)) not in seen:
                    yield env
                    seen.add(env)


def _explode_factor(group: list[tuple[str, bool]]) -> str:
    return "-".join([name for name, _ in group])


def extend_factors(value: str) -> Iterator[str]:
    """Expand the factor groups of a value into environment names.

    :param value: the value with factor groups

    :yields: the environment name of each factor group

    """
    for group in _find_factor_groups(value):
        yield _explode_factor(group)


_FACTOR_RE: Final[re.Pattern[str]] = re.compile(
    r"""
    (?:
        !?              # optional negation prefix
        (?: \[!? | [\w.*?\]] )    # first char: word char, dot, or fnmatch glob (*, ?, [seq], [!seq])
        (?: \[!? | [\w.*?\]-] )*  # remaining chars: the same, or hyphens
    |
        ^$              # or an empty string
    )
    """,
    re.VERBOSE,
)


__all__ = [
    "LATEST_PYTHON_MINOR_MAX",
    "LATEST_PYTHON_MINOR_MIN",
    "active_factors",
    "check_range_substitutions",
    "expand_factors",
    "expand_ranges",
    "extend_factors",
    "filter_for_env",
    "find_envs",
    "open_minor_range",
]
