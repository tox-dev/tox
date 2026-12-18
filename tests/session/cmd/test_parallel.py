from __future__ import annotations

import os
import sys
from argparse import ArgumentTypeError
from signal import SIGINT
from subprocess import PIPE, Popen
from textwrap import dedent
from threading import Barrier
from time import sleep
from typing import TYPE_CHECKING, Final

import pytest

from tox.plugin import impl
from tox.pytest import register_inline_plugin
from tox.session.cmd.run import parallel
from tox.session.cmd.run.parallel import parse_num_processes
from tox.tox_env.api import ToxEnv
from tox.tox_env.errors import Fail
from tox.util.cpu import auto_detect_cpus

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tox.pytest import MonkeyPatch, ToxProjectCreator


def test_parse_num_processes_all() -> None:
    assert parse_num_processes("all") is None


def test_parse_num_processes_auto() -> None:
    auto = parse_num_processes("auto")
    assert isinstance(auto, int)
    assert auto > 0


def test_parse_num_processes_exact() -> None:
    assert parse_num_processes("3") == 3


def test_parse_num_processes_not_number() -> None:
    with pytest.raises(ArgumentTypeError, match="value must be a positive number"):
        parse_num_processes("3df")


def test_parse_num_processes_minus_one() -> None:
    with pytest.raises(ArgumentTypeError, match="value must be positive"):
        parse_num_processes("-1")


