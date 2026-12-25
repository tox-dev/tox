"""Helpers for masking secret-looking content in user-facing logs."""

from __future__ import annotations

__lazy_modules__ = [
    "configparser",
    "itertools",
]

import re
from configparser import MissingSectionHeaderError, ParsingError
from itertools import chain
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

# Based on the gitleaks ``generic-api-key`` rule.
# See https://github.com/gitleaks/gitleaks/blob/master/config/gitleaks.toml#L587
# A keyword only counts as a whole part of the name, split on separators and case changes, so
# ``SPHINX_APIDOC_OPTIONS`` and ``AUTHOR_NAME`` stay visible while ``API_TOKEN`` and ``apiKey`` are masked.
# Keywords joined without a separator, such as ``APIKEY``, count too.
_SECRET_KEYWORDS: Final[tuple[str, ...]] = (
    "access",
    "api",
    "auth",
    "authentication",
    "authorization",
    "client",
    "cred",
    "credential",
    "credentials",
    "key",
    "oauth",
    "passwd",
    "password",
    "private",
    "pwd",
    "secret",
    "token",
)
_SECRET_KEYWORD_SET: Final[frozenset[str]] = frozenset(_SECRET_KEYWORDS)
_NAME_PART_REGEX: Final[re.Pattern[str]] = re.compile(
    r"""
    [A-Z]+(?=[A-Z][a-z])  # Keep the K in APIKey for the next word.
    | [A-Z][a-z]+         # Keep Key together in apiKey.
    | [A-Z]+              # Preserve uppercase names such as APIDOC.
    | [a-z]+              # Preserve lowercase names such as apidoc.
    | [0-9]+              # Separate version numbers from adjacent words.
    """,
    re.VERBOSE,
)


# Error messages can quote input with repr, which escapes these whitespace characters.
_ESCAPED_WHITESPACE_LOOKBEHIND: Final[str] = r"""
      (?<= \\[tnr] )
    | (?<= \\x (?: 0[bc] | 1[c-f] | 85 | a0 ) )
    | (?<= \\u (?: 1680 | 200[0-9a] | 202[89f] | 205f | 3000 ) )
"""
# Compile once for command logging; broken quotes, list separators, and line breaks can fuse flags into one token.
_INLINE_FLAG_REGEX: Final[re.Pattern[str]] = re.compile(
    rf"""
    (?<! [^=] )                   # scan each span between equals signs once
    (?= [^=]* = )                 # avoid retrying every dash when there is no equals sign
    [^=]*?                        # the part before the first flag
    (?P<flag>
        (?:
            (?<! [\w\-/] )        # not inside a word, after a dash, or in a URL path segment
            (?<! \w\[ )           # not in a bracketed test id such as test[--token=1]
            | {_ESCAPED_WHITESPACE_LOOKBEHIND}
        )
        -                         # the dash that starts the flag
        [^=]*                     # a single argument can contain quotes and spaces
        =                         # the equals sign that ends the flag
    )
    """,
    re.VERBOSE,
)


def redact_value(name: str, value: str) -> str:
    """Mask ``value`` if ``name`` looks like it identifies a secret.

    :param name: the variable / option name to test against the secret keywords.
    :param value: the value associated with ``name``; replaced with asterisks of the same length on a match.

    :returns: ``value`` unchanged, or a string of ``*`` of the same length when ``name`` matches.

    """
    if _is_secret_name(name):
        return "*" * len(value)
    return value


def _is_secret_name(name: str) -> bool:
    return any(_is_secret_part(part.lower()) for part in _NAME_PART_REGEX.findall(name))


def _is_secret_part(part: str) -> bool:
    if part in _SECRET_KEYWORD_SET or (part.endswith("s") and part[:-1] in _SECRET_KEYWORD_SET):
        return True
    core = part.removesuffix("s").removesuffix("id")
    reachable = {0}
    for index in range(len(core)):
        if index in reachable:
            reachable.update(index + len(keyword) for keyword in _SECRET_KEYWORDS if core.startswith(keyword, index))
    return len(core) in reachable and bool(core)


