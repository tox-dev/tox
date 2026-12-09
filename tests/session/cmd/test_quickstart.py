from __future__ import annotations

import os
import sys
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from packaging.version import Version

from tox.version import version as __version__

if TYPE_CHECKING:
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


def test_quickstart_pyproject_without_tox_config(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"pyproject.toml": '[project]\nname = "demo"\n'})
    project.run("q", str(project.path)).assert_success()
    assert (project.path / "tox.ini").exists()


def test_quickstart_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("q", "-h").assert_success()


def test_quickstart_no_args(tox_project: ToxProjectCreator) -> None:
    tox_project({}).run("q").assert_success()


def test_quickstart_refuse_file_as_root(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"occupied": "keep this file"})
    root = project.path / "occupied"

    outcome = project.run("q", str(root))

    outcome.assert_failed(code=1)
    assert (outcome.out.splitlines()[-1], root.read_text(encoding="utf-8")) == (
        f"{root} is not a directory, refusing to create {root / 'tox.ini'}",
        "keep this file",
    )


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX directory permissions")
def test_quickstart_reports_unwritable_root(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    root = project.path / "locked"
    root.mkdir()
    root.chmod(0o555)

    try:
        outcome = project.run("q", str(root))
    finally:
        root.chmod(0o755)

    outcome.assert_failed(code=-2)
    assert outcome.out.splitlines()[-1] == f"ROOT: HandledError| could not create {root / 'tox.ini'}: Permission denied"
