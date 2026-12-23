"""Borrowed from the pip code base."""  # simplint: ignore[catch-all-module]  # pip requirement parsing

from __future__ import annotations

__lazy_modules__ = [
    "packaging.utils",
    "urllib.parse",
    "urllib.request",
]

from os.path import isdir
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit
from urllib.request import url2pathname

from packaging.utils import canonicalize_name

if TYPE_CHECKING:
    from pathlib import Path

    from packaging.requirements import Requirement


VCS: Final[list[str]] = ["ftp", "ssh", "git", "hg", "bzr", "sftp", "svn"]
"""The names of the version control systems pip accepts in a requirement URL."""
_VALID_SCHEMAS: Final[tuple[str, ...]] = (
    "http",
    "https",
    "file",
    *VCS,
)
"""The URL schemes a requirement can be given with."""


def is_url(name: str) -> bool:
    """Check whether a requirement name is a URL.

    :param name: the requirement name

    :returns: whether it is a URL

    """
    return get_url_scheme(name) in _VALID_SCHEMAS


def get_url_scheme(url: str) -> str | None:
    """Get the scheme of a URL, including the version control prefix.

    :param url: the requirement text to take the scheme from

    :returns: the scheme, or ``None`` when there is none

    """
    if ":" not in url:
        return None
    return url.split(":", 1)[0].lower()


def check_url_directory(requirement: Requirement, argument: str, root: Path) -> None:
    """Check whether pip would read a direct reference as a directory in its working directory.

    :param requirement: the parsed dependency
    :param argument: the spelling pip receives, including any marker
    :param root: the installation working directory

    :raises ValueError: if a directory shadows the reference

    """
    if requirement.url is None:
        return
    # pip splits off the marker before checking the filesystem. The URL itself can contain semicolons.
    candidate = argument[: (argument.index(requirement.url, argument.index("@") + 1) + len(requirement.url))]
    # Before Python 3.14 Path.is_dir raises for URLs too long to be paths.
    if reads_as_path(candidate) and isdir(root / candidate):  # ruff:ignore[os-path-isdir]
        msg = f"pip would install {requirement.name} from a local directory instead of its URL"
        raise ValueError(msg)


def reads_as_path(requirement: str) -> bool:
    """Check whether pip reads a named requirement as a local directory or archive instead.

    pip tries a ``pip install`` argument as a path first: it builds a directory when the text has a path separator, and
    an archive when the text ends in an archive suffix, ignoring the markers after ``;`` and trailing extras.

    :param requirement: the requirement text passed to pip

    :returns: whether pip would install a path

    """
    name: Final[str] = requirement.split(";", 1)[0].strip()
    # os.path.abspath on Windows drops trailing dots and spaces before pip checks the suffix
    trimmed: Final[str] = name.rstrip(". ")
    path: Final[str] = trimmed.rpartition("[")[0] if trimmed.endswith("]") else trimmed
    # pip._internal.utils.filetypes.ARCHIVE_EXTENSIONS
    archive_suffixes: Final[tuple[str, ...]] = (
        ".zip",
        ".whl",
        ".tar.bz2",
        ".tbz",
        ".tar.xz",
        ".txz",
        ".tlz",
        ".tar.lz",
        ".tar.lzma",
        ".tar.gz",
        ".tgz",
        ".tar",
    )
    return "/" in name or "\\" in name or path.lower().endswith(archive_suffixes)


def url_to_path(url: str) -> str:
    """Convert a ``file:`` URL to a path on the local file system.

    :param url: the ``file:`` URL to convert

    :returns: the path

    :raises ValueError: when the URL names a host other than the local machine

    """
    _, netloc, path, _, _ = urlsplit(url)
    if not netloc or netloc.lower() == "localhost":  # According to RFC 8089, same as empty authority.
        netloc = ""
    else:
        msg = f"non-local file URIs are not supported on this platform: {url!r}"
        raise ValueError(msg)
    return url2pathname(netloc + path)


def handle_binary_option(value: str, target: set[str], other: set[str]) -> None:
    """Apply the value of a binary or release option to the sets of packages it names.

    :param value: the comma separated names, where ``:all:`` selects every package and ``:none:`` clears the selection
    :param target: the set the named packages are added to
    :param other: the set the named packages are removed from

    """
    new = value.split(",")
    while ":all:" in new:
        other.clear()
        target.clear()
        target.add(":all:")
        del new[: new.index(":all:") + 1]
        if ":none:" not in new:
            return
    for name in new:
        if name == ":none:":
            target.clear()
            continue
        normalized_name = canonicalize_name(name)
        other.discard(normalized_name)
        target.add(normalized_name)


__all__ = [
    "VCS",
    "check_url_directory",
    "get_url_scheme",
    "handle_binary_option",
    "is_url",
    "reads_as_path",
    "url_to_path",
]
