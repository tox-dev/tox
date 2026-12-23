from __future__ import annotations

import os
import platform
import sys
from configparser import ConfigParser
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from tox.config.loader.str_convert import StrConvert
from tox.config.types import Command

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from pytest_mock import MockerFixture

    from tests.conftest import PatchPrevPy
    from tox.pytest import MonkeyPatch, ToxProject, ToxProjectCreator, ToxRunOutcome


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(
            f"py{sys.version_info[0]}{sys.version_info[1]}",
            marks=pytest.mark.skipif(platform.python_implementation() != "CPython", reason="cpython default env"),
            id="cpython",
        ),
        pytest.param(
            "pypy3",
            marks=pytest.mark.skipif(platform.python_implementation() == "CPython", reason="pypy default env"),
            id="pypy",
        ),
    ],
)
def test_show_config_default_run_env(tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, name: str) -> None:
    project = tox_project({"tox.ini": f"[tox]\nenv_list = {name}\n[testenv:{name}]\ncommands={{posargs}}"})
    result = project.run("c", "-e", name, "--core", "--", "magic")
    state = result.state
    assert state.args == ("c", "-e", name, "--core", "--", "magic")
    outcome = list(state.envs.iter(only_active=False))
    assert outcome == [name]
    monkeypatch.delenv("TERM", raising=False)  # disable conditionally set flag
    parser = ConfigParser(interpolation=None)
    parser.read_string(result.out)
    assert list(parser.sections()) == [f"testenv:{name}", "tox"]


def test_show_config_commands(tox_project: ToxProjectCreator) -> None:
    project = tox_project(
        {
            "tox.ini": """
        [tox]
        env_list = py
        no_package = true
        [testenv]
        commands_pre =
            python -c 'import sys; print("start", sys.executable)'
        commands =
            pip config list
            pip list
        commands_post =
            python -c 'import sys; print("end", sys.executable)'
        """,
        },
    )
    outcome = project.run("c")
    outcome.assert_success()
    env_config = outcome.env_conf("py")
    assert (env_config["commands_pre"], env_config["commands"], env_config["commands_post"]) == (
        [Command(args=["python", "-c", 'import sys; print("start", sys.executable)'])],
        [Command(args=["pip", "config", "list"]), Command(args=["pip", "list"])],
        [Command(args=["python", "-c", 'import sys; print("end", sys.executable)'])],
    )


def test_show_config_commands_exit_code_prefix(tox_project: ToxProjectCreator) -> None:
    ini = "[testenv]\npackage = skip\ncommands =\n    - python -c pass\n    ! python -c fail"
    outcome = tox_project({"tox.ini": ini}).run("c", "-e", "py", "-k", "commands")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ncommands =\n  - python -c pass\n  ! python -c fail\n", "")


def test_show_config_filter_keys(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\nmagic=yes"})
    outcome = project.run("c", "-e", "py", "-k", "no_package", "env_name", "--core")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\nenv_name = py\n\n[tox]\nno_package = False\n", "")


def test_show_config_repeated_keys_and_aliases(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\ndescription = example"})
    outcome = project.run("c", "-e", "py", "-k", "envname", "description", "env_name", "description")
    outcome.assert_success()
    parser = ConfigParser(interpolation=None)
    parser.read_string(outcome.out)
    assert list(parser.items("testenv:py")) == [("env_name", "py"), ("description", "example")]


@pytest.mark.parametrize("config_format", ["ini", "json", "toml"])
def test_show_config_repeated_key_flags(tox_project: ToxProjectCreator, config_format: str) -> None:
    project = tox_project({"tox.ini": "[testenv]\ndescription = example"})
    args = ("c", "-e", "py", "--format", config_format)
    grouped = project.run(*args, "-k", "env_name", "description", "type")
    repeated = project.run(*args, "-k", "env_name", "description", "-k", "type")
    grouped.assert_success()
    repeated.assert_success()
    assert repeated.out == grouped.out


def test_show_config_key_flags_replace_default(tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("TOX_LIST_KEYS_ONLY", "env_name")
    project = tox_project({"tox.ini": "[testenv]\ndescription = example"})
    outcome = project.run("c", "-e", "py", "-k", "description", "-k", "type")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = example\ntype = VirtualEnvRunner\n", "")


def test_show_config_filter_runner_type(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\ndescription = example"})
    outcome = project.run("c", "-e", "py", "-k", "envname", "type", "description", "type", "--core")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\nenv_name = py\ntype = VirtualEnvRunner\ndescription = example\n\n[tox]\n", "")


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"tox.ini": "[tox]\nlabels =\n    grp = a, c\n    two = b\n"}, id="ini"),
        pytest.param({"tox.toml": 'labels = { grp = ["a", "c"], two = ["b"] }\n'}, id="toml"),
    ],
)
def test_show_config_labels_keep_env_list_per_label(tox_project: ToxProjectCreator, files: dict[str, str]) -> None:
    outcome = tox_project(files).run("c", "-e", "py", "--core", "-k", "labels")
    outcome.assert_success()
    parser = ConfigParser(interpolation=None)
    parser.read_string(outcome.out)
    assert parser.get("tox", "labels") == "\ngrp=a, c\ntwo=b"


