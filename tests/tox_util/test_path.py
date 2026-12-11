from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
from pathlib import Path
from shutil import rmtree
from typing import TYPE_CHECKING, Final

import pytest

from tox.util.path import (
    ForeignLinkError,
    check_work_dir_link,
    ensure_cachedir_tag,
    ensure_empty_dir,
    ensure_gitignore,
    ensure_private_dir,
    ensure_private_work_dir,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Protocol

    from pytest_mock import MockerFixture

    class _Unlink(Protocol):
        def __call__(self, path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None: ...


def test_empty_directory_removes_nested_junction(tmp_path: Path, mocker: MockerFixture) -> None:
    child = tmp_path / "child"
    child.mkdir()
    mocker.patch.object(rmtree, "avoids_symlink_attacks", False)
    mocker.patch("tox.util.path.is_junction", autospec=True, side_effect=child.__eq__)
    rmdir = mocker.spy(Path, "rmdir")

    ensure_empty_dir(tmp_path)

    rmdir.assert_called_once_with(child)
    assert list(tmp_path.iterdir()) == []


def test_ensure_cachedir_tag_creates_file(tmp_path: Path) -> None:
    ensure_cachedir_tag(tmp_path)
    tag = tmp_path / "CACHEDIR.TAG"
    assert tag.is_file()
    content = tag.read_text(encoding="utf-8")
    assert content.startswith("Signature: 8a477f597d28d172789f06886806bc55\n")
    expected_cachedir_tag = """\
Signature: 8a477f597d28d172789f06886806bc55
# This file is a cache directory tag created by tox.
# For information about cache directory tags, see:
#\thttps://bford.info/cachedir/spec.html
"""
    assert content == expected_cachedir_tag


def test_ensure_cachedir_tag_creates_parent_dirs(tmp_path: Path) -> None:
    nested = tmp_path / "a" / "b"
    ensure_cachedir_tag(nested)
    assert (nested / "CACHEDIR.TAG").is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions")
def test_ensure_cachedir_tag_creates_private_dirs(tmp_path: Path) -> None:
    nested: Final[Path] = tmp_path / "a" / "b"
    previous: Final[int] = os.umask(0o002)
    try:
        ensure_cachedir_tag(nested)
    finally:
        os.umask(previous)
    assert {stat.S_IMODE(path.stat().st_mode) for path in (nested, nested.parent)} == {0o700}


def test_ensure_cachedir_tag_idempotent(tmp_path: Path) -> None:
    ensure_cachedir_tag(tmp_path)
    tag = tmp_path / "CACHEDIR.TAG"
    first_content = tag.read_text(encoding="utf-8")
    ensure_cachedir_tag(tmp_path)
    assert tag.read_text(encoding="utf-8") == first_content


def test_ensure_cachedir_tag_does_not_overwrite(tmp_path: Path) -> None:
    tag = tmp_path / "CACHEDIR.TAG"
    tag.write_text("Signature: 8a477f597d28d172789f06886806bc55\n# custom\n", encoding="utf-8")
    ensure_cachedir_tag(tmp_path)
    assert tag.read_text(encoding="utf-8") == "Signature: 8a477f597d28d172789f06886806bc55\n# custom\n"


@pytest.fixture
def work_dir_link(tmp_path: Path) -> Path:
    link: Final[Path] = tmp_path / "project" / ".tox"
    link.parent.mkdir()
    (tmp_path / "target").mkdir()
    try:
        link.symlink_to(tmp_path / "target", target_is_directory=True)
    except OSError:  # pragma: win32 cover
        pytest.skip("creating symlinks needs privileges on Windows")
    return link


def test_check_work_dir_link_without_link(tmp_path: Path) -> None:
    work_dir: Final[Path] = tmp_path / ".tox"
    (work_dir / "py").mkdir(parents=True)

    assert check_work_dir_link(work_dir, tmp_path) is None
    assert not (work_dir / "CACHEDIR.TAG").exists()


def test_check_work_dir_link_tags_empty_target(work_dir_link: Path, tmp_path: Path) -> None:
    root: Final[Path] = work_dir_link.parent
    target: Final[Path] = tmp_path / "target"

    assert check_work_dir_link(work_dir_link, root) is None
    (target / "py").mkdir()
    assert check_work_dir_link(work_dir_link, root) is None
    assert sorted(entry.name for entry in target.iterdir()) == ["CACHEDIR.TAG", "py"]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"keep": b"keep"}, id="no-tag"),
        pytest.param({".tox-info.json": b"{}"}, id="info-not-in-env"),
        pytest.param(
            {"CACHEDIR.TAG": b"Signature: 8a477f597d28d172789f06886806bc55\n# another tool\n"}, id="tag-of-another-tool"
        ),
        pytest.param({"CACHEDIR.TAG": b"\xff"}, id="tag-not-text"),
    ],
)
def test_check_work_dir_link_rejects_used_target(work_dir_link: Path, tmp_path: Path, files: dict[str, bytes]) -> None:
    root: Final[Path] = work_dir_link.parent
    target: Final[Path] = tmp_path / "target"
    for name, content in files.items():
        (target / name).write_bytes(content)

    assert check_work_dir_link(work_dir_link, root) == (
        f"{work_dir_link} links the work directory to a directory tox did not create;"
        " delete the link or point it at an empty directory"
    )
    assert {entry.name: entry.read_bytes() for entry in target.iterdir()} == files


