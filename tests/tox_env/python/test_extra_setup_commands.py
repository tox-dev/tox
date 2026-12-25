from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tox.pytest import ToxProjectCreator


@pytest.mark.parametrize(
    ("run_args", "main_command_runs"),
    [
        pytest.param(["--notest"], False, id="notest"),
        pytest.param([], True, id="full-run"),
    ],
)
def test_extra_setup_commands_runs(
    tox_project: ToxProjectCreator, run_args: list[str], main_command_runs: bool
) -> None:
    ini = """
        [testenv]
        package = skip
        deps = pip
        extra_setup_commands = python -c 'print("extra setup")'
        commands = python -c 'print("main command")'
    """
    result = tox_project({"tox.ini": ini}).run("r", *run_args)
    result.assert_success()
    assert "extra setup" in result.out
    assert ("main command" in result.out) is main_command_runs


def test_extra_setup_commands_with_package_skip(tox_project: ToxProjectCreator) -> None:
    ini = """
        [testenv]
        package = skip
        extra_setup_commands = python -c 'import sys; sys.exit(0)'
    """
    tox_project({"tox.ini": ini}).run("r", "--notest").assert_success()


def test_extra_setup_commands_with_package_install(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\nextra_setup_commands = python -c 'print(\"after package install\")'"})
    result = proj.run("r", "--notest")
    result.assert_success()
    assert "after package install" in result.out


def test_extra_setup_commands_failure_stops_execution(tox_project: ToxProjectCreator) -> None:
    ini = """
        [testenv]
        package = skip
        extra_setup_commands = python -c 'import sys; sys.exit(1)'
        commands = python -c 'print("should not run")'
    """
    result = tox_project({"tox.ini": ini}).run("r", "--notest")
    result.assert_failed()
    assert "extra_setup_commands failed" in result.out


def test_extra_setup_commands_failure_with_ignore_errors(tox_project: ToxProjectCreator) -> None:
    ini = """
        [testenv]
        package = skip
        ignore_errors = true
        extra_setup_commands = python -c 'import sys; sys.exit(1)'
        commands = python -c 'print("main command")'
    """
    result = tox_project({"tox.ini": ini}).run("r")
    result.assert_success()
    assert "main command" in result.out


def test_extra_setup_commands_multiple_commands(tox_project: ToxProjectCreator) -> None:
    ini = """
        [testenv]
        package = skip
        extra_setup_commands =
            python -c 'print("cmd1")'
            python -c 'print("cmd2")'
            python -c 'print("cmd3")'
    """
    result = tox_project({"tox.ini": ini}).run("r", "--notest")
    result.assert_success()
    assert "cmd1" in result.out
    assert "cmd2" in result.out
    assert "cmd3" in result.out


def test_extra_setup_commands_empty_default(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": "[testenv]\npackage = skip"}).run("r", "--notest").assert_success()


def test_extra_setup_commands_execution_order(tox_project: ToxProjectCreator) -> None:
    ini = """
        [testenv]
        package = skip
        deps = pip
        extra_setup_commands = python -c 'print("EXTRA_SETUP")'
        commands_pre = python -c 'print("COMMANDS_PRE")'
        commands = python -c 'print("COMMANDS")'
        commands_post = python -c 'print("COMMANDS_POST")'
    """
    result = tox_project({"tox.ini": ini}).run("r")
    result.assert_success()

    assert "EXTRA_SETUP" in result.out
    assert "COMMANDS_PRE" in result.out
    assert "COMMANDS" in result.out
    assert "COMMANDS_POST" in result.out

    lines = result.out.split("\n")
    extra_setup_idx = next(i for i, line in enumerate(lines) if "EXTRA_SETUP" in line)
    commands_pre_idx = next(i for i, line in enumerate(lines) if "COMMANDS_PRE" in line)
    commands_idx = next(
        i
        for i, line in enumerate(lines)
        if "COMMANDS" in line and "COMMANDS_PRE" not in line and "COMMANDS_POST" not in line
    )
    commands_post_idx = next(i for i, line in enumerate(lines) if "COMMANDS_POST" in line)

    assert extra_setup_idx < commands_pre_idx < commands_idx < commands_post_idx


@pytest.mark.parametrize("run_args", [pytest.param(["--notest"], id="notest"), pytest.param([], id="full-run")])
@pytest.mark.parametrize(
    "directory",
    [pytest.param("blocker", id="file"), pytest.param("blocker/sub", id="parent-is-file")],
)
def test_extra_setup_commands_change_dir_blocked_by_file(
    tox_project: ToxProjectCreator, directory: str, run_args: list[str]
) -> None:
    ini = f"""
        [tox]
        env_list = a, b
        [testenv]
        package = skip
        extra_setup_commands = python -c 'print("extra setup in {{env_name}}")'
        [testenv:a]
        change_dir = {{tox_root}}/{directory}
    """
    project = tox_project({"tox.ini": ini, "blocker": ""})

    result = project.run("r", *run_args)

    result.assert_failed(code=1)
    assert "internal error" not in result.out + result.err
    assert "Traceback" not in result.out + result.err
    path = project.path / directory
    with pytest.raises(OSError, match="blocker") as error:
        path.mkdir(parents=True, exist_ok=True)
    assert result.out.count(f"a: cannot create change_dir {path}: {error.value.strerror}") == 1
    assert "extra setup in a" not in result.out
    assert "extra setup in b" in result.out
    assert "b: OK" in result.out