@pytest.mark.parametrize(
    ("runner", "settings", "pip_version_check"),
    [
        pytest.param("virtualenv", "", "1", id="literal"),
        pytest.param("{env:TEST_TOX_RUNNER:virtualenv}", "", "1", id="fallback"),
        pytest.param(
            "{env:TEST_TOX_RUNNER}",
            'set_env = { TEST_TOX_RUNNER = "virtualenv", PIP_DISABLE_PIP_VERSION_CHECK = "0" }',
            "0",
            id="set_env",
        ),
    ],
)
def test_show_set_env_after_runner_selection(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, runner: str, settings: str, pip_version_check: str
) -> None:
    monkeypatch.delenv("TEST_TOX_RUNNER", raising=False)
    config = f'[env.py]\npackage = "skip"\nrunner = "{runner}"\n{settings}\n'
    outcome = tox_project({"tox.toml": config}).run("c", "-e", "py", "-k", "set_env")
    outcome.assert_success()
    assert {
        f"PIP_DISABLE_PIP_VERSION_CHECK={pip_version_check}",
        "PIP_USER=0",
        f"VIRTUAL_ENV={outcome.env_conf('py')['env_dir']}",
    } <= {line.strip() for line in outcome.out.splitlines()}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("env_name", "[testenv:py]\nenv_name = py\n", id="single"),
        pytest.param("env_name;description", "[testenv:py]\nenv_name = py\ndescription = example\n", id="multiple"),
    ],
)
def test_show_config_filter_keys_env_var(
    tox_project: ToxProjectCreator,
    monkeypatch: MonkeyPatch,
    value: str,
    expected: str,
) -> None:
    monkeypatch.setenv("TOX_LIST_KEYS_ONLY", value)
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": "[testenv]\ndescription=example"}).run("c", "-e", "py")
    outcome.assert_success()
    outcome.assert_out_err(expected, "")


