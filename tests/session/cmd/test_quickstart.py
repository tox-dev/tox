from __future__ import annotations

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


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_quickstart_refuse_dangling_tox_ini_symlink(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    root = project.path / "demo"
    root.mkdir()
    outside = project.path / "outside.ini"
    (root / "tox.ini").symlink_to(outside)

    outcome = project.run("q", str(root))

    assert (outcome.code, outcome.out.splitlines()[-1], outside.exists()) == (
        1,
        f"{root / 'tox.ini'} already exist, refusing to overwrite",
        False,
    )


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