def test_parallel_zero_turns_off(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    # The -p help says "zero is turn off", so -p 0 must run sequentially (one
    # worker) rather than auto-detecting the CPU count like -p auto.
    execute = mocker.patch.object(parallel, "execute", autospec=True, return_value=0)
    project = tox_project({"tox.ini": "[tox]\nno_package=true\nenv_list=a,b\n[testenv]\ncommands=python -c 'pass'\n"})
    project.run("p", "-p", "0")

    assert execute.call_args.kwargs["max_workers"] == 1


_NEEDS_TWO_CPUS: Final[pytest.MarkDecorator] = pytest.mark.skipif(
    sys.platform != "linux" or not hasattr(os, "sched_setaffinity") or len(os.sched_getaffinity(0)) < 2,
    reason="requires two CPUs with Linux affinity support",
)


@pytest.fixture
def worker_cpus() -> Iterator[list[int]]:
    original = os.sched_getaffinity(0)
    cpus = [min(original), max(original)]
    os.sched_setaffinity(0, cpus)
    try:
        yield cpus
    finally:
        os.sched_setaffinity(0, original)


@pytest.fixture
def cpu_count_from_affinity(monkeypatch: pytest.MonkeyPatch) -> None:
    # A Python -X cpu_count override takes precedence over the affinity mask.
    monkeypatch.setattr(os, "process_cpu_count", lambda: len(os.sched_getaffinity(0)), raising=False)


@_NEEDS_TWO_CPUS
@pytest.mark.usefixtures("cpu_count_from_affinity")
@pytest.mark.parametrize(
    ("args", "workers"),
    [
        pytest.param(("-p", "auto"), 2, id="auto"),
        pytest.param(("p", "-p", "all"), 2, id="all"),
        pytest.param(("-p", "3"), 2, id="cap"),
        pytest.param(("p", "-p", "1"), 1, id="smaller-limit"),
    ],
)
def test_parallel_worker_affinity(
    tox_project: ToxProjectCreator, mocker: MockerFixture, worker_cpus: list[int], args: tuple[str, ...], workers: int
) -> None:
    barrier = Barrier(workers, timeout=10)

    @impl
    def tox_before_run_commands() -> None:
        barrier.wait()

    register_inline_plugin(mocker, tox_before_run_commands)
    ini = """
    [tox]
    no_package = true
    env_list = a,b,c,d
    [testenv]
    commands = python -c 'import os, pathlib; pathlib.Path("{env_name}").write_text(str(os.sched_getaffinity(0)))'
    """
    project = tox_project({"tox.ini": ini})
    project.run(*args, "--cpus-per-worker", "1").assert_success()
    masks = sorted((project.path / name).read_text() for name in ("a", "b", "c", "d"))
    assert masks == sorted([str({cpu}) for cpu in worker_cpus[:workers]] * (4 // workers))
    assert os.sched_getaffinity(0) == set(worker_cpus)


@_NEEDS_TWO_CPUS
def test_worker_uses_only_full_groups(tox_project: ToxProjectCreator) -> None:
    cpus = sorted(os.sched_getaffinity(0))
    size = len(cpus) // 2 + 1
    ini = """
    [tox]
    no_package = true
    env_list = a,b
    [testenv]
    parallel_show_output = true
    commands = python -c 'import os; print(sorted(os.sched_getaffinity(0)))'
    """
    outcome = tox_project({"tox.ini": ini}).run("p", "--cpus-per-worker", str(size))
    outcome.assert_success()
    assert outcome.out.splitlines().count(str(cpus[:size])) == 2


@pytest.mark.parametrize(
    ("args", "message"),
    [
        pytest.param(("--cpus-per-worker", "1"), "requires parallel mode", id="sequential"),
        pytest.param(("-p", "0", "--cpus-per-worker", "1"), "requires parallel mode", id="off"),
        pytest.param(("p", "--cpus-per-worker", "0"), "must be a positive integer", id="zero"),
        pytest.param(("p", "--cpus-per-worker", "-1"), "must be a positive integer", id="negative"),
    ],
)
def test_invalid_worker_cpus(tox_project: ToxProjectCreator, args: tuple[str, ...], message: str) -> None:
    outcome = tox_project({"tox.ini": ""}).run(*args)
    outcome.assert_failed()
    assert f"--cpus-per-worker {message}" in outcome.out


@pytest.mark.parametrize("function", ["sched_getaffinity", "sched_setaffinity"])
def test_worker_affinity_unavailable(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, function: str
) -> None:
    monkeypatch.delattr(os, function, raising=False)
    outcome = tox_project({"tox.ini": ""}).run("-p", "1", "--cpus-per-worker", "1")
    outcome.assert_failed()
    assert "--cpus-per-worker requires Linux CPU affinity support" in outcome.out


@_NEEDS_TWO_CPUS
@pytest.mark.usefixtures("worker_cpus")
def test_worker_cpus_exceed_affinity(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": ""}).run("p", "--cpus-per-worker", "3")
    outcome.assert_failed()
    assert "--cpus-per-worker requests 3 CPUs, but only 2 are available" in outcome.out


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux affinity support")
@pytest.mark.usefixtures("cpu_count_from_affinity")
@pytest.mark.parametrize(
    ("function", "limit", "message"),
    [
        pytest.param("sched_getaffinity", "auto", "detect available CPUs", id="auto"),
        pytest.param("sched_getaffinity", "1", "read CPU affinity", id="read"),
        pytest.param("sched_setaffinity", "1", "set CPU affinity", id="set"),
    ],
)
def test_worker_affinity_error(
    tox_project: ToxProjectCreator, mocker: MockerFixture, function: str, limit: str, message: str
) -> None:
    mocker.patch.object(os, function, autospec=True, side_effect=OSError("denied"))
    outcome = tox_project({"tox.ini": ""}).run("-p", limit, "--cpus-per-worker", "1")
    outcome.assert_failed()
    assert f"could not {message}: denied" in outcome.out + outcome.err


def test_parallel_general(tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, mocker: MockerFixture) -> None:
    def setup(self: ToxEnv) -> None:
        if self.name == "f":
            msg = "something bad happened"
            raise Fail(msg)
        return prev_setup(self)

    prev_setup = ToxEnv._setup_env  # ruff:ignore[private-member-access]  # internal state
    mocker.patch.object(ToxEnv, "_setup_env", autospec=True, side_effect=setup)
    monkeypatch.setenv("PATH", "")

    ini = """
    [tox]
    no_package=true
    skip_missing_interpreters = true
    env_list= a, b, c, d, e, f
    [testenv]
    commands=python -c 'print("run {env_name}")'
    depends = !c: c
    parallel_show_output = c: true
    [testenv:d]
    # Avoid Windows registry probes while checking missing-interpreter skips.
    base_python = {tox_root}{/}missing_skip
    [testenv:e]
    commands=python -c 'import sys; print("run {env_name}"); sys.exit(1)'
    """
    outcome = tox_project({"tox.ini": ini}).run("p", "-p", "all")
    outcome.assert_failed()

    out = outcome.out
    assert "run c" in out, out
    assert "f: failed with something bad happened" in out, out
    assert all(f"run {env}" not in out for env in ("a", "b", "d")), out
    summary = {
        "a": ("OK", "✔", ""),
        "b": ("OK", "✔", ""),
        "c": ("OK", "✔", ""),
        "d": ("SKIP", "⚠", ""),
        "e": ("FAIL", "✖", "code 1 "),
        "f": ("FAIL", "✖", "code 1 "),
    }
    dones = {env: f"{env}: {of_type} {symbol}" for env, (of_type, symbol, _) in summary.items()}
    reports = {env: f"  {env}: {of_type} {code}(" for env, (of_type, _, code) in summary.items()}
    missing = {done for done in dones.values() if done not in out}
    assert all(report in out for report in reports.values()), out
    assert all(out.index(dones[env]) < out.index(reports[env]) for env in summary if dones[env] not in missing), out
    assert len(missing) == 1, out


def test_parallel_run_live_out(tox_project: ToxProjectCreator) -> None:
    ini = """
    [tox]
    no_package=true
    env_list= a, b
    [testenv]
    commands=python -c 'print("run {env_name}")'
    """
    outcome = tox_project({"tox.ini": ini}).run("p", "-p", "2", "--parallel-live")
    outcome.assert_success()
    assert "python -c" in outcome.out
    assert "run a" in outcome.out
    assert "run b" in outcome.out


def test_parallel_show_output_with_pkg(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    ini = "[testenv]\nparallel_show_output=True\ncommands=python -c 'print(\"r {env_name}\")'"
    project = tox_project({"tox.ini": ini})
    result = project.run("p", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"))
    result.assert_success()
    assert "r py" in result.out


@pytest.mark.skipif(sys.platform == "win32", reason="You need a conhost shell for keyboard interrupt")
@pytest.mark.flaky(max_runs=3, min_passes=1)
def test_keyboard_interrupt(tox_project: ToxProjectCreator, demo_pkg_inline: Path, tmp_path: Path) -> None:
    marker = tmp_path / "a"
    ini = f"""
    [testenv]
    package=wheel
    commands=python -c 'from time import sleep; from pathlib import Path; \
                        p = Path("{marker!s}"); p.write_text(""); sleep(100)'
    [testenv:dep]
    depends=py
    """
    proj = tox_project(
        {
            "tox.ini": ini,
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
            "build.py": (demo_pkg_inline / "build.py").read_text(),
        },
    )
    cmd = ["-c", str(proj.path / "tox.ini"), "p", "-p", "1", "-e", f"py,py{sys.version_info[0]},dep"]
    process = Popen([sys.executable, "-m", "tox", *cmd], stdout=PIPE, stderr=PIPE, universal_newlines=True)
    while not marker.exists() and (process.poll() is None):
        sleep(0.05)  # simplint: ignore[sleep-in-test]  # polls a marker the child process writes
    process.send_signal(SIGINT)
    out, err = process.communicate()
    assert process.returncode != 0
    assert "KeyboardInterrupt" in err, err
    assert "KeyboardInterrupt - teardown started\n" in out, out
    assert "interrupt tox environment: py\n" in out, out
    assert "requested interrupt of" in out, out
    assert "send signal SIGINT" in out, out
    assert "interrupt finished with success" in out, out
    assert "interrupt tox environment: .pkg" in out, out
    assert "BrokenPipeError" not in out, out
    assert "BrokenPipeError" not in err, err
    assert "KeyError" not in out, out
    assert "KeyError" not in err, err


def test_parallels_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("p", "-h").assert_success()


def test_parallel_legacy_accepts_no_arg(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("-p", "-h").assert_success()


@pytest.mark.parametrize("flag", ["-p", "--parallel"])
def test_parallel_legacy_no_arg_is_auto(tox_project: ToxProjectCreator, mocker: MockerFixture, flag: str) -> None:
    mocked = mocker.patch.object(parallel, "execute", autospec=True)
    tox_project({"tox.ini": ""}).run(flag)

    mocked.assert_called_once_with(
        mocker.ANY,
        max_workers=auto_detect_cpus(),
        has_spinner=mocker.ANY,
        live=False,
    )


def test_parallel_requires_arg(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": ""}).run("p", "-p", "-h")
    outcome.assert_failed()
    assert "argument -p/--parallel: expected one argument" in outcome.err


def test_parallel_all_empty_selection(tox_project: ToxProjectCreator) -> None:
    # ``-p all`` with nothing selected must not crash the driver thread with a ValueError.
    project = tox_project({"tox.toml": 'env_list = ["py"]\n[env_run_base]\npackage = "skip"\n'})
    outcome = project.run("p", "-p", "all", "--skip-env", ".*")
    outcome.assert_failed()  # nothing to run gracefully fails evaluation
    assert "max_workers must be greater than 0" not in outcome.out
    assert "Traceback" not in outcome.out


def test_parallel_no_spinner(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    mocked = mocker.patch.object(parallel, "execute", autospec=True)
    tox_project({"tox.ini": ""}).run("p", "--parallel-no-spinner")

    mocked.assert_called_once_with(
        mocker.ANY,
        max_workers=auto_detect_cpus(),
        has_spinner=False,
        live=False,
    )


def test_parallel_no_spinner_with_parallel(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    # Ensure `--parallel N` is still respected with `--parallel-no-spinner`.
    mocked = mocker.patch.object(parallel, "execute", autospec=True)
    tox_project({"tox.ini": ""}).run("p", "--parallel-no-spinner", "--parallel", "2")

    mocked.assert_called_once_with(
        mocker.ANY,
        max_workers=2,
        has_spinner=False,
        live=False,
    )


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("p",), id="run-parallel"),
        pytest.param(("le", "-p", "auto"), id="legacy"),
    ],
)
def test_parallel_no_spinner_ci(
    tox_project: ToxProjectCreator, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    # Ensure spinner is disabled by default in CI.
    mocked = mocker.patch.object(parallel, "execute", autospec=True)
    monkeypatch.setenv("CI", "1")

    tox_project({"tox.ini": ""}).run(*args)

    mocked.assert_called_once_with(
        mocker.ANY,
        max_workers=auto_detect_cpus(),
        has_spinner=False,
        live=False,
    )


def test_parallel_no_spinner_legacy_sequential(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    # --parallel-no-spinner alone should not force parallel mode in legacy command.
    mocked = mocker.patch("tox.session.cmd.legacy.run_sequential", autospec=True)

    tox_project({"tox.ini": ""}).run("--parallel-no-spinner")

    mocked.assert_called_once()


def test_parallel_no_spinner_legacy_with_parallel(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    # --parallel-no-spinner combined with -p should still run parallel without spinner.
    mocked = mocker.patch.object(parallel, "execute", autospec=True)
    tox_project({"tox.ini": ""}).run("--parallel-no-spinner", "-p", "all")

    mocked.assert_called_once_with(
        mocker.ANY,
        max_workers=None,
        has_spinner=False,
        live=False,
    )


def test_parallel_list_dependencies(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({
        "tox.toml": """
        [env_run_base]
        skip_install = true
        commands = [["python", "-c", "print('ok')"]]
        """
    })
    result = proj.run("p", "-e", "py", "--list-dependencies")
    result.assert_success()
    assert "pip==" in result.out


def test_no_capture_with_parallel_fails(tox_project: ToxProjectCreator) -> None:
    ini = "[testenv]\npackage=skip\ncommands=python --version"
    tox_project({"tox.ini": ini}).run("p", "-e", "py", "--no-capture").assert_failed()


def test_no_capture_short_flag_with_parallel_fails(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python --version"}).run("p", "-e", "py", "-i")
    result.assert_failed()


def test_parallel_fail_fast_lets_running_finish(tox_project: ToxProjectCreator) -> None:
    # Documented contract: on fail fast, running environments finish; only pending ones are skipped.
    toml = dedent("""\
        env_list = ["a", "b"]
        [env_run_base]
        package = "skip"
        [env.a]
        commands = [["python", "-c", "raise SystemExit(7)"]]
        [env.b]
        commands = [["python", "-c", "import time, pathlib; time.sleep(2); pathlib.Path('done.txt').write_text('x')"]]
    """)
    project = tox_project({"tox.toml": toml})

    outcome = project.run("p", "-p", "2", "--fail-fast")

    outcome.assert_failed(code=7)
    assert (project.path / "done.txt").exists()
    assert "b: OK" in outcome.out


def test_parallel_spinner_stays_out_of_non_tty_output(tox_project: ToxProjectCreator) -> None:
    # Redirected output must hold plain text, not spinner control sequences.
    toml = dedent("""\
        env_list = ["a"]
        [env_run_base]
        package = "skip"
        commands = [["python", "-c", "print('hi')"]]
    """)

    outcome = tox_project({"tox.toml": toml}).run("p")

    outcome.assert_success()
    assert "\x1b[" not in outcome.out


def test_interrupt_logs_pkg_env_after_its_output_was_collected(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=wheel",
        "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
        "build.py": (demo_pkg_inline / "build.py").read_text(),
    })
    result = project.run("c", "-e", "py")
    result.assert_success()
    run_env, pkg_env = result.state.envs["py"], result.state.envs[".pkg"]
    for env in (run_env, pkg_env):
        with env.display_context(suspend=True):
            pass
    pkg_env.close_and_read_out_err()  # the run thread finished and collected the package output already

    run_env.interrupt()

    out, err = capfd.readouterr()
    assert "interrupt tox environment: .pkg" in out, out
    assert "Logging error" not in err, err