def test_show_config_unused(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": "[testenv]\nok=false\n[testenv:py]\nmagical=yes\nmagic=yes"}).run("c", "-e", "py")
    outcome.assert_success()
    assert "\n# !!! unused: magic, magical\n" in outcome.out


def test_show_config_py_ver_impl_constants(tox_project: ToxProjectCreator) -> None:
    tox_ini = "[testenv]\npackage=skip\ndeps= {py_impl}{py_dot_ver}"
    outcome = tox_project({"tox.ini": tox_ini}).run("c", "-e", "py", "-k", "py_dot_ver", "py_impl", "deps")
    outcome.assert_success()
    py_ver = ".".join(str(i) for i in sys.version_info[0:2])
    impl = sys.implementation.name
    assert outcome.out == f"[testenv:py]\npy_dot_ver = {py_ver}\npy_impl = {impl}\ndeps = {impl}{py_ver}\n"


def test_show_config_exception(tox_project: ToxProjectCreator) -> None:
    project = tox_project(
        {
            "tox.ini": """
        [testenv:a]
        base_python = missing-python
        """,
        },
    )
    outcome = project.run("c", "-e", "a", "-k", "env_site_packages_dir", raise_on_config_fail=False)
    outcome.assert_failed(code=-1)
    assert outcome.out == "[testenv:a]\nenv_site_packages_dir = # Exception: NoInterpreter(['missing-python'])\n"


@pytest.mark.parametrize(
    "format_args",
    [
        pytest.param([], id="ini"),
        pytest.param(["--format", "json"], id="json"),
        pytest.param(["--format", "toml"], id="toml"),
    ],
)
def test_show_config_unicode_decode_error_does_not_expose_input(
    tox_project: ToxProjectCreator, format_args: list[str]
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[tox]\nenv_list = py\nno_package = true"})
    pyvenv_cfg: Final[Path] = project.path / ".tox" / "py" / "pyvenv.cfg"
    pyvenv_cfg.parent.mkdir(parents=True)
    pyvenv_cfg.write_bytes(b"private-config-marker\xff")

    outcome: Final[ToxRunOutcome] = project.run(
        "c", "-e", "py", "-k", "env_python", *format_args, raise_on_config_fail=False
    )

    outcome.assert_failed(code=-1)
    assert "private-config-marker" not in outcome.out + outcome.err
    assert "codec can't decode byte 0xff in position 21: invalid start byte" in outcome.out


def test_show_config_empty_install_command_exception(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv:a]\ninstall_command="})
    outcome = project.run("c", "-e", "a", "-k", "install_command", raise_on_config_fail=False)
    outcome.assert_failed(code=-1)
    txt = (
        "\ninstall_command = # Exception: "
        "HandledError(\"failed to load a.install_command: attempting to parse '' into a command failed\")"
    )
    assert txt in outcome.out


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        pytest.param(
            "tox.toml",
            """
            [env_run_base]
            package = "skip"
            install_command = ["echo", "CUSTOM", "{packages}"]
            commands = [["python", "-c", "pass"]]
            """,
            id="tox.toml",
        ),
        pytest.param(
            "pyproject.toml",
            """
            [tool.tox]
            env_list = ["py"]
            [tool.tox.env_run_base]
            package = "skip"
            install_command = ["echo", "CUSTOM", "{packages}"]
            commands = [["python", "-c", "pass"]]
            """,
            id="pyproject.toml",
        ),
    ],
)
def test_show_config_install_command_toml(tox_project: ToxProjectCreator, filename: str, content: str) -> None:
    project: Final[ToxProject] = tox_project({filename: content})
    outcome: Final[ToxRunOutcome] = project.run("c", "-k", "install_command")
    outcome.assert_success()
    assert "install_command = " in outcome.out
    assert StrConvert.to_command(outcome.out.partition("install_command = ")[2].splitlines()[0]).args == [
        "echo",
        "CUSTOM",
        "{packages}",
    ]


def test_show_config_invalid_python_exit_code(tox_project: ToxProjectCreator) -> None:
    project = tox_project(
        {
            "tox.ini": """
        [testenv:a]
        base_python = py47
        """,
        },
    )
    outcome = project.run("c", "-e", "a", raise_on_config_fail=False)
    outcome.assert_failed(code=-1)
    assert "# Exception:" in outcome.out


def test_show_config_valid_env_exit_code_zero(tox_project: ToxProjectCreator) -> None:
    project = tox_project(
        {
            "tox.ini": """
        [tox]
        no_package = true
        [testenv:a]
        commands = python -c 'pass'
        """,
        },
    )
    project.run("c", "-e", "a").assert_success()


@pytest.mark.parametrize(
    ("stdout_is_atty", "tty_vars"),
    [
        pytest.param(True, ["TERM", "TERMINFO"], id="atty"),
        pytest.param(False, [], id="no-atty"),
    ],
)
@pytest.mark.skipif(sys.platform == "win32", reason="posix default pass env")
def test_pass_env_config_default_posix(
    tox_project: ToxProjectCreator, stdout_is_atty: bool, tty_vars: list[str], mocker: MockerFixture
) -> None:
    mocker.patch("sys.stdout.isatty", autospec=True, return_value=stdout_is_atty)
    pass_env = tox_project({"tox.ini": ""}).run("c", "-e", "py", "-k", "pass_env").env_conf("py")["pass_env"]
    assert pass_env == sorted([
        "CC",
        "CCSHARED",
        "CFLAGS",
        "CPPFLAGS",
        "CURL_CA_BUNDLE",
        "CXX",
        "FORCE_COLOR",
        "HOME",
        "LANG",
        "LANGUAGE",
        "LDFLAGS",
        "LD_LIBRARY_PATH",
        "NETRC",
        "NIX_LD",
        "NIX_LD_LIBRARY_PATH",
        "NO_COLOR",
        "PIP_*",
        "PKG_CONFIG",
        "PKG_CONFIG_PATH",
        "PKG_CONFIG_SYSROOT_DIR",
        "PYTHON_GIL",
        "REQUESTS_CA_BUNDLE",
        "SSH_AGENT_PID",
        "SSH_AUTH_SOCK",
        "SSL_CERT_FILE",
        "TMPDIR",
        "VIRTUALENV_*",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        *tty_vars,
    ])