@pytest.mark.parametrize(
    "work_dir_name", [pytest.param(".tox", id="link-dangles"), pytest.param(".tox/sub", id="parent-link-dangles")]
)
def test_check_work_dir_link_rejects_dangling_link(work_dir_link: Path, tmp_path: Path, work_dir_name: str) -> None:
    root: Final[Path] = work_dir_link.parent
    target: Final[Path] = tmp_path / "target"
    target.rmdir()

    assert check_work_dir_link(root / work_dir_name, root) is not None
    assert not target.exists()
    assert work_dir_link.is_symlink()


@pytest.mark.parametrize("work_dir_name", [pytest.param("keep", id="file"), pytest.param("keep/sub", id="below-file")])
def test_check_work_dir_link_rejects_file_below_link(work_dir_link: Path, tmp_path: Path, work_dir_name: str) -> None:
    keep: Final[Path] = tmp_path / "target" / "keep"
    keep.write_text("keep")

    assert check_work_dir_link(work_dir_link / work_dir_name, work_dir_link.parent) is not None
    assert keep.read_text() == "keep"


def test_check_work_dir_link_tags_target_of_older_tox(work_dir_link: Path, tmp_path: Path) -> None:
    env_dir: Final[Path] = tmp_path / "target" / "py"
    env_dir.mkdir()
    (env_dir / ".tox-info.json").write_text("{}")

    assert check_work_dir_link(work_dir_link, work_dir_link.parent) is None
    assert sorted(entry.name for entry in env_dir.parent.iterdir()) == ["CACHEDIR.TAG", "py"]


def test_check_work_dir_link_tags_new_dir_below_link(work_dir_link: Path, tmp_path: Path) -> None:
    assert check_work_dir_link(work_dir_link / "nested", work_dir_link.parent) is None
    assert [entry.name for entry in (tmp_path / "target" / "nested").iterdir()] == ["CACHEDIR.TAG"]


