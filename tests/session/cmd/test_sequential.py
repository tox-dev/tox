from __future__ import annotations

import json
import os
import re
import signal
import sys
import sysconfig
from pathlib import Path
from subprocess import PIPE, Popen
from textwrap import dedent
from time import sleep
from typing import TYPE_CHECKING, Any, Final

import pytest
from re_assert import Matches
from virtualenv.discovery.py_info import PythonInfo

from tox import __version__
from tox.tox_env.api import ToxEnv
from tox.tox_env.errors import Fail
from tox.tox_env.info import Info

_INTERRUPT_SIGNAL: Final[int] = signal.CTRL_C_EVENT if sys.platform == "win32" else signal.SIGINT

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tox.pytest import ToxProject, ToxProjectCreator


@pytest.mark.parametrize("prefix", [pytest.param("-", id="dash"), pytest.param("- ", id="dash-space")])
def test_run_ignore_cmd_exit_code(tox_project: ToxProjectCreator, prefix: str) -> None:
    cmd = [
        f"{prefix}python -c 'import sys; print(\"magic fail\", file=sys.stderr); sys.exit(1)'",
        "python -c 'import sys; print(\"magic pass\", file=sys.stdout); sys.exit(0)'",
    ]
    project = tox_project({"tox.ini": f"[tox]\nno_package=true\n[testenv]\ncommands={cmd[0]}\n {cmd[1]}"})
    outcome = project.run("r", "-e", "py")
    outcome.assert_success()
    assert "magic pass" in outcome.out
    assert "magic fail" in outcome.err