@pytest.mark.parametrize(
    ("stdout_is_atty", "tty_vars"),
    [
        pytest.param(True, ["TERM", "TERMINFO"], id="atty"),
        pytest.param(False, [], id="no-atty"),
    ],
)
@pytest.mark.skipif(sys.platform != "win32", reason="windows default pass env")
def test_pass_env_config_default_windows(
    tox_project: ToxProjectCreator, stdout_is_atty: bool, tty_vars: list[str], mocker: MockerFixture
) -> None:
    mocker.patch("sys.stdout.isatty", autospec=True, return_value=stdout_is_atty)
    pass_env = tox_project({"tox.ini": ""}).run("c", "-e", "py", "-k", "pass_env").env_conf("py")["pass_env"]
    assert pass_env == sorted([
        "APPDATA",
        "CC",
        "CCSHARED",
        "CFLAGS",
        "COMSPEC",
        "CPPFLAGS",
        "CURL_CA_BUNDLE",
        "CXX",
        "FORCE_COLOR",
        "HOME",
        "LANG",
        "LANGUAGE",
        "LDFLAGS",
        "LD_LIBRARY_PATH",
        "LOCALAPPDATA",
        "MSYSTEM",
        "NETRC",
        "NO_COLOR",
        "NUMBER_OF_PROCESSORS",
        "PATHEXT",
        "PIP_*",
        "PKG_CONFIG",
        "PKG_CONFIG_PATH",
        "PKG_CONFIG_SYSROOT_DIR",
        "PROCESSOR_ARCHITECTURE",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(x86)",
        "PYTHON_GIL",
        "REQUESTS_CA_BUNDLE",
        "SSL_CERT_FILE",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "VIRTUALENV_*",
        "WINDIR",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        *tty_vars,
    ])


def test_show_config_pkg_env_once(
    tox_project: ToxProjectCreator,
    patch_prev_py: PatchPrevPy,
) -> None:
    prev_ver, impl, _ = patch_prev_py(True)
    ini = f"[tox]\nenv_list=py{prev_ver},py\n[testenv]\npackage=wheel"
    result = tox_project({"tox.ini": ini, "pyproject.toml": ""}).run("c", "-e", "ALL", raise_on_config_fail=False)
    parser = ConfigParser(interpolation=None)
    parser.read_string(result.out)
    sections = set(parser.sections())
    assert sections == {"testenv:.pkg", f"testenv:.pkg-{impl}{prev_ver}", f"testenv:py{prev_ver}", "testenv:py", "tox"}


def test_show_config_pkg_env_skip(
    tox_project: ToxProjectCreator,
    patch_prev_py: PatchPrevPy,
) -> None:
    prev_ver, _impl, _ = patch_prev_py(False)
    ini = f"[tox]\nenv_list=py{prev_ver},py\n[testenv]\npackage=wheel"
    result = tox_project({"tox.ini": ini, "pyproject.toml": ""}).run("c", "-e", "ALL", raise_on_config_fail=False)
    parser = ConfigParser(interpolation=None)
    parser.read_string(result.out)
    sections = set(parser.sections())
    assert sections == {"testenv:.pkg", "tox", "testenv:py", f"testenv:py{prev_ver}"}


