from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from packaging.version import Version
from virtualenv.info import fs_supports_symlink

from tox.version import version as __version__

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import IO

    from pytest_mock import MockerFixture

    from tox.pytest import ToxProjectCreator


def test_quickstart_ok(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    tox_ini = project.path / "demo" / "tox.ini"
    assert not tox_ini.exists()

    project.run("q", str(tox_ini.parent)).assert_success()

    assert tox_ini.exists()
    found = tox_ini.read_text()

    version = str(Version(__version__.split("+")[0]))
    text = f"""
            [tox]
            env_list =
                py{"".join(str(i) for i in sys.version_info[0:2])}
            minversion = {version}

            [testenv]
            description = run the tests with pytest
            package = wheel
            wheel_build_env = .pkg
            deps =
                pytest>=6
            commands =
                pytest {{tty:--color=yes}} {{posargs}}
        """
    content = dedent(text).lstrip()
    assert found == content


def test_quickstart_refuse(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": ""})
    outcome = project.run("q", str(project.path))
    outcome.assert_failed(code=1)
    assert "tox.ini already exist, refusing to overwrite" in outcome.out


def test_quickstart_refuse_config_created_during_setup(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    project = tox_project({})
    root = project.path / "parent" / "demo"
    tox_ini = root / "tox.ini"
    content = "[tox]\nenv_list = lint\n"
    original_mkdir = Path.mkdir

    def make_directory(path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        original_mkdir(path, mode, parents, exist_ok)
        if path == root:
            tox_ini.write_text(content, encoding="utf-8")

    mocker.patch.object(Path, "mkdir", autospec=True, side_effect=make_directory)
    outcome = project.run("q", str(root))

    outcome.assert_failed(code=1)
    assert "tox.ini already exist, refusing to overwrite" in outcome.out
    assert tox_ini.read_text(encoding="utf-8") == content


@pytest.mark.skipif(not fs_supports_symlink(), reason="creating symlinks needs privileges")
def test_quickstart_refuse_dangling_tox_ini_symlink(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    root = project.path / "demo"
    root.mkdir()
    outside = project.path / "outside.ini"
    (root / "tox.ini").symlink_to(outside)

    outcome = project.run("q", str(root))

    assert (outcome.code, outcome.out.splitlines()[-1], outside.exists()) == (
        1,
        f"{root / 'tox.ini'} is a symbolic link, refusing to overwrite",
        False,
    )


@pytest.mark.skipif(not fs_supports_symlink(), reason="creating symlinks needs privileges")
def test_quickstart_refuse_tox_ini_symlink_loop(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    root = project.path / "demo"
    root.mkdir()
    (root / "tox.ini").symlink_to(root / "tox.ini")

    outcome = project.run("q", str(root))

    assert (outcome.code, outcome.out.splitlines()[-1]) == (
        1,
        f"{root / 'tox.ini'} is a symbolic link, refusing to overwrite",
    )
    assert "Traceback" not in outcome.err, outcome.err


@pytest.mark.parametrize(
    ("name", "content"),
    [
        pytest.param("tox.toml", 'env_list = ["lint"]\n', id="tox-toml"),
        pytest.param("pyproject.toml", '[tool.tox]\nenv_list = ["lint"]\n', id="pyproject-toml"),
        pytest.param("setup.cfg", "[tox:tox]\nenv_list = lint\n", id="setup-cfg"),
    ],
)
def test_quickstart_refuse_other_config(tox_project: ToxProjectCreator, name: str, content: str) -> None:
    project = tox_project({name: content})
    outcome = project.run("q", str(project.path))
    outcome.assert_failed(code=1)
    assert (outcome.out, (project.path / "tox.ini").exists()) == (
        f"{project.path / name} configures tox, refusing to create {project.path / 'tox.ini'}\n",
        False,
    )


@pytest.mark.parametrize(
    ("name", "content", "mode", "source"),
    [
        pytest.param("pyproject.toml", "[tool.tox", 0o644, "TomlPyProject", id="malformed-toml"),
        pytest.param(
            "setup.cfg",
            "[tox:tox]\n",
            0o000,
            "SetupCfg",
            id="unreadable-setup-cfg",
            marks=pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX file permissions"),
        ),
    ],
)
def test_quickstart_refuse_unloadable_config(
    tox_project: ToxProjectCreator, name: str, content: str, mode: int, source: str
) -> None:
    project = tox_project({})
    root = project.path / "demo"
    root.mkdir()
    config = root / name
    config.write_text(content, encoding="utf-8")
    config.chmod(mode)

    try:
        outcome = project.run("q", str(root))
    finally:
        config.chmod(0o644)

    assert (outcome.code, (root / "tox.ini").exists()) == (1, False)
    assert f"{source} failed loading {config}" in outcome.out


def test_quickstart_pyproject_without_tox_config(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"pyproject.toml": '[project]\nname = "demo"\n'})
    project.run("q", str(project.path)).assert_success()
    assert (project.path / "tox.ini").exists()


def test_quickstart_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("q", "-h").assert_success()


def test_quickstart_no_args(tox_project: ToxProjectCreator) -> None:
    tox_project({}).run("q").assert_success()


@pytest.mark.parametrize(
    "make_root",
    [
        pytest.param(lambda root: root.write_text("keep this file", encoding="utf-8"), id="file"),
        pytest.param(
            lambda root: root.symlink_to(root.with_name("missing")),
            id="broken-symlink",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows"),
        ),
    ],
)
def test_quickstart_refuse_root_that_is_not_a_directory(
    tox_project: ToxProjectCreator, make_root: Callable[[Path], object]
) -> None:
    project = tox_project({})
    root = project.path / "occupied"
    make_root(root)

    outcome = project.run("q", str(root))

    assert (outcome.code, outcome.out.splitlines()[-1], "quickstart utility" in outcome.out) == (
        1,
        f"{root} is not a directory, refusing to create {root / 'tox.ini'}",
        False,
    )


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX directory permissions")
@pytest.mark.parametrize(
    ("mode", "destination", "message"),
    [
        pytest.param(0o555, "locked", "could not create {tox_ini}: Permission denied", id="unwritable"),
        pytest.param(0o000, "locked", "could not create {tox_ini}: Permission denied", id="unsearchable"),
        pytest.param(
            0o555,
            "locked/sub/deeper",
            "could not create {tox_ini}: {project}/locked/sub: Permission denied",
            id="unwritable-ancestor",
        ),
    ],
)
def test_quickstart_reports_unusable_root(
    tox_project: ToxProjectCreator, mode: int, destination: str, message: str
) -> None:
    project = tox_project({})
    (project.path / "locked").mkdir()
    (project.path / "locked").chmod(mode)
    root = project.path / destination

    try:
        outcome = project.run("q", str(root))
    finally:
        (project.path / "locked").chmod(0o755)

    assert (outcome.code, outcome.out.splitlines()[-1], "quickstart utility" in outcome.out) == (
        1,
        message.format(tox_ini=root / "tox.ini", project=project.path),
        False,
    )


def test_quickstart_reports_write_failure_without_path(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    project = tox_project({})
    root = project.path / "demo"
    original_open = Path.open

    def open_file(
        path: Path,
        mode: str = "r",
        buffering: int = -1,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> IO[str] | IO[bytes]:
        if path == root / "tox.ini" and mode == "x":
            raise OSError(errno.ENOSPC, "No space left on device")
        return original_open(path, mode, buffering, encoding, errors, newline)

    mocker.patch.object(Path, "open", autospec=True, side_effect=open_file)

    outcome = project.run("q", str(root))

    assert (outcome.code, outcome.out.splitlines()[-1], "quickstart utility" in outcome.out) == (
        1,
        f"could not create {root / 'tox.ini'}: No space left on device",
        False,
    )
