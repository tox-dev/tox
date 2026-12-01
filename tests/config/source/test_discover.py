from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Final

import pytest

from tox.config.source.discover import discover_source
from tox.report import HandledError

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from tox.pytest import ToxProjectCreator


# Root ignores the permission bits, and Windows does not model them this way,
# so the file stays readable and there is nothing to assert.
_UNREADABLE_FILES_POSSIBLE: Final[pytest.MarkDecorator] = pytest.mark.skipif(
    sys.platform == "win32" or os.getuid() == 0,
    reason="cannot make a file unreadable as root or on Windows",
)


def test_no_src_cwd(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    outcome = project.run("l")
    outcome.assert_success()
    assert outcome.out == out_no_src(project.path)
    assert outcome.state.conf.src_path == (project.path / "tox.ini")


def out_no_src(path: Path) -> str:
    return (
        f"ROOT: No loadable tox.ini or setup.cfg or pyproject.toml or tox.toml found, assuming empty tox.ini at {path}"
        f"\ndefault environments:\npy -> [no description]\n"
    )


def test_no_src_has_py_project_toml_above(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("")
    outcome = tox_project({}).run("l")
    outcome.assert_success()
    assert outcome.out == out_no_src(tmp_path)
    assert outcome.state.conf.src_path == (tmp_path / "tox.ini")


def test_no_src_root_dir(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outcome = tox_project({}).run("l", "--root", str(root))
    outcome.assert_success()
    assert outcome.out == out_no_src(root)
    assert outcome.state.conf.src_path == (root / "tox.ini")


def test_bad_src_content(tox_project: ToxProjectCreator, tmp_path: Path) -> None:

    outcome = tox_project({}).run("l", "-c", str(tmp_path / "setup.cfg"))
    outcome.assert_failed()
    assert outcome.out == f"ROOT: HandledError| config file {tmp_path / 'setup.cfg'} does not exist\n"


@pytest.mark.parametrize(
    "content",
    [
        pytest.param('env_list = ["a"]\n[env.a]\ndescription = "from the renamed file"\n', id="tox-toml"),
        pytest.param(
            '[tool.tox]\nenv_list = ["a"]\n[tool.tox.env.a]\ndescription = "from the renamed file"\n',
            id="pyproject-toml",
        ),
        pytest.param(
            '[tool.tox]\nlegacy_tox_ini = """\n[testenv:a]\ndescription = from the renamed file\n"""\n',
            id="legacy-pyproject-toml",
        ),
    ],
)
def test_renamed_toml(tox_project: ToxProjectCreator, content: str) -> None:
    project = tox_project({"tox-local.toml": content})
    outcome = project.run("c", "-e", "a", "-k", "description", "-c", str(project.path / "tox-local.toml"))
    outcome.assert_success()
    assert "description = from the renamed file" in outcome.out
    assert outcome.state.conf.src_path == project.path / "tox-local.toml"


def test_renamed_tox_toml_invalid(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox-local.toml": "env_list = [\n"})
    outcome = project.run("l", "-c", str(project.path / "tox-local.toml"))
    outcome.assert_failed()
    assert f"TomlPyProject failed loading {project.path / 'tox-local.toml'}" in outcome.out


@pytest.fixture
def unreadable_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    config = tmp_path / "tox.ini"
    config.write_text("[tox]\nenv_list = py\n")
    config.chmod(0o000)
    monkeypatch.chdir(tmp_path)
    yield config
    config.chmod(0o644)


@_UNREADABLE_FILES_POSSIBLE
def test_unreadable_config_raises_handled_error_explicit_path(unreadable_config: Path) -> None:
    """Reading the file raises an OSError subclass, not ValueError.

    Without handling it, discovery lets PermissionError escape and the CLI prints a traceback instead of the one-line
    error used for malformed files.

    This exercises discover_source directly: the tox_project fixture converts exceptions on its own, so it cannot tell
    the two cases apart.

    """
    with pytest.raises(HandledError, match="failed loading"):
        discover_source(unreadable_config, None)


@_UNREADABLE_FILES_POSSIBLE
@pytest.mark.usefixtures("unreadable_config")
def test_unreadable_config_raises_handled_error_discovered() -> None:
    with pytest.raises(HandledError, match="failed loading"):
        discover_source(None, None)


def test_malformed_config_does_not_prevent_help(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.toml": "deps =\n    mypy\n"}).run("--help")
    outcome.assert_success()
    assert "usage: tox" in outcome.out


def test_malformed_toml_in_dir_reports_error(tox_project: ToxProjectCreator) -> None:
    # Config discovery in a directory should report TOML parse errors instead of silently ignoring them.
    project = tox_project({})
    # Write a pyproject.toml with an invalid TOML escape sequence (unescaped backslash)
    (project.path / "pyproject.toml").write_text('[tool.tox]\ntest = "c:\\path"\n', encoding="utf-8")
    outcome = project.run("l", "-c", str(project.path))
    outcome.assert_failed()
    assert "failed loading" in outcome.out


def test_malformed_ini_in_dir_reports_error(tox_project: ToxProjectCreator) -> None:
    # Config discovery in a directory should report ini parse errors instead of raising a traceback.
    project = tox_project({})
    # Write a tox.ini with an unterminated section header
    (project.path / "tox.ini").write_text("[tox\nenv_list = a\n", encoding="utf-8")
    outcome = project.run("l", "-c", str(project.path))
    outcome.assert_failed()
    assert "failed loading" in outcome.out
    assert "File contains no section headers" in outcome.out


@pytest.mark.parametrize(
    ("core_value", "message"),
    [
        pytest.param("min_version = notaversion", "min_version: Invalid version", id="min_version"),
        pytest.param("requires = ===bad!!!", "requires: Expected package name", id="requires"),
        pytest.param("env_list = {py39,py310", "env_list: {py39", id="env_list"),
    ],
)
def test_bad_ini_core_value_reports_error(tox_project: ToxProjectCreator, core_value: str, message: str) -> None:
    # A bad value in the ini core section should be a handled error rather than an unhandled traceback.
    outcome = tox_project({"tox.ini": f"[tox]\n{core_value}\n"}).run("l")
    outcome.assert_failed()
    assert "failed to load core." in outcome.out
    assert message in outcome.out


def test_toml_native_preferred_over_legacy_tox_ini(tox_project: ToxProjectCreator) -> None:
    # When pyproject.toml has both legacy_tox_ini and native TOML config, native TOML should win.
    pyproject = """\
[tool.tox]
legacy_tox_ini = \"\"\"
[tox]
min_version = 4.21
[testenv]
commands = python -c "print('legacy')"
\"\"\"
env_list = ["native"]

[tool.tox.env_run_base]
package = "skip"
commands = [["python", "-c", "print('native')"]]
"""
    outcome = tox_project({"pyproject.toml": pyproject}).run("l")
    outcome.assert_success()
    assert "native" in outcome.out
    assert "legacy" not in outcome.out
