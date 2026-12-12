from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Final

import pytest

from tox.execute.request import ExecuteRequest, StdinSource

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockType

    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome


@pytest.mark.parametrize(
    "trail",
    [
        pytest.param([], id="no_posargs"),
        pytest.param(["--"], id="empty_posargs"),
        pytest.param(["--", "-"], id="bare_dash_posargs"),
        pytest.param(["--", "!"], id="bare_bang_posargs"),
    ],
)
def test_exec_fail_no_posargs(tox_project: ToxProjectCreator, trail: list[str]) -> None:
    outcome = tox_project({"tox.ini": ""}).run("e", "-e", "py39", *trail)
    outcome.assert_failed()
    msg = "ROOT: HandledError| You must specify a command as positional arguments, use -- <command>\n"
    outcome.assert_out_err(msg, "")


def test_exec_fail_multiple_target(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": ""}).run("e", "-e", "py39,py38", "--", "py")
    outcome.assert_failed()
    msg = "ROOT: HandledError| exactly one target environment allowed in exec mode but found py39, py38\n"
    outcome.assert_out_err(msg, "")


@pytest.mark.parametrize("exit_code", [1, 0])
def test_exec(tox_project: ToxProjectCreator, exit_code: int) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    py_cmd = f"import sys; print(sys.version); raise SystemExit({exit_code})"
    outcome = prj.run("e", "-e", "py", "--", "python", "-c", py_cmd)
    assert outcome.code == exit_code
    assert sys.version in outcome.out


@pytest.mark.parametrize(
    "setting",
    [
        pytest.param("commands_retry = 2", id="commands_retry"),
        pytest.param("ignore_outcome = true", id="ignore_outcome"),
    ],
)
def test_exec_runs_command_once_and_reports_its_exit_code(tox_project: ToxProjectCreator, setting: str) -> None:
    prj = tox_project({"tox.ini": f"[testenv]\npackage=skip\n{setting}"})

    # the marker is joined at run time, so the echoed command line does not count as a run
    outcome = prj.run("e", "-e", "py", "--", "python", "-c", "print('exec' + ' ran'); raise SystemExit(3)")

    assert (outcome.code, outcome.out.count("exec ran")) == (3, 1)


def test_exec_keeps_program_name(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[testenv]\npackage=skip", "w": {"python": "", "a.txt": ""}})
    execute_calls: Final[MockType] = project.patch_execute(lambda _: 0)

    result: Final[ToxRunOutcome] = project.run("e", "-e", "py", "--", "python", "a.txt", from_cwd=project.path / "w")

    result.assert_success()
    assert execute_calls.call_args[0][3].cmd == ["python", f"w{os.sep}a.txt"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param(("python", "-m", "a.txt"), ["python", "-m", f"w{os.sep}a.txt"], id="option"),
        pytest.param(("-", "python", "a.txt"), ["python", f"w{os.sep}a.txt"], id="ignore-exit-code"),
        pytest.param(("!", "python", "a.txt"), ["python", f"w{os.sep}a.txt"], id="invert-exit-code"),
    ],
)
def test_exec_keeps_non_path(tox_project: ToxProjectCreator, args: tuple[str, ...], expected: list[str]) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\npackage=skip",
        "w": {"python": "", "-m": "", "a.txt": ""},
    })
    execute_calls: Final[MockType] = project.patch_execute(lambda _: int(args[0] == "!"))

    result: Final[ToxRunOutcome] = project.run("e", "-e", "py", "--", *args, from_cwd=project.path / "w")

    result.assert_success()
    assert execute_calls.call_args[0][3].cmd == expected


def test_exec_keeps_install_path_a_path(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[testenv]\npackage=skip", "billing": {}})
    execute_calls: Final[MockType] = project.patch_execute(lambda _: 0)

    result: Final[ToxRunOutcome] = project.run(
        "e", "-e", "py", "--", "python", "-m", "pip", "install", ".", from_cwd=project.path / "billing"
    )

    result.assert_success()
    assert execute_calls.call_args[0][3].cmd == ["python", "-m", "pip", "install", f".{os.sep}billing"]


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
@pytest.mark.parametrize("recreate", [pytest.param([], id="reuse"), pytest.param(["-r"], id="recreate")])
def test_exec_rewrites_paths_after_setup_replaces_linked_change_dir(
    tox_project: ToxProjectCreator, recreate: list[str]
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\npackage=skip\nchange_dir={env_tmp_dir}",
        "a.txt": "",
    })
    env_tmp_dir: Final[Path] = project.path / ".tox" / "py" / "tmp"
    project.run("r", "--notest").assert_success()
    env_tmp_dir.rmdir()
    env_tmp_dir.symlink_to(project.path / "two" / "levels", target_is_directory=True)
    execute_calls: Final[MockType] = project.patch_execute(lambda _: 0)

    result: Final[ToxRunOutcome] = project.run("e", *recreate, "-e", "py", "--", "python", "a.txt")

    result.assert_success()
    request: Final[ExecuteRequest] = execute_calls.call_args[0][3]
    assert (request.cmd, request.cwd, env_tmp_dir.is_symlink()) == (["python", "../../../a.txt"], env_tmp_dir, False)


def test_exec_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("e", "-h").assert_success()


def test_exec_always_no_capture(tox_project: ToxProjectCreator) -> None:
    # Verify tox exec always runs with no_capture enabled for interactive mode.
    project = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    execute_calls = project.patch_execute(lambda _: 0)

    project.run("e", "-e", "py", "--", "python", "--version").assert_success()
    assert execute_calls.call_count > 0
    assert all(call[0][0].options.no_capture is True for call in execute_calls.call_args_list)


def test_exec_passes_stdin_through(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    stdin_sources: list[StdinSource] = []

    def capture_stdin(request: ExecuteRequest) -> int:
        stdin_sources.append(request.stdin)
        return 0

    project.patch_execute(capture_stdin)
    project.run("e", "-e", "py", "--", "python", "--version").assert_success()

    assert stdin_sources
    assert all(source == StdinSource.USER for source in stdin_sources)