def test_run_invert_cmd_exit_code_fails_on_zero(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\ncommands = [["!", "python", "-c", ""]]'})
    project.run("r", "-e", "py").assert_failed(code=1)


def test_run_invert_cmd_exit_code_fails_when_command_missing(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\ncommands = [["!", "magic-missing-command"]]'})
    project.run("r", "-e", "py").assert_failed()


def test_run_sequential_fail(tox_project: ToxProjectCreator) -> None:
    def _cmd(value: int) -> str:
        return f"python -c 'import sys; print(\"exit {value}\"); sys.exit({value})'"

    ini = f"[tox]\nenv_list=a,b\nno_package=true\n[testenv:a]\ncommands={_cmd(1)}\n[testenv:b]\ncommands={_cmd(0)}"
    outcome = tox_project({"tox.ini": ini}).run("r", "-e", "a,b")
    outcome.assert_failed()
    reports = outcome.out.splitlines()[-3:]
    assert Matches(r"  evaluation failed :\( \(.* seconds\)") == reports[-1]
    assert Matches(r"  b: OK \(.*=setup\[.*\]\+cmd\[.*\] seconds\)") == reports[-2]
    assert Matches(r"  a: FAIL code 1 \(.*=setup\[.*\]\+cmd\[.*\] seconds\)") == reports[-3]


@pytest.mark.parametrize(
    ("envs", "expected_code"),
    [
        pytest.param("a", 1, id="a-1"),  # single failing env returns its exit code
        pytest.param("a,b", 1, id="a-comma-b-1"),  # mixed fail+ok returns positive non-zero
        pytest.param("a,c", 1, id="a-comma-c-1"),  # all failing returns positive non-zero
    ],
)
def test_run_multi_env_exit_code_positive(tox_project: ToxProjectCreator, envs: str, expected_code: int) -> None:
    # Exit code must be a positive integer so Windows CMD ``IF ERRORLEVEL 1`` detects failure (see #2945).
    def _cmd(value: int) -> str:
        return f"python -c 'import sys; sys.exit({value})'"

    ini = (
        f"[tox]\nno_package=true\n"
        f"[testenv:a]\ncommands={_cmd(1)}\n"
        f"[testenv:b]\ncommands={_cmd(0)}\n"
        f"[testenv:c]\ncommands={_cmd(2)}\n"
    )
    outcome = tox_project({"tox.ini": ini}).run("r", "-e", envs)
    assert outcome.code == expected_code


def test_run_sequential_quiet(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nenv_list=a\nno_package=true\n[testenv]\ncommands=python -V"})
    outcome = project.run("r", "-q", "-e", "a")
    outcome.assert_success()
    reports = outcome.out.splitlines()[-3:]
    assert Matches(r"  congratulations :\) \(.* seconds\)") == reports[-1]
    assert Matches(r"  a: OK \([\d.]+ seconds\)") == reports[-2]


_TEST_RESULT_JSON_SEQUENTIAL_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-fA-F0-9]{64}$")


@pytest.mark.slow
@pytest.mark.integration
def test_result_json_sequential(
    tox_project: ToxProjectCreator,
    enable_pip_pypi_access: str | None,  # ruff:ignore[unused-function-parameter]  # interface signature
) -> None:
    cmd = [
        "- python -c 'import sys; print(\"magic fail\", file=sys.stderr); sys.exit(1)'",
        "python -c 'import sys; print(\"magic pass\"); sys.exit(0)'",
    ]
    project = tox_project(
        {
            "tox.ini": f"[tox]\nenvlist=py\n[testenv]\npackage=wheel\ncommands={cmd[0]}\n {cmd[1]}",
            "setup.py": "from setuptools import setup\nsetup(name='a', version='1.0', py_modules=['run'],"
            "install_requires=['setuptools>44'])",
            "run.py": "print('run')",
            "pyproject.toml": '[build-system]\nrequires=["setuptools"]\nbuild-backend="setuptools.build_meta"',
        },
    )
    log = project.path / "log.json"
    project.run("r", "-vv", "-e", "py", "--result-json", str(log)).assert_success()
    with log.open("rt") as file_handler:
        log_report = json.load(file_handler)

    py_info = PythonInfo.current_system()
    assert py_info.system_executable is not None
    host_python = {
        "executable": str(Path(py_info.system_executable).resolve()),
        "extra_version_info": None,
        "implementation": py_info.implementation,
        "is_64": py_info.architecture == 64,
        "sysplatform": py_info.platform,
        "version": py_info.version,
        "version_info": list(py_info.version_info),
        "free_threaded": py_info.free_threaded,
        "debug": py_info.debug_build,
        "machine": py_info.machine,
    }
    packaging_setup = get_cmd_exit_run_id(log_report, ".pkg", "setup")
    assert "result" not in log_report["testenvs"][".pkg"]

    assert packaging_setup[-1][0] in {0, None}
    assert packaging_setup == [
        (0, "install_requires"),
        (None, "_optional_hooks"),
        (None, "get_requires_for_build_wheel"),
        (0, "freeze"),
    ]
    packaging_test = get_cmd_exit_run_id(log_report, ".pkg", "test")
    assert packaging_test == [(None, "build_wheel")]
    packaging_installed = log_report["testenvs"][".pkg"].pop("installed_packages")
    assert {i[: i.find("==")] for i in packaging_installed} == {"pip", "setuptools"}

    result_py = log_report["testenvs"]["py"].pop("result")
    assert result_py.pop("duration") > 0
    assert result_py == {"success": True, "exit_code": 0, "skipped": False}

    py_setup = get_cmd_exit_run_id(log_report, "py", "setup")
    assert py_setup == [(0, "install_package_deps"), (0, "install_package"), (0, "freeze")]
    py_test = get_cmd_exit_run_id(log_report, "py", "test")
    assert py_test == [(1, "commands[0]"), (0, "commands[1]")]
    packaging_installed = log_report["testenvs"]["py"].pop("installed_packages")
    assert {i[: i.find("==")] if "@" not in i else "a" for i in packaging_installed} == {"pip", "setuptools", "a"}
    install_package = log_report["testenvs"]["py"].pop("installpkg")
    assert _TEST_RESULT_JSON_SEQUENTIAL_PATTERN.match(install_package.pop("sha256"))
    assert install_package == {"basename": "a-1.0-py3-none-any.whl", "type": "file"}

    expected = {
        "reportversion": "1",
        "toxversion": __version__,
        "platform": sys.platform,
        "testenvs": {
            "py": {"python": host_python},
            ".pkg": {"python": host_python},
        },
    }
    assert "host" in log_report
    assert log_report.pop("host")
    assert log_report == expected


def get_cmd_exit_run_id(
    report: dict[str, Any],  # simplint: ignore[imprecise-annotation]  # the report has any JSON shape
    name: str,
    group: str,
) -> list[tuple[int | None, str]]:
    return [(i["retcode"], i["run_id"]) for i in report["testenvs"][name].pop(group)]


def test_rerun_sequential_skip(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'print(1)'"})
    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox")).assert_success()
    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox")).assert_success()


def test_rerun_sequential_wheel(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project(
        {"tox.ini": "[testenv]\npackage=wheel\ncommands=python -c 'from demo_pkg_inline import do; do()'"},
    )
    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox"), "-vv").assert_success()

    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox")).assert_success()


@pytest.mark.slow
@pytest.mark.integration
def test_rerun_sequential_sdist(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project(
        {"tox.ini": "[testenv]\npackage=sdist\ncommands=python -c 'from demo_pkg_inline import do; do()'"},
    )
    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox")).assert_success()
    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox")).assert_success()


def test_recreate_package(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project(
        {"tox.ini": "[testenv]\npackage=wheel\ncommands=python -c 'from demo_pkg_inline import do; do()'"},
    )
    proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox"), "-r").assert_success()

    result_rerun = proj.run(
        "-r", "--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox"), "--no-recreate-pkg"
    )
    result_rerun.assert_success()


def test_recreate_env_does_not_destroy_shared_pkg(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    toml = (demo_pkg_inline / "pyproject.toml").read_text()
    build = (demo_pkg_inline / "build.py").read_text()
    proj = tox_project({
        "tox.toml": """\
env_list = ["a", "b"]

[env_run_base]
package = "wheel"
commands = [["python", "-c", "from demo_pkg_inline import do; do()"]]

[env.b]
recreate = true
""",
        "pyproject.toml": toml,
        "build.py": build,
    })
    proj.run("r", "-e", "a,b").assert_success()


def test_package_deps_change(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    toml = (demo_pkg_inline / "pyproject.toml").read_text()
    build = (demo_pkg_inline / "build.py").read_text()
    proj = tox_project({"tox.ini": "[testenv]\npackage=wheel", "pyproject.toml": toml, "build.py": build})
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result_first = proj.run("r")
    result_first.assert_success()
    assert ".pkg: install" not in result_first.out  # no deps initially

    # new deps are picked up
    (proj.path / "pyproject.toml").write_text(toml.replace("requires = []", 'requires = ["wheel"]'))
    (proj.path / "build.py").write_text(build.replace("return []", "return ['setuptools']"))

    result_rerun = proj.run("r")
    result_rerun.assert_success()

    # and installed
    rerun_install = [i for i in result_rerun.out.splitlines() if i.startswith(".pkg: install")]
    assert len(rerun_install) == 2
    assert rerun_install[0].endswith("wheel")
    assert rerun_install[1].endswith("setuptools")


def test_package_build_fails(tox_project: ToxProjectCreator) -> None:
    proj = tox_project(
        {
            "tox.ini": "[testenv]\npackage=wheel",
            "pyproject.toml": '[build-system]\nrequires=[]\nbuild-backend="build"\nbackend-path=["."]',
            "build.py": "",
        },
    )

    result = proj.run("r")
    result.assert_failed(code=1)
    assert "has no attribute 'build_wheel'" in result.out, result.out


@pytest.mark.parametrize(
    ("body", "message"),
    [
        pytest.param("return 1", "returned 1 but expected type 'list of string'", id="invalid-response"),
        pytest.param("raise SystemExit(0)", "packaging backend failed (code=0)", id="exit-zero"),
    ],
)
def test_package_backend_failure_without_error_code_fails(
    tox_project: ToxProjectCreator, body: str, message: str
) -> None:
    proj = tox_project(
        {
            "tox.ini": "[testenv]\ncommands=python -c pass",
            "pyproject.toml": '[build-system]\nrequires=[]\nbuild-backend="build"\nbackend-path=["."]',
            "build.py": f"def get_requires_for_build_sdist(config_settings=None):\n    {body}\n",
        },
    )

    result = proj.run("r", "-e", "py")
    result.assert_failed(code=1)
    assert message in result.out, result.out
    assert "py: FAIL code 1" in result.out, result.out


def test_backend_not_found(tox_project: ToxProjectCreator) -> None:
    proj = tox_project(
        {
            "tox.ini": "[testenv]\npackage=wheel",
            "pyproject.toml": '[build-system]\nrequires=[]\nbuild-backend="build"',
            "build.py": "",
        },
    )

    result = proj.run("r")
    result.assert_failed(code=-5)
    assert "packaging backend failed (code=-5), with FailedToStart: could not start backend" in result.out, result.out


@pytest.mark.slow
@pytest.mark.timeout(120)
def test_missing_interpreter_skip_on(tox_project: ToxProjectCreator) -> None:
    ini = "[tox]\nskip_missing_interpreters=true\n[testenv]\npackage=skip\nbase_python=missing-interpreter"

    result = tox_project({"tox.ini": ini}).run("r")
    result.assert_failed()
    assert "py: SKIP" in result.out


@pytest.mark.slow
@pytest.mark.timeout(120)
def test_missing_interpreter_skip_off(tox_project: ToxProjectCreator) -> None:
    ini = "[tox]\nskip_missing_interpreters=false\n[testenv]\npackage=skip\nbase_python=missing-interpreter"

    result = tox_project({"tox.ini": ini}).run("r")
    result.assert_failed()
    exp = "py: failed with could not find python interpreter matching any of the specs missing-interpreter"
    assert exp in result.out


@pytest.mark.slow
@pytest.mark.timeout(120)
@pytest.mark.parametrize(
    ("skip", "exit_code", "outcome"),
    [pytest.param("true", 0, "SKIP", id="skip"), pytest.param("false", 1, "FAIL code 1", id="fail")],
)
@pytest.mark.parametrize(
    ("filename", "config"),
    [
        pytest.param(
            "tox.ini",
            """\
[tox]
env_list = ok, bad
skip_missing_interpreters = SKIP_MISSING
[testenv]
package = skip
set_env =
    DATA_DIR={envsitepackagesdir}
[testenv:bad]
base_python = missing-interpreter
package = PACKAGE_MODE
set_env =
    {[testenv]set_env}
    EXTRA=yes
""",
            id="ini",
        ),
        pytest.param(
            "tox.toml",
            """\
env_list = ["ok", "bad"]
skip_missing_interpreters = SKIP_MISSING

[env_run_base]
package = "skip"

[env.bad]
base_python = ["missing-interpreter"]
package = "PACKAGE_MODE"
set_env = {DATA_DIR = "{env_bin_dir}", EXTRA = "yes"}
""",
            id="toml",
        ),
    ],
)
@pytest.mark.parametrize("package", ["skip", "wheel"])
def test_missing_interpreter_skip_set_env_substitution(
    tox_project: ToxProjectCreator, filename: str, config: str, skip: str, exit_code: int, outcome: str, package: str
) -> None:
    config = config.replace("SKIP_MISSING", skip).replace("PACKAGE_MODE", package)
    result = tox_project({filename: config, "setup.py": ""}).run("r")
    assert result.code == exit_code
    assert f"bad: {outcome}" in result.out
    assert "ok: OK" in result.out


def test_env_tmp_dir_reset(tox_project: ToxProjectCreator) -> None:
    ini = '[testenv]\npackage=skip\ncommands=python -c \'import os; os.mkdir(os.path.join( r"{env_tmp_dir}", "a"))\''
    proj = tox_project({"tox.ini": ini})
    proj.run("r").assert_success()

    result_second = proj.run("r", "-v", "-v")
    result_second.assert_success()
    assert "D clear env temp folder " in result_second.out, result_second.out


def test_env_name_change_recreate(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=\n"})
    result_first = proj.run("r")
    result_first.assert_success()

    tox_env = result_first.state.envs["py"]
    assert repr(tox_env) == "VirtualEnvRunner(name=py)"
    with Info(tox_env.env_dir).compare({"name": "p", "type": "magical"}, ToxEnv.__name__):
        pass

    result_second = proj.run("r")
    result_second.assert_success()
    output = (
        "recreate env because env type changed from {'name': 'p', 'type': 'magical'} "
        "to {'name': 'py', 'type': 'VirtualEnvRunner'}"
    )
    assert output in result_second.out
    assert "py: remove tox env folder" in result_second.out


def test_skip_pkg_install(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=wheel\n"})
    result_first = proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox"), "--skip-pkg-install")
    result_first.assert_success()
    assert result_first.out.startswith("py: skip building and installing the package"), result_first.out


def test_skip_env_install(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.toml": '[env_run_base]\npackage = "wheel"\n'})
    result = proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox"), "--skip-env-install")
    result.assert_success()
    assert "skip installing dependencies and package" in result.out
    assert "skip building and installing the package" in result.out


def test_skip_env_install_no_install_calls(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({
        "tox.toml": """
            [env_run_base]
            package = "wheel"
            deps = ["setuptools"]
        """,
    })
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("--root", str(demo_pkg_inline), "--workdir", str(proj.path / ".tox"), "--skip-env-install")
    result.assert_success()
    calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    assert not any(run_id.startswith("install") for _, run_id in calls)


def test_skip_develop_mode(tox_project: ToxProjectCreator, demo_pkg_setuptools: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=wheel\n"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("--root", str(demo_pkg_setuptools), "--develop", "--workdir", str(proj.path / ".tox")).assert_success()
    calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    expected = [
        (".pkg", "install_requires"),
        (".pkg", "_optional_hooks"),
        (".pkg", "get_requires_for_build_editable"),
        (".pkg", "build_editable"),
        ("py", "install_package"),
    ]
    assert calls == expected


def test_commands_pre_fail_post_runs(tox_project: ToxProjectCreator) -> None:
    ini = f"[testenv]\npackage=skip\ncommands_pre={_c(8)}\ncommands={_c(0)}\ncommands_post={_c(9)}"
    result = tox_project({"tox.ini": ini}).run()
    result.assert_failed(code=8)
    assert "commands_pre[0]" in result.out
    assert "commands[0]" not in result.out
    assert "commands_post[0]" in result.out


def _c(code: int) -> str:
    return f"python -c 'raise SystemExit({code})'"


def test_commands_pre_pass_post_runs_main_fails(tox_project: ToxProjectCreator) -> None:
    ini = f"[testenv]\npackage=skip\ncommands_pre={_c(0)}\ncommands={_c(8)}\ncommands_post={_c(9)}"
    result = tox_project({"tox.ini": ini}).run()
    result.assert_failed(code=8)
    assert "commands_pre[0]" in result.out
    assert "commands[0]" in result.out
    assert "commands_post[0]" in result.out


def test_commands_post_fails_exit_code(tox_project: ToxProjectCreator) -> None:
    ini = f"[testenv]\npackage=skip\ncommands_pre={_c(0)}\ncommands={_c(0)}\ncommands_post={_c(9)}"
    result = tox_project({"tox.ini": ini}).run()
    result.assert_failed(code=9)
    assert "commands_pre[0]" in result.out
    assert "commands[0]" in result.out
    assert "commands_post[0]" in result.out


@pytest.mark.parametrize(
    ("pre", "main", "post", "outcome"),
    [
        pytest.param(0, 8, 0, 8, id="0-8-0-8"),
        pytest.param(0, 0, 8, 8, id="0-0-8-8"),
        pytest.param(8, 0, 0, 8, id="8-0-0-8"),
    ],
)
def test_commands_ignore_errors(tox_project: ToxProjectCreator, pre: int, main: int, post: int, outcome: int) -> None:
    def _s(key: str, code: int) -> str:
        return f"\ncommands{key}=\n {_c(code)}\n {'' if code == 0 else _c(code + 1)}"

    ini = f"[testenv]\npackage=skip\nignore_errors=True{_s('_pre', pre)}{_s('', main)}{_s('_post', post)}"
    result = tox_project({"tox.ini": ini}).run()
    result.assert_failed(code=outcome)
    assert "commands_pre[0]" in result.out
    assert "commands[0]" in result.out
    assert "commands_post[0]" in result.out


def test_ignore_outcome(tox_project: ToxProjectCreator) -> None:
    ini = "[tox]\nno_package=true\n[testenv]\ncommands=python -c 'exit(1)'\nignore_outcome=true"
    result = tox_project({"tox.ini": ini}).run("r")

    result.assert_success()
    reports = result.out.splitlines()

    assert Matches(r"  py: IGNORED FAIL code 1 .*") == reports[-2]
    assert Matches(r"  congratulations :\) .*") == reports[-1]


def test_platform_does_not_match_run_env(tox_project: ToxProjectCreator) -> None:

    result = tox_project({"tox.ini": "[testenv]\npackage=skip\nplatform=wrong_platform"}).run("r")
    result.assert_failed()
    exp = f"py: skipped because platform {sys.platform} does not match wrong_platform"
    assert exp in result.out


def test_platform_matches_run_env(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": f"[testenv]\npackage=skip\nplatform={sys.platform}"}).run("r").assert_success()


def test_platform_invalid_regex_run_env(tox_project: ToxProjectCreator) -> None:
    toml = """
    [env_run_base]
    package = "skip"
    platform = "linux("
    """
    result = tox_project({"tox.toml": dedent(toml)}).run("r")

    result.assert_failed(code=1)
    msg = "py: invalid platform regular expression 'linux(': missing ), unterminated subpattern at position 5"
    assert msg in result.out


def test_machine_factor_run_env(tox_project: ToxProjectCreator) -> None:
    machine = sysconfig.get_platform().rsplit("-", 1)[-1]
    ini = f"[testenv]\npackage=skip\ncommands=\n    {machine}: python -c 'print(\"{machine}\")'"
    proj = tox_project({"tox.ini": ini})
    result = proj.run("r", "-e", f"py-{machine}")
    result.assert_success()
    assert machine in result.out

    # verify the created virtualenv reports the correct machine in the journal
    proj.run("r", "-e", f"py-{machine}", "--result-json", str(proj.path / "out.json")).assert_success()
    with (proj.path / "out.json").open() as report_file:
        report = json.load(report_file)
    py_journal = report["testenvs"][f"py-{machine}"]["python"]
    py_info = PythonInfo.current_system()
    assert py_journal["machine"] == py_info.machine


@pytest.mark.timeout(120)
def test_machine_factor_unavailable(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[testenv]\npackage=skip\nbase_python=cpython3-64-fakearch999"}).run("r")
    result.assert_failed()
    assert "could not find python interpreter" in result.out


def test_platform_does_not_match_package_env(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    toml = (demo_pkg_inline / "pyproject.toml").read_text()
    build = (demo_pkg_inline / "build.py").read_text()
    ini = "[tox]\nenv_list=a,b\n[testenv]\npackage=wheel\n[testenv:.pkg]\nplatform=wrong_platform"
    result = tox_project({"tox.ini": ini, "pyproject.toml": toml, "build.py": build}).run("r", "-e", "a,b")
    result.assert_failed()  # tox run fails as all envs are skipped
    assert "a: SKIP" in result.out
    assert "b: SKIP" in result.out
    msg = f"skipped because platform {sys.platform} does not match wrong_platform for package environment .pkg"
    assert f"a: {msg}" in result.out
    assert f"b: {msg}" in result.out


def test_sequential_run_all(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": "[tox]\nenv_list=a\n[testenv]\npackage=skip\n[testenv:b]"}).run("r", "-e", "ALL")
    assert "a: OK" in outcome.out
    assert "b: OK" in outcome.out


def test_virtualenv_cache(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    result_first = proj.run("r", "-v", "-v")
    result_first.assert_success()
    assert " create virtual environment via " in result_first.out

    result_second = proj.run("r", "-v", "-v")
    result_second.assert_success()
    assert " create virtual environment via " not in result_second.out


def test_sequential_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("r", "-h").assert_success()


def test_sequential_clears_pkg_at_most_once(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    project = tox_project({"tox.ini": "[tox]\nenv_list=a,b"})
    result = project.run(
        "r", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"), "-e", "a,b", "-r"
    )
    result.assert_success()


def test_sequential_inserted_env_vars(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    ini = """
    [testenv]
    commands=python -c 'import os; [print(f"{k}={v}") for k, v in os.environ.items() if \
                        k.startswith("TOX_") or k == "VIRTUAL_ENV"]'
    """
    project = tox_project({"tox.ini": ini})
    result = project.run("r", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"))
    result.assert_success()

    assert re.search(f"TOX_PACKAGE={re.escape(str(project.path))}.*.tar.gz{os.linesep}", result.out)
    assert f"TOX_ENV_NAME=py{os.linesep}" in result.out
    work_dir = project.path / ".tox"
    assert f"TOX_WORK_DIR={work_dir}{os.linesep}" in result.out
    env_dir = work_dir / "py"
    assert f"TOX_ENV_DIR={env_dir}{os.linesep}" in result.out
    assert f"VIRTUAL_ENV={env_dir}{os.linesep}" in result.out


def test_missing_command_success_if_ignored(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[testenv]\ncommands= - missing-command\nskip_install=true"}).run()
    result.assert_success()
    assert "py: command failed but is marked ignore outcome so handling it as success" in result.out


@pytest.mark.parametrize(
    ("tox_toml", "run_args", "present"),
    [
        pytest.param(
            """
            [env_run_base]
            package = "skip"
            [env.env1]
            commands = [["python", "-c", "print('env1'); exit(0)"]]
            [env.env2]
            commands = [["python", "-c", "print('env2'); exit(1)"]]
            [env.env3]
            commands = [["python", "-c", "print('env3'); exit(0)"]]
            """,
            ["r", "-e", "env1,env2,env3", "--fail-fast"],
            ["env1", "env2"],
            id="cli-flag",
        ),
        pytest.param(
            """
            [env_run_base]
            package = "skip"
            [env.env1]
            commands = [["python", "-c", "exit(0)"]]
            [env.env2]
            fail_fast = true
            commands = [["python", "-c", "exit(1)"]]
            [env.env3]
            commands = [["python", "-c", "exit(0)"]]
            """,
            ["r", "-e", "env1,env2,env3"],
            [],
            id="config",
        ),
        pytest.param(
            """
            [env_run_base]
            package = "skip"
            [env.env1]
            commands = [["python", "-c", "exit(0)"]]
            [env.env2]
            depends = ["env1"]
            commands = [["python", "-c", "exit(1)"]]
            [env.env3]
            depends = ["env2"]
            commands = [["python", "-c", "exit(0)"]]
            [env.env4]
            depends = ["env3"]
            commands = [["python", "-c", "exit(0)"]]
            """,
            ["p", "-e", "env1,env2,env3,env4", "--fail-fast"],
            ["env1", "env2"],
            id="parallel-mode",
        ),
    ],
)
def test_fail_fast_skips_remaining_envs(
    tox_project: ToxProjectCreator, tox_toml: str, run_args: list[str], present: list[str]
) -> None:
    result = tox_project({"tox.toml": tox_toml}).run(*run_args)
    assert result.code != 0
    assert [env for env in present if env in result.out] == present
    assert "SKIP" in result.out


def test_fail_fast_respects_ignore_outcome(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({
        "tox.toml": """
        [env_run_base]
        package = "skip"
        [env.env1]
        commands = [["python", "-c", "exit(0)"]]
        [env.env2]
        ignore_outcome = true
        commands = [["python", "-c", "exit(1)"]]
        [env.env3]
        commands = [["python", "-c", "exit(0)"]]
        """
    })
    result = proj.run("r", "-e", "env1,env2,env3", "--fail-fast")
    assert result.code == 0
    assert "env1" in result.out
    assert "env2" in result.out
    assert "env3" in result.out
    assert "IGNORED FAIL" in result.out


@pytest.fixture
def unwritable_result_json(tmp_path: Path) -> Path:
    blocker = tmp_path / "blocker"
    blocker.touch()
    return blocker / "out.json"


def test_result_json_parent_is_a_file(tox_project: ToxProjectCreator, unwritable_result_json: Path) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python --version"})
    result = project.run("r", "--result-json", str(unwritable_result_json))
    result.assert_failed(code=-2)
    assert "py: OK" in result.out
    assert "evaluation failed :(" in result.out
    assert f"HandledError| could not write --result-json to {unwritable_result_json}:" in result.out


@pytest.mark.parametrize(
    ("config", "run_error"),
    [
        pytest.param(
            """
            env_list = ["a", "b"]
            [env.a]
            depends = ["b"]
            [env.b]
            depends = ["a"]
            """,
            "circular dependency detected",
            id="scheduler-error",
        ),
        pytest.param(
            """
            venv_redirect_env = 5
            [env_run_base]
            package = "skip"
            commands = [["python", "--version"]]
            """,
            "failed to load core.venv_redirect_env",
            id="redirect-error",
        ),
    ],
)
def test_result_json_write_error_keeps_run_error(
    tox_project: ToxProjectCreator, unwritable_result_json: Path, config: str, run_error: str
) -> None:
    result = tox_project({"tox.toml": dedent(config)}).run("r", "--result-json", str(unwritable_result_json))
    result.assert_failed()
    assert f"could not write --result-json to {unwritable_result_json}:" in result.out
    assert run_error in result.out


def test_no_capture_with_result_json_fails(tox_project: ToxProjectCreator) -> None:
    ini = "[testenv]\npackage=skip\ncommands=python --version"
    tox_project({"tox.ini": ini}).run("r", "-e", "py", "--no-capture", "--result-json", "result.json").assert_failed()


def test_no_capture_short_flag_with_result_json_fails(tox_project: ToxProjectCreator) -> None:
    ini = "[testenv]\npackage=skip\ncommands=python --version"
    tox_project({"tox.ini": ini}).run("r", "-e", "py", "-i", "--result-json", "result.json").assert_failed()


def test_no_capture_flag_parsed(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'print(\"hello\")'"})
    execute_calls = project.patch_execute(lambda request: 0)  # ruff:ignore[unused-lambda-parameter]  # callback signature
    project.run("r", "-e", "py", "--no-capture").assert_success()
    assert execute_calls.call_count > 0


def test_no_capture_short_flag_parsed(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'print(\"hello\")'"})
    execute_calls = project.patch_execute(lambda request: 0)  # ruff:ignore[unused-lambda-parameter]  # callback signature
    project.run("r", "-e", "py", "-i").assert_success()
    assert execute_calls.call_count > 0


def test_interrupt_post_commands_config_and_context_manager(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.toml": "[env_run_base]\npackage = 'skip'\ninterrupt_post_commands = true"})
    result = proj.run("c", "-e", "py", "-k", "interrupt_post_commands")
    result.assert_success()
    assert "interrupt_post_commands = True" in result.out


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT tests hang on Windows CI")
@pytest.mark.flaky(max_runs=3, min_passes=1)
def test_interrupt_post_commands_not_run_by_default(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    marker_main = tmp_path / "main"
    marker_post = tmp_path / "post"
    main_cmd = f"from pathlib import Path; Path('{marker_main}').write_text(''); import time; time.sleep(100)"
    toml = f"""
    [env_run_base]
    package = "skip"
    commands = [["python", "-c", "{main_cmd}"]]
    commands_post = [["python", "-c", "from pathlib import Path; Path('{marker_post}').write_text('done')"]]
    """
    cmd = ["-c", str(tox_project({"tox.toml": toml}).path / "tox.toml"), "r", "-e", "py"]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker_main.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(_INTERRUPT_SIGNAL)
    _out, err = process.communicate()
    assert process.returncode != 0
    assert "KeyboardInterrupt" in err
    assert not marker_post.exists(), "commands_post should NOT run after SIGINT by default"


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT tests hang on Windows CI")
@pytest.mark.flaky(max_runs=3, min_passes=1)
@pytest.mark.parametrize(
    ("sig", "handler", "child_code"),
    [
        pytest.param(signal.SIGINT, "", -2, id="ctrl-c"),
        pytest.param(
            signal.SIGTERM,
            "import signal, sys; signal.signal(signal.SIGINT, lambda *_: sys.exit(0)); ",
            0,
            id="sigterm-clean-exit",
        ),
    ],
)
def test_one_interrupt_lets_slow_post_commands_finish(
    tox_project: ToxProjectCreator, tmp_path: Path, sig: signal.Signals, handler: str, child_code: int
) -> None:
    marker_main, marker_post, journal = tmp_path / "main", tmp_path / "post", tmp_path / "result.json"
    main_cmd = f"{handler}from pathlib import Path; Path('{marker_main}').write_text(''); import time; time.sleep(100)"
    post_cmd = f"import time; time.sleep(3); from pathlib import Path; Path('{marker_post}').write_text('done')"
    toml = f"""
    [env_run_base]
    package = "skip"
    interrupt_post_commands = true
    commands = [["python", "-c", "{main_cmd}"]]
    commands_post = [["python", "-c", "{post_cmd}"]]
    """
    cmd = ["-c", str(tox_project({"tox.toml": toml}).path / "tox.toml"), "r", "-e", "py", "--result-json", str(journal)]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker_main.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(sig)
    out, _err = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "second interrupt received" not in out, out
    assert marker_post.read_text() == "done", out
    assert "py: FAIL code -2" in out, out
    env = json.loads(journal.read_text())["testenvs"]["py"]
    assert env["test"][0]["retcode"] == child_code
    assert env["result"]["exit_code"] == -2


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT tests hang on Windows CI")
@pytest.mark.flaky(max_runs=3, min_passes=1)
def test_second_interrupt_stops_post_commands(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    marker_main = tmp_path / "main"
    marker_post_start = tmp_path / "post_start"
    marker_post_end = tmp_path / "post_end"
    main_cmd = f"from pathlib import Path; Path('{marker_main}').write_text(''); import time; time.sleep(100)"
    post_start_cmd = f"from pathlib import Path; Path('{marker_post_start}').write_text('')"
    post_end_cmd = f"from pathlib import Path; Path('{marker_post_end}').write_text('done')"
    toml = f"""
    [env_run_base]
    package = "skip"
    interrupt_post_commands = true
    commands = [["python", "-c", "{main_cmd}"]]
    commands_post = [
        ["python", "-c", "{post_start_cmd}"],
        ["python", "-c", "import time; time.sleep(100)"],
        ["python", "-c", "{post_end_cmd}"],
    ]
    """
    cmd = ["-c", str(tox_project({"tox.toml": toml}).path / "tox.toml"), "r", "-e", "py"]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker_main.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(_INTERRUPT_SIGNAL)
    while not marker_post_start.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(_INTERRUPT_SIGNAL)
    out, _err = process.communicate()
    assert process.returncode != 0
    assert marker_post_start.exists(), "commands_post should have started"
    assert not marker_post_end.exists(), "second SIGINT should have stopped commands_post"
    assert "second interrupt received" in out


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM terminates the process on Windows")
@pytest.mark.flaky(max_runs=3, min_passes=1)
@pytest.mark.parametrize(
    ("package", "wheel_build_env"),
    [
        pytest.param("wheel", ".pkg", id="wheel-in-package-env"),
        pytest.param("wheel", ".pkg-build", id="wheel-in-build-env"),
        pytest.param("editable", ".pkg-build", id="editable-in-build-env"),
    ],
)
def test_sigterm_stops_package_build(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, tmp_path: Path, package: str, wheel_build_env: str
) -> None:
    marker_building, marker_built = tmp_path / "building", tmp_path / "built"
    slow_hooks = dedent(f"""
        _build_wheel = build_wheel


        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            from time import sleep

            Path({str(marker_building)!r}).write_text("")
            sleep(20)
            Path({str(marker_built)!r}).write_text("")
            return _build_wheel(wheel_directory, config_settings, metadata_directory)


        build_editable = build_wheel
    """)
    project = tox_project({
        "tox.ini": f"[testenv]\npackage = {package}\nwheel_build_env = {wheel_build_env}",
        "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
        "build.py": (demo_pkg_inline / "build.py").read_text() + slow_hooks,
    })
    cmd = ["-c", str(project.path / "tox.ini"), "r", "-e", "py"]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker_building.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(signal.SIGTERM)
    out, _err = process.communicate(timeout=60)
    assert process.returncode != 0
    assert not marker_built.exists(), out
    assert f"interrupt tox environment: {wheel_build_env}\n" in out, out


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM terminates the process on Windows")
@pytest.mark.flaky(max_runs=3, min_passes=1)
def test_sigterm_stops_package_build_after_editable_fallback(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, tmp_path: Path
) -> None:
    marker_building, marker_built = tmp_path / "building", tmp_path / "built"
    slow_hooks = dedent(f"""
        _get_requires_for_build_sdist = get_requires_for_build_sdist


        def get_requires_for_build_sdist(config_settings=None):
            from time import sleep

            Path({str(marker_building)!r}).write_text("")
            sleep(20)
            Path({str(marker_built)!r}).write_text("")
            return _get_requires_for_build_sdist(config_settings)
    """)
    static_metadata = '\n[project]\nname = "demo-pkg-inline"\nversion = "1.0.0"\n'
    project = tox_project({
        "tox.ini": "[testenv]\npackage = editable\nwheel_build_env = .pkg-build",
        "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text() + static_metadata,
        "build.py": (demo_pkg_inline / "build.py").read_text() + slow_hooks,
    })
    cmd = ["-c", str(project.path / "tox.ini"), "r", "-e", "py"]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker_building.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(signal.SIGTERM)
    out, _err = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "falling back to editable-legacy" in out, out
    assert not marker_built.exists(), out
    assert "interrupt tox environment: .pkg-build\n" in out, out


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM terminates the process on Windows")
@pytest.mark.flaky(max_runs=3, min_passes=1)
def test_sigterm_while_build_backend_starts(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, tmp_path: Path
) -> None:
    marker_starting = tmp_path / "starting"
    slow_import = dedent(f"""
        from time import sleep

        Path({str(marker_starting)!r}).write_text("")
        sleep(2)
    """)
    project = tox_project({
        "tox.ini": "[testenv]\npackage = wheel",
        "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
        "build.py": (demo_pkg_inline / "build.py").read_text() + slow_import,
    })
    cmd = ["-c", str(project.path / "tox.ini"), "r", "-e", "py"]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker_starting.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(signal.SIGTERM)
    out, err = process.communicate(timeout=60)
    assert process.returncode != 0
    assert "internal error" not in out, out
    assert "internal error" not in err, err
    assert "error while trying to close" not in out, out
    assert "error while trying to close" not in err, err
    assert "py: FAIL code -2" in out, out


def test_fail_fast_exit_code_is_first_failure(tox_project: ToxProjectCreator) -> None:
    # Documented contract: the overall exit code under fail fast is the first failed environment's code.
    toml = dedent("""\
        env_list = ["a", "b"]
        [env_run_base]
        package = "skip"
        [env.a]
        commands = [["python", "-c", "raise SystemExit(7)"]]
        [env.b]
        commands = [["python", "-c", "print('ok')"]]
    """)

    tox_project({"tox.toml": toml}).run("r", "--fail-fast").assert_failed(code=7)


def test_teardown_continues_after_failure(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    # One environment's teardown failure must not leave the remaining environments' resources alive.
    toml = dedent("""\
        env_list = ["a", "b"]
        [env_run_base]
        package = "skip"
        [env.a]
        depends = ["b"]
        [env.b]
        depends = ["a"]
    """)
    project = tox_project({"tox.toml": toml})
    torn_down: list[str] = []
    original_teardown = ToxEnv.teardown

    def recording_teardown(self: ToxEnv) -> None:
        torn_down.append(self.conf.name)
        if self.conf.name == "a":
            msg = "teardown boom"
            raise Fail(msg)
        original_teardown(self)

    mocker.patch.object(ToxEnv, "teardown", recording_teardown)

    outcome = project.run("r", "--notest")

    outcome.assert_failed()
    assert "circular dependency detected" in outcome.out
    assert torn_down == ["a", "b"]


def test_unexpected_run_error_reports_internal_error(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})
    mocker.patch(
        "tox.plugin.manager.MANAGER.tox_before_run_commands", autospec=True, side_effect=RuntimeError("plugin failed")
    )

    outcome = project.run("r")

    outcome.assert_failed(code=2)
    assert "internal error" in outcome.out + outcome.err
    assert "plugin failed" in outcome.out + outcome.err


@pytest.mark.parametrize(
    "directory",
    [pytest.param("blocker", id="file"), pytest.param("blocker/sub", id="parent-is-file")],
)
def test_change_dir_blocked_by_file(tox_project: ToxProjectCreator, directory: str) -> None:
    ini = f"[testenv]\npackage = skip\nchange_dir = {{tox_root}}/{directory}\ncommands = python --version"
    project = tox_project({"tox.ini": ini, "blocker": ""})

    outcome = project.run("r")

    outcome.assert_failed(code=1)
    assert "internal error" not in outcome.out + outcome.err
    assert "Traceback" not in outcome.out + outcome.err
    path = project.path / directory
    with pytest.raises(OSError, match="blocker") as error:
        path.mkdir(parents=True, exist_ok=True)
    assert f"cannot create change_dir {path}: {error.value.strerror}" in outcome.out
    assert outcome.out.count(str(path)) == 1


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX directory permissions")
def test_change_dir_read_only_parent_does_not_stop_other_envs(tox_project: ToxProjectCreator) -> None:
    ini = dedent(
        """
        [tox]
        env_list = a, b
        [testenv]
        package = skip
        commands = python --version
        [testenv:a]
        change_dir = {tox_root}/ro/sub
        """
    )
    project = tox_project({"tox.ini": ini})
    read_only = project.path / "ro"
    read_only.mkdir()
    read_only.chmod(0o500)
    try:
        with pytest.raises(PermissionError) as error:
            (read_only / "sub").mkdir()
        outcome = project.run("r")
    finally:
        read_only.chmod(0o700)

    outcome.assert_failed(code=1)
    assert "internal error" not in outcome.out + outcome.err
    assert f"cannot create change_dir {read_only / 'sub'}: {error.value.strerror}" in outcome.out
    assert "b: OK" in outcome.out


def test_result_json_marks_skipped(tox_project: ToxProjectCreator) -> None:
    # A consumer of the JSON report can tell a skipped environment from a passing one.
    toml = dedent("""\
        env_list = ["a", "b"]
        [env_run_base]
        package = "skip"
        [env.a]
        platform = "nonexistent"
    """)
    project = tox_project({"tox.toml": toml})

    project.run("r", "--result-json", "out.json").assert_success()
    result = json.loads((project.path / "out.json").read_text())["testenvs"]["a"]["result"]
    assert result == {"success": True, "exit_code": 0, "duration": result["duration"], "skipped": True}


def test_result_json_creates_missing_parent_dir(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})
    log = project.path / "reports" / "nested" / "out.json"
    project.run("r", "-e", "py", "--result-json", str(log)).assert_success()
    assert "testenvs" in json.loads(log.read_text())


def test_result_json_masks_secret_flag_value(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": """\
[env_run_base]
package = "skip"
commands = [["python", "-c", "pass", "--token=hunter2", "--cov=tox"]]
"""
    })
    result: Final[Path] = project.path / "out.json"

    project.run("r", "-e", "py", "--result-json", str(result)).assert_success()

    content: Final[str] = result.read_text()
    assert "hunter2" not in content
    command: Final[list[str]] = json.loads(content)["testenvs"]["py"]["test"][0]["command"]
    assert command[1:] == ["-c", "pass", "--token=*******", "--cov=tox"]