def test_show_config_select_only(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[tox]\nenv_list=\n a\n b", "pyproject.toml": ""}).run("c", "-e", ".pkg,b,.pkg")
    result.assert_success()
    parser = ConfigParser(interpolation=None)
    parser.read_string(result.out)
    sections = list(parser.sections())
    assert sections == ["testenv:.pkg", "testenv:b"]


def test_show_config_alias(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": ""}).run("c", "-e", "py", "-k", "setenv")
    outcome.assert_success()
    assert "set_env =" in outcome.out


def test_show_config_description_normalize(tox_project: ToxProjectCreator) -> None:
    tox_ini = "[testenv]\ndescription = A   magical\t pipe\n  of\tthis"
    outcome = tox_project({"tox.ini": tox_ini}).run("c", "-e", "py", "-k", "description")
    outcome.assert_success()
    assert outcome.out == "[testenv:py]\ndescription = A magical pipe of this\n"


def test_show_config_ini_comment_path(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    prj_path = tmp_path / "#magic"
    prj_path.mkdir()
    ini = """
    [testenv]
    package = skip
    set_env =
        A=1 # comment
        # more comment
    commands = {envpython} -c 'import os; print(os.linesep.join(f"{k}={v}" for k, v in os.environ.items()))'
    [testenv:py]
    set_env =
        {[testenv]set_env}
        B = {tox_root} # just some comment
    """
    result = tox_project({"tox.ini": dedent(ini)}, prj_path=prj_path).run("r", "-e", "py")
    result.assert_success()
    a_line = next(i for i in result.out.splitlines() if i.startswith("A="))  # pragma: no branch  # not found raises
    assert a_line == "A=1"
    b_line = next(i for i in result.out.splitlines() if i.startswith("B="))  # pragma: no branch  # not found raises
    assert b_line == f"B={prj_path}"


@pytest.mark.parametrize(
    ("key", "reference", "suffix"),
    [
        pytest.param("change_dir", "{tox_root}/docs", "docs", id="command-directory"),
        pytest.param("env_dir", "{work_dir}/dev", ".tox/dev", id="environment-directory"),
    ],
)
def test_show_config_ini_reference_path_with_hash(
    tox_project: ToxProjectCreator, tmp_path: Path, key: str, reference: str, suffix: str
) -> None:
    root: Final[Path] = tmp_path / "a#magic"
    root.mkdir()
    outcome: Final[ToxRunOutcome] = tox_project(
        {"tox.ini": f"[tox]\nno_package = true\n[testenv]\n{key} = {reference}\n"}, prj_path=root
    ).run("c", "-e", "py")
    outcome.assert_success()
    assert outcome.env_conf("py")[key] == root / suffix


def test_show_config_ini_reference_env_file_with_hash(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    root: Final[Path] = tmp_path / "a#magic"
    root.mkdir()
    outcome: Final[ToxRunOutcome] = tox_project(
        {
            "tox.ini": "[tox]\nno_package = true\n[testenv]\nset_env = file|{tox_root}/a.env\n",
            "a.env": "A=1",
        },
        prj_path=root,
    ).run("c", "-e", "py")
    outcome.assert_success()
    assert outcome.env_conf("py")["set_env"].load("A") == "1"


@pytest.mark.parametrize(
    "root_name",
    [
        pytest.param("a#magic", id="hash"),
        pytest.param(
            "a #magic",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="requirement paths with spaces fail on Windows"),
            id="space-before-hash",
        ),
    ],
)
def test_show_config_ini_reference_req_file_with_hash(
    tox_project: ToxProjectCreator, tmp_path: Path, root_name: str
) -> None:
    root: Final[Path] = tmp_path / root_name
    root.mkdir()
    outcome: Final[ToxRunOutcome] = tox_project(
        {
            "tox.ini": "[tox]\nno_package = true\n[testenv]\ndeps = -r{tox_root}/req.txt\n",
            "req.txt": "demo==1",
        },
        prj_path=root,
    ).run("c", "-e", "py")
    outcome.assert_success()
    assert outcome.env_conf("py")["deps"].as_root_args == ["-r", f"{root}/req.txt"]


def test_show_config_cli_flag(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "", "pyproject.toml": ""})
    result = project.run("c", "-e", "py,.pkg", "-k", "package", "recreate", "--develop", "-r", "--no-recreate-pkg")
    expected = "[testenv:py]\npackage = editable\nrecreate = True\n\n[testenv:.pkg]\nrecreate = False\n"
    assert result.out == expected


def test_show_config_timeout_default(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npakcage=skip"})
    result = project.run("c", "-e", "py", "-k", "suicide_timeout", "interrupt_timeout", "terminate_timeout")
    expected = "[testenv:py]\nsuicide_timeout = 0.0\ninterrupt_timeout = 0.3\nterminate_timeout = 0.2\n"
    assert result.out == expected


def test_show_config_timeout_custom(tox_project: ToxProjectCreator) -> None:
    ini = "[testenv]\npakcage=skip\nsuicide_timeout = 1\ninterrupt_timeout = 2.222\nterminate_timeout = 3.0\n"
    project = tox_project({"tox.ini": ini})
    result = project.run("c", "-e", "py", "-k", "suicide_timeout", "interrupt_timeout", "terminate_timeout")
    expected = "[testenv:py]\nsuicide_timeout = 1.0\ninterrupt_timeout = 2.222\nterminate_timeout = 3.0\n"
    assert result.out == expected


def test_show_config_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("c", "-h").assert_success()


def test_show_config_core_host_python(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": ""}).run("c", "--core", "-e", "py", "-k", "host_python")
    outcome.assert_success()
    assert f"host_python = {sys.executable}" in outcome.out


def test_show_config_matching_env_section(tox_project: ToxProjectCreator) -> None:
    ini = """
    [a]
    [testenv:a]
    deps = c>=1
    [testenv:b]
    deps = {[testenv:a]deps}"""
    outcome = tox_project({"tox.ini": ini}).run("c", "-e", "a,b", "-k", "deps")
    outcome.assert_success()
    assert outcome.out.count("c>=1") == 2, outcome.out


def test_package_env_inherits_from_pkgenv(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    project = tox_project({"tox.ini": "[pkgenv]\npass_env = A, AA\ndeps=C\n D"})
    outcome = project.run(
        "c",
        "--root",
        str(demo_pkg_inline),
        "--workdir",
        str(project.path / ".tox"),
        "-k",
        "deps",
        "pass_env",
        "-e",
        "py,.pkg",
    )
    outcome.assert_success()
    exp = """
    [testenv:.pkg]
    deps =
      C
      D
    pass_env =
      A
      AA
    """
    exp = dedent(exp)
    assert exp in outcome.out


def test_cross_section_envpython_resolves_to_calling_env(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.ini": dedent("""\
            [testenv:a]
            package = skip
            commands = {envpython} -m black .

            [testenv:b]
            package = skip
            commands = {[testenv:a]commands}
        """),
    })
    outcome = project.run("c", "-e", "a,b", "-k", "commands")
    outcome.assert_success()
    lines = outcome.out.splitlines()
    a_cmd = next(line for line in lines if line.startswith("commands") and lines.index(line) < lines.index(""))
    b_cmd = [line for line in lines if line.startswith("commands")][-1]
    sep = os.sep
    assert f".tox{sep}a{sep}" in a_cmd
    assert f".tox{sep}b{sep}" in b_cmd
    assert f".tox{sep}a{sep}" not in b_cmd


def test_factor_conditional_falls_back_to_default(tox_project: ToxProjectCreator) -> None:
    py_ver = f"{sys.version_info[0]}.{sys.version_info[1]}"
    ini = f"""\
    [tox]
    env_list=py{py_ver}-a,py{py_ver}-b
    no_package=true
    [testenv]
    base_python =
        a: python{py_ver}
    """
    outcome = tox_project({"tox.ini": ini}).run("c", "-e", f"py{py_ver}-a,py{py_ver}-b", "-k", "base_python")
    outcome.assert_success()
    parser = ConfigParser(interpolation=None)
    parser.read_string(outcome.out)
    assert parser.get(f"testenv:py{py_ver}-a", "base_python") == f"python{py_ver}"
    assert parser.get(f"testenv:py{py_ver}-b", "base_python") == f"py{py_ver}"


def test_cross_section_factor_conditional_resolves_to_empty(tox_project: ToxProjectCreator) -> None:
    # Cross-section substitution resolves to empty when no factors match.
    #
    # Regression test for gh-3809: {[section]key} where key contains factor-conditional values should resolve to empty
    # string when no factors match, not remain unresolved.
    ini = """
    [tox]
    env_list=py39{,-keyfs_sqlite,-hash_hl}
    no_package=true
    [devpisettings]
    storagebackend=
        keyfs_sqlite: --backend-sqlite
    [testenv]
    commands=echo {[devpisettings]storagebackend}
    allowlist_externals = echo
    """
    outcome = tox_project({"tox.ini": ini}).run("c", "-e", "py39,py39-keyfs_sqlite", "-k", "commands")
    outcome.assert_success()
    parser = ConfigParser(interpolation=None)
    parser.read_string(outcome.out)
    assert parser.get("testenv:py39", "commands") == "echo"
    assert parser.get("testenv:py39-keyfs_sqlite", "commands") == "echo --backend-sqlite"


def test_core_on_platform(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[tox]\nno_package = true"}).run("c", "-e", "py", "--core", "-k", "on_platform")
    result.assert_success()
    assert result.out == f"[testenv:py]\n\n[tox]\non_platform = {sys.platform}\n"


def test_show_config_ini_output_file(tox_project: ToxProjectCreator) -> None:
    # The default format honors -o like the json and toml formats do.
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})

    outcome = project.run("c", "-e", "py", "-k", "env_name", "-o", "out.txt")

    outcome.assert_success()
    assert (project.path / "out.txt").read_text() == "[testenv:py]\nenv_name = py\n"
    assert not outcome.out


@pytest.mark.parametrize(
    ("config_format", "expected"),
    [
        pytest.param("ini", "[testenv:py]\nenv_name = py\n", id="ini"),
        pytest.param("json", '{\n  "env": {\n    "py": {\n      "env_name": "py"\n    }\n  }\n}\n', id="json"),
    ],
)
def test_show_config_output_file_creates_missing_parent_dir(
    tox_project: ToxProjectCreator, config_format: str, expected: str
) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})
    out = project.path / "reports" / "nested" / "out.txt"
    project.run("c", "-e", "py", "-k", "env_name", "--format", config_format, "-o", str(out)).assert_success()
    assert out.read_text() == expected


@pytest.mark.parametrize("config_format", ["ini", "json", "toml"])
def test_show_config_output_file_is_a_directory(tox_project: ToxProjectCreator, config_format: str) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})
    out = project.path / "out"
    out.mkdir()

    outcome = project.run("c", "-e", "py", "-k", "env_name", "--format", config_format, "-o", str(out))

    outcome.assert_failed(code=-2)
    assert f"HandledError| could not write the configuration to {out}:" in outcome.out


def test_show_config_output_file_parent_is_a_file(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})
    blocker = project.path / "blocker"
    blocker.touch()
    out = blocker / "out.txt"

    outcome = project.run("c", "-e", "py", "-k", "env_name", "-o", str(out))

    outcome.assert_failed(code=-2)
    assert f"HandledError| could not write the configuration to {out}:" in outcome.out


@pytest.mark.parametrize("referenced_env", [".other", ".pkg"])
def test_pkg_env_referenced_before_registration_uses_pkg_base(
    tox_project: ToxProjectCreator, referenced_env: str
) -> None:
    project = tox_project({"tox.toml": f'env_list = ["py-{{[env.{referenced_env}]x:unit}}"]', "pyproject.toml": ""})
    outcome = project.run("config", "-e", "py-unit,.pkg", "-k", "base")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py-unit]\nbase = env_run_base\n\n[testenv:.pkg]\nbase = env_pkg_base\n", "")


@pytest.mark.parametrize(
    ("fmt", "assignment"),
    [
        pytest.param("ini", "2ND_TOKEN=************", id="ini"),
        pytest.param("json", '"2ND_TOKEN": "************"', id="json"),
        pytest.param("toml", '2ND_TOKEN = "************"', id="toml"),
    ],
)
def test_secret_values_masked(tox_project: ToxProjectCreator, fmt: str, assignment: str) -> None:
    project = tox_project({
        "tox.toml": """
        [env_run_base]
        package = "skip"
        deps = ["https://demo:sample@example.org/pkg.tar.gz"]
        set_env.2ND_TOKEN = "first\\nsecond"
        set_env.INDEX_URL = "https://demo:sample@example.org/simple"
        """,
    })
    outcome = project.run("config", "-e", "py", "-k", "deps", "set_env", "--format", fmt)
    outcome.assert_success()
    assert assignment in outcome.out
    assert "https://***********@example.org/pkg.tar.gz" in outcome.out
    assert "https://***********@example.org/simple" in outcome.out
    assert "sample" not in outcome.out


@pytest.mark.parametrize("fmt", ["ini", "json", "toml"])
def test_mask_command_arguments(tox_project: ToxProjectCreator, fmt: str) -> None:
    project = tox_project({
        "tox.toml": """
        [env_run_base]
        package = "skip"
        commands = [
            ["python", "-m", "pytest", "tests/api", "--cov=myapp", "-q"],
            ["-", "demo", "--token=two words", "--dry-run"],
        ]
        """,
    })
    outcome = project.run("config", "-e", "py", "-k", "commands", "--format", fmt)
    outcome.assert_success()
    assert "python -m pytest tests/api --cov=myapp -q" in outcome.out
    assert "- demo " in outcome.out
    assert "--token=*********" in outcome.out
    assert " --dry-run" in outcome.out
    assert "two words" not in outcome.out