def test_check_work_dir_link_outside_root(work_dir_link: Path, tmp_path: Path) -> None:
    root: Final[Path] = work_dir_link.parent
    target: Final[Path] = tmp_path / "target"
    (target / "keep").write_text("keep")

    assert check_work_dir_link(work_dir_link, root / "sub") is None
    assert [entry.name for entry in target.iterdir()] == ["keep"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions")
def test_ensure_private_dir_keeps_existing_permissions(tmp_path: Path) -> None:
    parent: Final[Path] = tmp_path / "existing"
    parent.mkdir()
    parent.chmod(0o775)
    child: Final[Path] = parent / "private"

    ensure_private_dir(child)
    ensure_private_dir(child)

    assert stat.S_IMODE(parent.stat().st_mode) == 0o775
    assert stat.S_IMODE(child.stat().st_mode) == 0o700


def test_ensure_private_dir_rejects_file(tmp_path: Path) -> None:
    path: Final[Path] = tmp_path / "file"
    path.touch()

    with pytest.raises(FileExistsError):
        ensure_private_dir(path)


@pytest.mark.parametrize(
    ("file", "created"),
    [
        pytest.param(Path("work") / "out" / "result.json", True, id="inside"),
        pytest.param(Path("work") / ".." / "result.json", False, id="dot-dot-outside"),
        pytest.param(Path("result.json"), False, id="outside"),
    ],
)
def test_ensure_private_work_dir_only_for_files_within(tmp_path: Path, file: Path, created: bool) -> None:
    work_dir: Final[Path] = tmp_path / "work"

    ensure_private_work_dir(tmp_path / file, work_dir)

    assert (work_dir.is_dir(), (work_dir / "out").exists()) == (created, False)


def test_ensure_empty_dir_file(tmp_path: Path) -> None:
    dest = tmp_path / "a"
    dest.write_text("")
    ensure_empty_dir(dest)
    assert dest.is_dir()
    assert not list(dest.iterdir())


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
def test_ensure_empty_dir_unlinks_dir_symlink(tmp_path: Path) -> None:
    (target := tmp_path / "target").mkdir()
    (payload := target / "payload").write_text("keep")
    (dest := tmp_path / "dest").mkdir()
    (dest / "link").symlink_to(target, target_is_directory=True)
    ensure_empty_dir(dest)
    assert (list(dest.iterdir()), payload.read_text()) == ([], "keep")


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
def test_ensure_empty_dir_replaces_dir_symlink(tmp_path: Path) -> None:
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_text("keep")
    dest: Final[Path] = tmp_path / "dest"
    dest.symlink_to(outside, target_is_directory=True)

    ensure_empty_dir(dest)

    assert dest.is_dir()
    assert not dest.is_symlink()
    assert (outside / "victim").read_text() == "keep"


@pytest.mark.skipif(sys.platform != "win32", reason="junctions exist only on Windows")
def test_ensure_empty_dir_replaces_junction(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    dest = tmp_path / "dest"
    subprocess.run(
        [os.environ["COMSPEC"], "/c", "mklink", "/J", str(dest), str(target)], check=True, capture_output=True
    )

    ensure_empty_dir(dest)

    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert dest.is_dir()
    assert getattr(dest.lstat(), "st_reparse_tag", None) != getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    assert list(dest.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="junctions exist only on Windows")
def test_ensure_empty_dir_replaces_dangling_junction(tmp_path: Path) -> None:
    dest = tmp_path / "dest"
    target = tmp_path / "missing"
    subprocess.run(
        [os.environ["COMSPEC"], "/c", "mklink", "/J", str(dest), str(target)], check=True, capture_output=True
    )

    ensure_empty_dir(dest)

    assert dest.is_dir()
    assert getattr(dest.lstat(), "st_reparse_tag", None) != getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    assert list(dest.iterdir()) == []
    assert not target.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="dir_fd is unavailable on Windows")
def test_ensure_empty_dir_keeps_swapped_target(tmp_path: Path, mocker: MockerFixture) -> None:
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    (dest / "trigger").write_text("")
    (dest / "victim").write_text("")
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_text("keep")
    original_unlink: Final[_Unlink] = os.unlink

    def unlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        if Path(path).name == "trigger" and not dest.is_symlink():
            dest.rename(tmp_path / "moved")
            dest.symlink_to(outside, target_is_directory=True)
        original_unlink(path, dir_fd=dir_fd)

    mocker.patch("os.unlink", autospec=True, side_effect=unlink)

    ensure_empty_dir(dest)

    assert (outside / "victim").read_text() == "keep"
    assert not (tmp_path / "moved" / "victim").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="dir_fd is unavailable on Windows")
def test_ensure_empty_dir_does_not_retry_through_swapped_link(tmp_path: Path, mocker: MockerFixture) -> None:
    sub: Final[Path] = tmp_path / "dest" / "sub"
    sub.mkdir(parents=True)
    (sub / "victim").write_text("")
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_text("keep")
    original_unlink: Final[_Unlink] = os.unlink

    def unlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        if Path(path).name == "victim" and not sub.is_symlink():
            sub.rename(tmp_path / "moved")
            sub.symlink_to(outside, target_is_directory=True)
            raise IsADirectoryError(errno.EISDIR, "Is a directory", path)
        original_unlink(path, dir_fd=dir_fd)

    mocker.patch("os.unlink", autospec=True, side_effect=unlink)

    ensure_empty_dir(tmp_path / "dest")

    assert (outside / "victim").read_text() == "keep"


@pytest.mark.usefixtures("windows_unlink")
@pytest.mark.parametrize(
    "relative",
    [
        pytest.param("read_only.txt", id="top-level"),
        pytest.param("sub/read_only.txt", id="nested"),
    ],
)
def test_ensure_empty_dir_removes_read_only_file(tmp_path: Path, relative: str) -> None:
    (read_only := tmp_path / "dest" / relative).parent.mkdir(parents=True)
    read_only.write_text("data")
    read_only.chmod(stat.S_IREAD)
    ensure_empty_dir(tmp_path / "dest")
    assert list((tmp_path / "dest").iterdir()) == []


