from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from tox.config.source.legacy_toml import LegacyToml

if TYPE_CHECKING:
    from pathlib import Path

    from tox.pytest import ToxProjectCreator


def test_conf_in_legacy_toml(tox_project: ToxProjectCreator) -> None:

    outcome = tox_project({"pyproject.toml": '[tool.tox]\nlegacy_tox_ini="""[tox]\nenv_list=\n a\n b\n"""'}).run("l")
    outcome.assert_success()
    assert outcome.out == "default environments:\na -> [no description]\nb -> [no description]\n"


def test_conf_in_legacy_toml_with_utf8_bom_in_embedded_ini(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"pyproject.toml": '[tool.tox]\nlegacy_tox_ini="\\ufeff[tox]\\nenv_list=\\n a\\n b\\n"'})

    outcome = project.run("l")
    outcome.assert_success()
    assert outcome.out == "default environments:\na -> [no description]\nb -> [no description]\n"


def test_conf_in_legacy_toml_with_utf8_bom(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"pyproject.toml": '[tool.tox]\nlegacy_tox_ini="""[tox]\nenv_list=\n a\n b\n"""'})
    pyproject = project.path / "pyproject.toml"
    pyproject.write_bytes(b"\xef\xbb\xbf" + pyproject.read_bytes())

    outcome = project.run("l")
    outcome.assert_success()
    assert outcome.out == "default environments:\na -> [no description]\nb -> [no description]\n"


@pytest.mark.parametrize(
    ("toml_body", "type_name"),
    [
        pytest.param("[tool.tox.legacy_tox_ini]\nenv_list = ['a']\n", "dict", id="table"),
        pytest.param('[tool.tox]\nlegacy_tox_ini = ["[tox]"]\n', "list", id="list"),
        pytest.param("[tool.tox]\nlegacy_tox_ini = 123\n", "int", id="int"),
        pytest.param("[tool.tox]\nlegacy_tox_ini = true\n", "bool", id="bool"),
    ],
)
def test_conf_in_legacy_toml_non_string(tox_project: ToxProjectCreator, toml_body: str, type_name: str) -> None:
    outcome = tox_project({"pyproject.toml": toml_body}).run("l")
    outcome.assert_failed(code=-2)
    assert "LegacyToml failed loading" in outcome.out
    assert f"`tool.tox.legacy_tox_ini` must be a string, got {type_name}" in outcome.out


def test_conf_in_legacy_toml_non_string_explicit_config(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"pyproject.toml": "[tool.tox.legacy_tox_ini]\nenv_list = ['a']\n"})
    outcome = project.run("l", "-c", str(project.path / "pyproject.toml"))
    outcome.assert_failed(code=-2)
    assert "`tool.tox.legacy_tox_ini` must be a string, got dict" in outcome.out


def test_legacy_toml_non_string_raises_value_error(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.tox]\nlegacy_tox_ini = 123\n", encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape("`tool.tox.legacy_tox_ini` must be a string, got int")):
        LegacyToml(pyproject)
