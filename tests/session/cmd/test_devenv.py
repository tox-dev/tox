from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from tox.pytest import ToxProjectCreator


def test_devenv_fail_multiple_target(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": "[tox]\nenv_list=a,b"}).run("d", "-e", "a,b")
    outcome.assert_failed()
    msg = "ROOT: HandledError| exactly one target environment allowed in devenv mode but found a, b\n"
    outcome.assert_out_err(msg, "")


@pytest.mark.slow
@pytest.mark.integration
def test_devenv_ok(  # interface signature
    tox_project: ToxProjectCreator,
    enable_pip_pypi_access: str | None,  # ruff:ignore[unused-function-parameter]  # interface signature
) -> None:
    content = {
        "setup.py": "from setuptools import setup\nsetup(name='demo', version='1.0')",
        "tox.ini": "[tox]\nenv_list = py\n[testenv]\nusedevelop = True",
    }
    project = tox_project(content)
    outcome = project.run("d", "-e", "py")

    outcome.assert_success()
    assert (project.path / "venv").exists()
    assert f"created development environment under {project.path / 'venv'}" in outcome.out


def test_run_after_devenv(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    project.run("d", "-e", "py", "venv").assert_success()

    project.run("r", "-e", "py", "--notest").assert_success()
    assert (project.path / ".tox" / "py" / "pyvenv.cfg").is_file()


def test_devenv_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("d", "-h").assert_success()


def test_devenv_fail_all_target(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": "[tox]\nenv_list=a,b"}).run("d", "-e", "ALL")
    outcome.assert_failed()
    msg = "ROOT: HandledError| exactly one target environment allowed in devenv mode but found ALL\n"
    outcome.assert_out_err(msg, "")


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
def test_devenv_recreate_replaces_link_without_touching_target(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage = wheel",
        "pyproject.toml": '[build-system]\nrequires = []\nbuild-backend = "setuptools.build_meta"',
    })
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    devenv_dir: Final[Path] = project.path / "venv"
    devenv_dir.symlink_to(outside, target_is_directory=True)

    project.run("d", "-r", "-e", "py", "venv").assert_success()

    assert not devenv_dir.is_symlink()
    assert (devenv_dir / "pyvenv.cfg").is_file()
    assert list(outside.iterdir()) == []
