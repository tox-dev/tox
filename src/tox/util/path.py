from __future__ import annotations

__lazy_modules__ = [
    "contextlib",
    "pathlib",
    "shutil",
]

import errno
import os
import stat
import sys
from contextlib import suppress
from pathlib import Path
from shutil import rmtree
from threading import Lock
from typing import TYPE_CHECKING, Final, Protocol

if TYPE_CHECKING:
    from types import TracebackType

_CACHEDIR_TAG: Final[str] = """\
Signature: 8a477f597d28d172789f06886806bc55
# This file is a cache directory tag created by tox.
# For information about cache directory tags, see:
#	https://bford.info/cachedir/spec.html
"""
# environments set up in parallel must not see a linked work directory half claimed
_CLAIM_LOCK: Final[Lock] = Lock()


def check_work_dir_link(work_dir: Path, root: Path) -> str | None:
    """Check that a link at the work directory, or between it and the project root, leads to a directory tox owns.

    A user may link the work directory elsewhere, for example to another disk, but such a link can also arrive with a
    checkout. tox empties and fills the directories below its work directory, so it follows a link only to a directory
    that is new, empty, carries the tag tox writes, or holds an environment of a tox that predates the tag. tox tags
    such a directory here, before anything fills it.

    :param work_dir: the work directory, with its links unresolved
    :param root: the resolved project root; links above it, and work directories outside it, are the user's choice

    :returns: why tox must not use the work directory, ``None`` when it may

    """
    link: Final[Path | None] = next(
        (
            path
            for path in (work_dir, *work_dir.parents)
            if path.parent.resolve().is_relative_to(root) and (path.is_symlink() or is_junction(path))
        ),
        None,
    )
    if link is None:
        return None
    with _CLAIM_LOCK:
        with suppress(OSError, UnicodeDecodeError):
            if (work_dir / "CACHEDIR.TAG").read_text(encoding="utf-8") == _CACHEDIR_TAG:
                return None
        with suppress(FileExistsError, NotADirectoryError):  # a dangling link or a file is in the way
            ensure_private_dir(work_dir)
            entries: Final[list[Path]] = list(work_dir.iterdir())
            # tox before 4.39 wrote no tag, but recorded each environment it set up
            if not entries or any((entry / ".tox-info.json").is_file() for entry in entries):
                ensure_cachedir_tag(work_dir)
                return None
    return (
        f"{link} links the work directory to a directory tox did not create;"
        " delete the link or point it at an empty directory"
    )


def is_junction(path: Path) -> bool:
    """Check whether a path is a Windows junction, which ``Path.is_symlink`` does not report.

    :param path: the path to check

    :returns: ``True`` when the path is a junction, even one whose target is missing

    """
    return (
        sys.platform == "win32"
        and os.path.lexists(path)
        and getattr(path.lstat(), "st_reparse_tag", None) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    )


def ensure_private_dir(path: Path) -> None:
    """Create a directory, and its parents, that only the current user can access.

    :param path: the directory to create

    """
    try:
        path.mkdir(mode=0o700, exist_ok=True)
    except FileNotFoundError:
        ensure_private_dir(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)


def ensure_cachedir_tag(work_dir: Path) -> None:
    """Ensure a ``CACHEDIR.TAG`` file exists in *work_dir* per https://bford.info/cachedir/spec.html.

    :param work_dir: the directory to create the tag in

    """
    tag_path = work_dir / "CACHEDIR.TAG"
    if not tag_path.exists():
        ensure_private_dir(work_dir)
        tag_path.write_text(_CACHEDIR_TAG, encoding="utf-8")


def ensure_private_work_dir(file: Path, work_dir: Path) -> None:
    """Create the work directory with owner-only access when a file about to be written lies within it.

    :param file: the file about to be written
    :param work_dir: the work directory

    """
    if file.parent.resolve().is_relative_to(work_dir.resolve()):
        ensure_private_dir(work_dir)


def ensure_empty_dir(path: Path, except_filename: str | None = None) -> None:
    """Make sure a directory exists and is empty, removing its content.

    :param path: the directory to make empty
    :param except_filename: the name of a file to keep in the directory, ``None`` to keep none

    :raises ForeignLinkError: when *path* passes through a link another account can retarget

    """
    # O_NOFOLLOW guards only the last component, so a parent link would redirect the emptying anywhere
    ensure_no_foreign_link(path)
    unlink_if_link(path)
    if path.exists():
        if path.is_dir():
            directory_flag: Final[int | None] = getattr(os, "O_DIRECTORY", None)
            nofollow_flag: Final[int | None] = getattr(os, "O_NOFOLLOW", None)
            if rmtree.avoids_symlink_attacks and directory_flag is not None and nofollow_flag is not None:
                _empty_dir_fd(path, except_filename, directory_flag | nofollow_flag)
            else:
                _empty_dir_path(path, except_filename)
        else:
            path.unlink()
            path.mkdir()
    else:
        path.mkdir(parents=True)