def redact_text(text: str) -> str:
    """Redact the secrets in free text, such as an error message that quotes a configuration value.

    :param text: the text to redact

    :returns: the text with each space-separated word redacted as :func:`redact_argv` redacts an argument

    """
    return " ".join(redact_argv(text.split(" ")))


def redact_argv(argv: Sequence[str]) -> list[str]:
    """Redact the secrets in the command line arguments, such as the passwords in URLs.

    :param argv: the command line arguments

    :returns: the arguments with the secrets replaced

    """
    result: list[str] = []
    for token in argv:
        redacted_token: str = _redact_url_userinfo(token)
        # The URL mask keeps the length but can cover a flag name, so look for the flag before and after masking.
        # A fused token has no reliable flag-value boundary, so the mask runs from the first secret flag to the end.
        mask_from: int = min(
            (
                match.end()
                for match in chain(_INLINE_FLAG_REGEX.finditer(token), _INLINE_FLAG_REGEX.finditer(redacted_token))
                if _is_secret_name(match["flag"])
            ),
            default=len(redacted_token),
        )
        result.append(f"{redacted_token[:mask_from]}{'*' * (len(redacted_token) - mask_from)}")
    return result


def _redact_url_userinfo(token: str) -> str:
    # Userinfo ends at an @, and cutting there keeps a long token without one from being rescanned at every scheme.
    end: int = token.rfind("@") + 1
    return (
        _REDACT_URL_USERINFO_PATTERN.sub(
            lambda match: f"{match['scheme']}{'*' * len(match['userinfo'])}@",
            token[:end],
        )
        + token[end:]
    )


# Lenient clients such as the urllib proxy handler accept a raw / ? # or whitespace in userinfo; a colon before the @
# tells such credentials from an @ in a path or query. Whitespace on both sides of the colon, or with a /, more likely
# joins a URL to the next words of a script or message.
_REDACT_URL_USERINFO_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"""
        (?P<scheme>
            (?<! [a-zA-Z0-9+.-] ) [0-9+.-]* [a-zA-Z] [a-zA-Z0-9+.-]* ://
            # Pip accepts grouped options such as -vi directly before a URL.
            | (?P<relative>
                (?: (?<! [^\s'"=@] ) | {_ESCAPED_WHITESPACE_LOOKBEHIND} ) (?: -[a-zA-Z]+ )? //
              )
        )
        (?P<userinfo>
            (?! / [a-zA-Z] : / )                     # not a drive path, such as file:///C:/repo@main
            (?:
                (?(relative) [^:/\s]* : [^@/\s]*     # stop at / to avoid rescanning runs of // pairs
                  | [^:\s]* : [^@\s]* )              # either may hold / ? #
                | [^:/]* : [^@/\s]*                  # whitespace in the user, with no /
                | [^:/\s]* : [^@/]*                  # whitespace in the password, with no /
            )
            (?: @ [^/\s]* )?                         # the rest of a password holding @, to the last @ before a /
            |
            [^/?#\s]+                                # a user without a password
        )
        @                                            # the separator before the host
        """,
    flags=re.VERBOSE,
)


def redact_exception(exception: Exception) -> str:
    """Describe an exception without the input text it quotes, which may hold secrets.

    :param exception: the exception to describe

    :returns: the representation of the exception, keeping only the position of the failure for decoding, encoding and
        INI parsing errors

    """
    match exception:
        case UnicodeError():
            detail = str(exception)
        case MissingSectionHeaderError():
            detail = f"no section header at line {exception.lineno}"
        case ParsingError():
            detail = f"cannot parse line {', '.join(str(line_number) for line_number, _ in exception.errors)}"
        case _:
            return repr(exception)
    return f"{type(exception).__name__}({detail!r})"


__all__ = [
    "redact_argv",
    "redact_exception",
    "redact_text",
    "redact_value",
]
