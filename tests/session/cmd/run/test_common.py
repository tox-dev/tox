from __future__ import annotations

import os
import re
import sys
from argparse import ArgumentError, ArgumentParser, Namespace
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

import pytest

from tox.session.cmd.run.common import InstallPackageAction, SkipMissingInterpreterAction

if TYPE_CHECKING:
    from pathlib import Path

    from tox.pytest import ToxProjectCreator


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        pytest.param("config", "config", id="config"),
        pytest.param(None, "true", id="none"),
        pytest.param("true", "true", id="true"),
        pytest.param("false", "false", id="false"),
    ],
)
def test_skip_missing_interpreter_action_ok(values: str | None, expected: str) -> None:
    args_namespace = Namespace()
    SkipMissingInterpreterAction(option_strings=["-i"], dest="into")(ArgumentParser(), args_namespace, values)
    assert args_namespace.into == expected


def test_skip_missing_interpreter_action_nok() -> None:
    argument_parser = ArgumentParser()
    with pytest.raises(ArgumentError, match=r"value must be 'config', 'true', or 'false' \(got 'bad value'\)"):
        SkipMissingInterpreterAction(option_strings=["-i"], dest="into")(argument_parser, Namespace(), "bad value")


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        pytest.param("TOX_SKIP_MISSING_INTERPRETERS", "maybe", id="env-var"),
        pytest.param("TOX_USER_CONFIG_FILE", "{config}", id="user-config"),
    ],
)
def test_skip_missing_interpreters_invalid_default_warns_once(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, variable: str, value: str
) -> None:
    (config := tmp_path / "config.ini").write_text("[tox]\nskip_missing_interpreters = perhaps\n")
    monkeypatch.setenv(variable, value.format(config=config))
    result = tox_project({"tox.ini": "[tox]\nenvlist=py31\nskip_missing_interpreters=true\n"}).run("r")
    assert (result.out.count("is neither 'config' nor a boolean, ignoring it"), "py31: SKIP" in result.out) == (1, True)


@pytest.mark.parametrize(
    ("value", "outcome"),
    [
        pytest.param("config", "SKIP", id="config"),
        pytest.param("true", "SKIP", id="true"),
        pytest.param("1", "SKIP", id="one"),
        pytest.param("False", "FAIL", id="false"),
        pytest.param("", "FAIL", id="empty"),
    ],
)
def test_skip_missing_interpreters_valid_default(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, value: str, outcome: str
) -> None:
    monkeypatch.setenv("TOX_SKIP_MISSING_INTERPRETERS", value)
    result = tox_project({"tox.ini": "[tox]\nenvlist=py31\nskip_missing_interpreters=true\n"}).run("r")
    assert ("ignoring it" in result.out, f"py31: {outcome}" in result.out) == (False, True)


def test_install_pkg_ok(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = tmp_path / "a"
    path.write_text("")
    namespace = Namespace()
    InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, namespace, str(path))
    assert namespace.into == path


def test_install_pkg_file_uri(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = tmp_path / "pkg.whl"
    path.write_text("")
    uri = path.as_uri()
    namespace = Namespace()
    InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, namespace, uri)
    assert namespace.into == path


@pytest.mark.skipif(sys.platform == "win32", reason="posix file uri")
def test_install_pkg_file_uri_percent_encoded_posix(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = tmp_path / "pkg+extra-1.0.whl"
    path.write_text("")
    # Build a file: URI with percent-encoded '+' in the filename
    uri = f"file://{quote(str(path), safe='/')}"
    namespace = Namespace()
    InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, namespace, uri)
    assert namespace.into == path


@pytest.mark.skipif(sys.platform != "win32", reason="windows file uri")
def test_install_pkg_file_uri_percent_encoded_windows(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = tmp_path / "pkg+extra-1.0.whl"
    path.write_text("")
    # Build a file: URI with percent-encoded '+' in the filename
    uri = f"file:///{quote(path.as_posix(), safe=':/')}"
    namespace = Namespace()
    InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, namespace, uri)
    assert namespace.into == path


def test_install_pkg_file_uri_decoded_once(tmp_path: Path) -> None:
    directory: Final[Path] = tmp_path / "feature%2Flogin"
    directory.mkdir()
    path: Final[Path] = directory / "pkg-1.0.whl"
    path.write_text("")
    uri: Final[str] = path.as_uri()
    assert "%252F" in uri
    namespace: Final[Namespace] = Namespace()
    InstallPackageAction(option_strings=["--install-pkg"], dest="into")(ArgumentParser(), namespace, uri)
    assert namespace.into == path


def test_install_pkg_file_uri_does_not_exist(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = tmp_path / "missing.whl"
    uri = path.as_uri()
    with pytest.raises(ArgumentError, match=re.escape(f"{path} does not exist")):
        InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, Namespace(), uri)


def test_install_pkg_does_not_exist(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = str(tmp_path / "a")
    with pytest.raises(ArgumentError, match=re.escape(f"argument --install-pkg: {path} does not exist")):
        InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, Namespace(), path)


def test_install_pkg_not_file(tmp_path: Path) -> None:
    argument_parser = ArgumentParser()
    path = str(tmp_path)
    with pytest.raises(ArgumentError, match=re.escape(f"argument --install-pkg: {path} is not a file")):
        InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, Namespace(), path)


def test_install_pkg_empty() -> None:
    argument_parser = ArgumentParser()
    with pytest.raises(ArgumentError, match=re.escape("argument --install-pkg: cannot be empty")):
        InstallPackageAction(option_strings=["--install-pkg"], dest="into")(argument_parser, Namespace(), "")


def test_empty_report(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": ""}).run("exec", "-qq", "--", "python", "-c", "print('foo')")

    outcome.assert_success()
    outcome.assert_out_err(f"foo{os.linesep}", "")