def test_ensure_empty_dir_leaves_locked_nested_file(tmp_path: Path, windows_unlink: set[str]) -> None:
    (sub := tmp_path / "dest" / "sub").mkdir(parents=True)
    (sub / "locked.txt").write_text("data")
    (sub / "other.txt").write_text("data")
    windows_unlink.add("locked.txt")
    ensure_empty_dir(tmp_path / "dest")
    assert [entry.name for entry in sub.iterdir()] == ["locked.txt"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_ensure_empty_dir_leaves_unreadable_nested_dir(tmp_path: Path, unreadable_nested_dir: Path) -> None:
    ensure_empty_dir(tmp_path / "dest")
    assert [entry.name for entry in unreadable_nested_dir.parent.iterdir()] == ["unreadable"]


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
def test_ensure_empty_dir_keeps_locked_symlink_target_mode(tmp_path: Path, windows_unlink: set[str]) -> None:
    (target := tmp_path / "target.txt").write_text("keep")
    target.chmod(stat.S_IREAD)
    (dest := tmp_path / "dest").mkdir()
    (dest / "link").symlink_to(target)
    windows_unlink.add("link")
    with pytest.raises(PermissionError):
        ensure_empty_dir(dest)
    assert stat.S_IMODE(target.stat().st_mode) == stat.S_IREAD


@pytest.mark.parametrize(
    "path_fallback",
    [
        pytest.param(False, marks=pytest.mark.skipif(os.name == "nt", reason="dir_fd is unavailable"), id="descriptor"),
        pytest.param(True, id="path"),
    ],
)
def test_ensure_empty_dir_keeps_except_filename(tmp_path: Path, mocker: MockerFixture, path_fallback: bool) -> None:
    mocker.patch.object(rmtree, "avoids_symlink_attacks", not path_fallback)
    (dest := tmp_path / "dest").mkdir()
    (keep := dest / "file.lock").write_text("keep")
    (dest / "other.txt").write_text("remove")
    (dest / "sub").mkdir()
    (dest / "sub" / "nested.txt").write_text("remove")
    ensure_empty_dir(dest, except_filename="file.lock")
    assert (list(dest.iterdir()), keep.read_text()) == ([keep], "keep")


@pytest.mark.skipif(os.name == "nt", reason="POSIX open flags are unavailable on Windows")
@pytest.mark.parametrize(
    "flag", [pytest.param("O_DIRECTORY", id="directory"), pytest.param("O_NOFOLLOW", id="nofollow")]
)
def test_ensure_empty_dir_uses_path_without_open_flag(tmp_path: Path, mocker: MockerFixture, flag: str) -> None:
    mocker.patch.object(os, flag, None)
    (dest := tmp_path / "dest").mkdir()
    (dest / "remove.txt").write_text("remove")

    ensure_empty_dir(dest)

    assert list(dest.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
def test_ensure_empty_dir_unlinks_file_symlink(tmp_path: Path) -> None:
    (target := tmp_path / "target.txt").write_text("keep")
    (dest := tmp_path / "dest").mkdir()
    (dest / "link").symlink_to(target)
    ensure_empty_dir(dest)
    assert (list(dest.iterdir()), target.read_text()) == ([], "keep")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX link ownership")
@pytest.mark.parametrize(
    ("mode", "entry", "euid_shift", "link_shift"),
    [
        pytest.param(0o1777, "shared/logs", 0, 1, id="foreign-link-in-shared-dir"),
        pytest.param(0o755, "shared/logs", 1, 0, id="link-in-foreign-dir"),
        pytest.param(0o1777, "mine", 0, 1, id="own-link-to-foreign-link"),
    ],
)
def test_ensure_empty_dir_refuses_foreign_link_above(
    tmp_path: Path, mocker: MockerFixture, mode: int, entry: str, euid_shift: int, link_shift: int
) -> None:
    docs: Final[Path] = _shared_link_layout(tmp_path, mocker, mode, euid_shift, link_shift)
    me: Final[int] = docs.stat().st_uid

    with pytest.raises(ForeignLinkError) as exc_info:
        ensure_empty_dir(tmp_path / entry / "docs")

    assert (str(exc_info.value), (docs / "thesis.txt").exists()) == (
        (
            f"{tmp_path / 'shared' / 'logs'} is a link another account can retarget "
            f"(link owner uid {me + link_shift}, directory owner uid {me}, mode {mode:04o})"
        ),
        True,
    )


def _shared_link_layout(tmp_path: Path, mocker: MockerFixture, mode: int, euid_shift: int, link_shift: int) -> Path:
    (shared := tmp_path / "shared").mkdir()
    (docs := tmp_path / "home" / "docs").mkdir(parents=True)
    (docs / "thesis.txt").write_text("keep")
    (link := shared / "logs").symlink_to(Path("..") / "home", target_is_directory=True)
    (tmp_path / "mine").symlink_to(link, target_is_directory=True)
    shared.chmod(mode)
    mocker.patch("os.geteuid", autospec=True, return_value=docs.stat().st_uid + euid_shift)
    original_lstat: Final[Callable[[Path], os.stat_result]] = Path.lstat

    def lstat_as_other_account(path: Path) -> os.stat_result:
        values: Final[list[int | float]] = list(original_lstat(path))
        values[4] += link_shift * (path == link)
        return os.stat_result(values)

    mocker.patch.object(Path, "lstat", autospec=True, side_effect=lstat_as_other_account)
    return docs


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX link ownership")
@pytest.mark.parametrize(
    ("mode", "link_shift"),
    [
        pytest.param(0o1777, 0, id="own-link-in-shared-dir"),
        pytest.param(0o755, 1, id="foreign-link-in-own-private-dir"),
    ],
)
def test_ensure_empty_dir_follows_trusted_link_above(
    tmp_path: Path, mocker: MockerFixture, mode: int, link_shift: int
) -> None:
    docs: Final[Path] = _shared_link_layout(tmp_path, mocker, mode, 0, link_shift)

    ensure_empty_dir(tmp_path / "mine" / "docs")

    assert list(docs.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX link resolution")
def test_ensure_empty_dir_refuses_link_loop(tmp_path: Path) -> None:
    (loop := tmp_path / "loop").symlink_to(loop)

    with pytest.raises(OSError, match=os.strerror(errno.ELOOP)) as exc_info:
        ensure_empty_dir(loop / "docs")

    assert exc_info.value.errno == errno.ELOOP


def test_ensure_gitignore_creates_file(tmp_path: Path) -> None:
    target = tmp_path / "work"
    target.mkdir()
    ensure_gitignore(target)
    gitignore = target / ".gitignore"
    assert gitignore.exists()
    assert gitignore.read_text(encoding="utf-8") == "*\n"


def test_ensure_gitignore_creates_parent_dirs(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b" / "c"
    ensure_gitignore(target)
    gitignore = target / ".gitignore"
    assert gitignore.exists()
    assert gitignore.read_text(encoding="utf-8") == "*\n"


def test_ensure_gitignore_does_not_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "work"
    target.mkdir()
    gitignore = target / ".gitignore"
    gitignore.write_text("custom\n", encoding="utf-8")
    ensure_gitignore(target)
    assert gitignore.read_text(encoding="utf-8") == "custom\n"


def test_ensure_gitignore_idempotent(tmp_path: Path) -> None:
    target = tmp_path / "work"
    target.mkdir()
    ensure_gitignore(target)
    ensure_gitignore(target)
    assert (target / ".gitignore").read_text(encoding="utf-8") == "*\n"


@pytest.fixture
def windows_unlink(mocker: MockerFixture) -> set[str]:
    # Names added to the returned set fail to unlink, like a file another process holds open.
    mocker.patch.object(rmtree, "avoids_symlink_attacks", False)
    locked: Final[set[str]] = set()
    real_unlink: Final[_Unlink] = os.unlink

    # POSIX lets the owner unlink a read-only file while Windows refuses, so emulate Windows at the syscall
    def unlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        if Path(path).name in locked or not os.stat(path, dir_fd=dir_fd, follow_symlinks=False).st_mode & stat.S_IWRITE:
            raise PermissionError(errno.EACCES, "Access is denied", path)
        real_unlink(path, dir_fd=dir_fd)

    mocker.patch("os.unlink", autospec=True, side_effect=unlink)
    # on 3.10 Path.unlink calls the os.unlink captured at import, so route it through the patched one
    mocker.patch.object(Path, "unlink", autospec=True, side_effect=os.unlink)
    return locked


@pytest.fixture
def unreadable_nested_dir(tmp_path: Path) -> Iterator[Path]:
    (unreadable := tmp_path / "dest" / "sub" / "unreadable").mkdir(parents=True)
    unreadable.chmod(0)
    yield unreadable
    unreadable.chmod(stat.S_IRWXU)  # let pytest delete tmp_path