def ensure_no_foreign_link(path: Path) -> None:
    """Refuse a path that passes through a link another account can retarget.

    :param path: the path to check, together with each of its parents and every link target met while resolving it

    :raises ForeignLinkError: when resolving the path meets a link that :func:`is_foreign_link` reports
    :raises OSError: when resolving the path follows more links than the operating system would

    """
    if sys.platform == "win32":  # pragma: win32 cover
        return
    owners: Final[frozenset[int]] = frozenset({0, os.geteuid()})
    absolute: Final[Path] = path.absolute()
    current = Path(absolute.anchor)
    pending: Final[list[str]] = list(reversed(absolute.parts[1:]))
    # walk one component at a time, since resolving in one go would hide a foreign link behind a trusted one
    links_left = 40  # the Linux kernel's limit on links followed in one lookup
    while pending:
        candidate = current.parent if (part := pending.pop()) == ".." else current / part
        if not candidate.is_symlink():
            current = candidate
            continue
        if is_foreign_link(candidate, owners):
            directory: os.stat_result = current.stat()
            msg = (
                f"{candidate} is a link another account can retarget (link owner uid {candidate.lstat().st_uid}, "
                f"directory owner uid {directory.st_uid}, mode {stat.S_IMODE(directory.st_mode):04o})"
            )
            raise ForeignLinkError(msg)
        if (links_left := links_left - 1) < 0:
            raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(path))
        target = candidate.readlink()
        if target.is_absolute():
            current = Path(target.anchor)
            target = target.relative_to(current)
        pending.extend(reversed(target.parts))


def is_foreign_link(path: Path, owners: frozenset[int]) -> bool:
    """Check whether a path is a link that an account outside *owners* can retarget.

    :param path: the path to check
    :param owners: the user ids trusted to create links

    :returns: ``True`` when another account owns the directory holding the link, or owns the link inside a directory
        others can write

    """
    if not path.is_symlink():
        return False
    directory: Final[os.stat_result] = path.parent.stat()
    return directory.st_uid not in owners or (
        bool(directory.st_mode & (stat.S_IWGRP | stat.S_IWOTH)) and path.lstat().st_uid not in owners
    )


class ForeignLinkError(PermissionError):
    """A directory tox would empty sits below a link that another account can retarget."""


def unlink_if_link(path: Path) -> bool:
    """Remove a symlink or Windows junction at an exact path.

    :param path: the entry to check

    :returns: whether a link was removed

    """
    if path.is_symlink():
        path.unlink()
    elif is_junction(path):
        path.rmdir()
    else:
        return False
    return True


def _empty_dir_fd(path: Path, except_filename: str | None, flags: int) -> None:
    dir_fd: Final[int] = os.open(path, os.O_RDONLY | flags)
    try:
        with os.scandir(dir_fd) as scan:
            entries: Final[list[os.DirEntry[str]]] = list(scan)
        for entry in entries:
            if entry.name == except_filename:
                continue
            if entry.is_dir(follow_symlinks=False):
                rmtree(entry.name, ignore_errors=True, dir_fd=dir_fd)
            else:
                os.unlink(entry.name, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)


def _empty_dir_path(path: Path, except_filename: str | None) -> None:
    for sub_path in path.iterdir():
        if sub_path.name == except_filename or unlink_if_link(sub_path):
            continue
        if sub_path.is_dir():
            if sys.version_info >= (3, 12):  # pragma: >=3.12 cover
                rmtree(sub_path, onexc=_retry_unlink)
            else:  # pragma: <3.12 cover
                rmtree(sub_path, onerror=_retry_unlink)
        else:
            _unlink(sub_path)


def _retry_unlink(
    func: _FailedCall, path: str, _exc: BaseException | tuple[type[BaseException], BaseException, TracebackType | None]
) -> None:
    # rmtree also reports failed os.open, os.scandir and os.close calls; retrying those cannot help, so they stay behind
    if func is os.unlink:
        with suppress(OSError):
            _unlink(Path(path))


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except PermissionError:
        # Windows refuses to delete a read-only file; a symlink is left as is so its target keeps its mode
        if path.is_symlink() or path.stat().st_mode & stat.S_IWRITE:
            raise
        path.chmod(stat.S_IWRITE)
        path.unlink()


class _FailedCall(Protocol):
    def __call__(self, target: str | int, /) -> None: ...


def ensure_gitignore(path: Path) -> None:
    """Create a ``.gitignore`` file with ``*`` in the given directory if one does not already exist.

    This prevents tox-managed directories (like ``.tox/``) from being tracked by git, so users don't need to add them to
    their project's ``.gitignore``.

    :param path: the directory in which to create the ``.gitignore`` file

    """
    if not (gitignore := path / ".gitignore").exists():
        path.mkdir(parents=True, exist_ok=True)
        gitignore.write_text("*\n", encoding="utf-8")


__all__ = [
    "ForeignLinkError",
    "check_work_dir_link",
    "ensure_cachedir_tag",
    "ensure_empty_dir",
    "ensure_gitignore",
    "ensure_no_foreign_link",
    "ensure_private_dir",
    "ensure_private_work_dir",
    "is_foreign_link",
    "is_junction",
    "unlink_if_link",
]
