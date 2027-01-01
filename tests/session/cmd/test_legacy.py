from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from virtualenv.create.creator import Creator
from virtualenv.discovery.py_info import PythonInfo
from virtualenv.run.session import Session

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tox.pytest import ToxProjectCreator


def test_legacy_env_name_matches_command(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    # An env selected via -e whose name matches a subcommand must not be parsed as that command.
    run_sequential = mocker.patch("tox.session.cmd.legacy.run_sequential", autospec=True, return_value=0)

    outcome = tox_project({"tox.toml": 'env_list = ["list"]'}).run("-e", "list")

    outcome.assert_success()
    assert run_sequential.call_count == 1
    assert outcome.state.conf.options.command == "legacy"
    assert list(outcome.state.conf.options.env) == ["list"]


def test_legacy_show_config(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    show_config = mocker.patch("tox.session.cmd.legacy.show_config", autospec=True)

    outcome = tox_project({"tox.ini": ""}).run("le", "--showconfig")

    assert show_config.call_count == 1
    assert outcome.state.conf.options.list_keys_only == []
    assert outcome.state.conf.options.show_core is True
    assert outcome.state.conf.options.config_format == "ini"
    assert outcome.state.conf.options.output_file is None


def test_legacy_show_config_with_env(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    show_config = mocker.patch("tox.session.cmd.legacy.show_config", autospec=True)

    outcome = tox_project({"tox.ini": ""}).run("le", "--showconfig", "-e", "py")

    assert show_config.call_count == 1
    assert outcome.state.conf.options.list_keys_only == []
    assert outcome.state.conf.options.show_core is False
    assert outcome.state.conf.options.config_format == "ini"
    assert outcome.state.conf.options.output_file is None


@pytest.mark.parametrize(
    ("args", "toxenv", "sections"),
    [
        pytest.param(("--showconfig",), "", ["[testenv:a]", "[tox]"], id="env-list-by-default"),
        pytest.param(("--help-ini",), "", ["[testenv:a]", "[tox]"], id="help-ini"),
        pytest.param(("--help-ini", "-a"), "", ["[testenv:a]", "[testenv:b]", "[tox]"], id="help-ini-all"),
        pytest.param(("--showconfig", "-l"), "", ["[testenv:a]"], id="default-list"),
        pytest.param(("--showconfig", "-a"), "", ["[testenv:a]", "[testenv:b]", "[tox]"], id="all-flag"),
        pytest.param(("--showconfig", "-a", "-e", "b"), "", ["[testenv:b]"], id="explicit-env-with-all"),
        pytest.param(("--showconfig", "-a"), "b", ["[testenv:b]"], id="toxenv-with-all"),
        pytest.param(("--showconfig", "-e", "b"), "", ["[testenv:b]"], id="explicit-env"),
        pytest.param(("--showconfig", "-e", "ALL"), "", ["[testenv:a]", "[testenv:b]", "[tox]"], id="explicit-all"),
        pytest.param(("--showconfig", "-l", "-e", "b"), "", ["[testenv:b]"], id="explicit-env-with-list"),
        pytest.param(("--showconfig",), "b", ["[testenv:b]"], id="toxenv"),
        pytest.param(("--showconfig", "-e", "a"), "b", ["[testenv:a]"], id="cli-overrides-toxenv"),
        pytest.param(("--showconfig", "-m", "extra"), "", ["[testenv:b]", "[tox]"], id="label"),
        pytest.param(("--showconfig", "-f", "b"), "", ["[testenv:b]", "[tox]"], id="factor"),
        pytest.param(("config",), "", ["[testenv:a]"], id="modern-config"),
    ],
)
def test_legacy_show_config_selection(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[str, ...],
    toxenv: str,
    sections: list[str],
) -> None:
    monkeypatch.setenv("TOXENV", toxenv)
    ini = "[tox]\nenv_list = a\nno_package = true\nlabels =\n    extra = b\n[testenv:a]\n[testenv:b]\n"
    outcome = tox_project({"tox.ini": ini}).run(*args)
    outcome.assert_success()
    assert [line for line in outcome.out.splitlines() if line.startswith("[")] == sections


@pytest.mark.parametrize("verbose", range(3))
def test_legacy_list_default(tox_project: ToxProjectCreator, mocker: MockerFixture, verbose: int) -> None:
    list_env = mocker.patch("tox.session.cmd.legacy.list_env", autospec=True)

    outcome = tox_project({"tox.ini": ""}).run("le", "-l", *(["-v"] * verbose))

    assert list_env.call_count == 1
    assert outcome.state.conf.options.list_no_description is (verbose < 1)
    assert outcome.state.conf.options.list_default_only is True
    assert outcome.state.conf.options.show_core is False


@pytest.mark.parametrize(
    "configuration",
    [
        pytest.param("", id="missing toxenv section"),
        pytest.param("[toxenv]", id="missing envlist"),
        pytest.param("[toxenv]\nenv_list=", id="empty envlist"),
    ],
)
def test_legacy_list_env_with_empty_or_missing_env_list(tox_project: ToxProjectCreator, configuration: str) -> None:
    # we want to stay backwards compatible with tox 3 and show no output
    outcome = tox_project({"tox.ini": configuration}).run("le", "-l")

    outcome.assert_success()
    assert not outcome.err
    assert not outcome.out


def test_legacy_list_env_with_no_tox_file(tox_project: ToxProjectCreator) -> None:
    project = tox_project({})
    outcome = project.run("le", "-l")
    outcome.assert_success()
    out = (
        "ROOT: No loadable tox.ini or setup.cfg or pyproject.toml or tox.toml found, assuming empty tox.ini at "
        f"{project.path}\n"
    )
    assert not outcome.err
    assert outcome.out == out


@pytest.mark.parametrize("verbose", range(3))
def test_legacy_list_all(tox_project: ToxProjectCreator, mocker: MockerFixture, verbose: int) -> None:
    list_env = mocker.patch("tox.session.cmd.legacy.list_env", autospec=True)

    outcome = tox_project({"tox.ini": ""}).run("le", "-a", *(["-v"] * verbose))

    assert list_env.call_count == 1
    assert outcome.state.conf.options.list_no_description is (verbose < 1)
    assert outcome.state.conf.options.list_default_only is False
    assert outcome.state.conf.options.show_core is False


@pytest.mark.parametrize(
    "args",
    [
        pytest.param((), id="empty"),
        pytest.param(("-e", "py"), id="select"),
    ],
)
def test_legacy_devenv(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    tmp_path: Path,
    args: tuple[str, ...],
) -> None:
    run_sequential = mocker.patch("tox.session.cmd.devenv.run_sequential", autospec=True)
    into = tmp_path / "b"

    outcome = tox_project({"tox.ini": ""}).run("le", "--devenv", str(into), *args)

    assert run_sequential.call_count == 1
    assert outcome.state.conf.options.devenv_path == into
    assert set(outcome.state.conf.options.env) == {"py"}


@pytest.mark.parametrize(
    "selector",
    [
        pytest.param(("-m", "dev_label"), id="label"),
        pytest.param(("-f", "dev"), id="factor"),
    ],
)
def test_legacy_devenv_rejects_label_or_factor(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    selector: tuple[str, str],
) -> None:
    into = tmp_path / "myvenv"
    ini = "[tox]\nenv_list = dev\nlabels =\n    dev_label = dev\n[testenv:dev]\npackage = skip\n"
    project = tox_project({"tox.ini": ini})
    outcome = project.run("le", "--devenv", str(into), *selector)
    outcome.assert_failed()
    assert "--devenv cannot be used with -m or -f" in outcome.out
    assert not into.exists()
    assert not (project.path / ".tox" / "dev").exists()


@pytest.mark.parametrize("env", [pytest.param((), id="default"), pytest.param(("-e", "py"), id="select")])
@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        pytest.param((), (["helper"], None, False, False), id="none"),
        pytest.param(("--pre",), (["helper"], "1", False, False), id="pre"),
        pytest.param(("--force-dep", "helper<2"), (["helper<2"], None, False, False), id="force-dep"),
        pytest.param(("--sitepackages",), (["helper"], None, True, False), id="sitepackages"),
        pytest.param(("--alwayscopy",), (["helper"], None, False, True), id="alwayscopy"),
    ],
)
def test_legacy_devenv_applies_legacy_flags(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    env: tuple[str, ...],
    flags: tuple[str, ...],
    expected: tuple[list[str], str | None, bool, bool],
) -> None:
    into = tmp_path / "b"
    project = tox_project({"tox.ini": "[tox]\nenv_list = a\nno_package = true\n[testenv]\ndeps = helper"})
    execute_calls = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    outcome = project.run("le", "--devenv", str(into), *env, *flags)

    outcome.assert_success()
    request = next(call[0][3] for call in execute_calls.call_args_list if call[0][3].run_id == "install_deps")
    conf = outcome.state.envs["py"].conf
    created = (request.cmd[5:], request.env.get("PIP_PRE"), conf["system_site_packages"], conf["always_copy"])
    assert created == expected
    assert (into / "pyvenv.cfg").is_file()
    assert not (project.path / ".tox" / "py" / "pyvenv.cfg").exists()


@pytest.mark.parametrize("package", ["editable-legacy", "skip", "wheel"])
def test_legacy_devenv_sitepackages_with_package(tox_project: ToxProjectCreator, tmp_path: Path, package: str) -> None:
    into = tmp_path / "b"
    project = tox_project({
        "tox.ini": f"[tox]\nenv_list = a\n[testenv]\npackage = {package}",
        "pyproject.toml": (
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n'
            '[project]\nname = "demo"\nversion = "1"\n'
        ),
        "demo.py": "",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("le", "--devenv", str(into), "-e", "py", "--sitepackages").assert_success()
    assert "include-system-site-packages = true" in (into / "pyvenv.cfg").read_text(encoding="utf-8")


def test_legacy_devenv_alwayscopy_copies_interpreter(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    into = tmp_path / "b"
    project = tox_project({"tox.ini": "[tox]\nenv_list = a\n[testenv]\npackage = skip"})

    project.run("le", "--devenv", str(into), "-e", "py", "--alwayscopy").assert_success()
    assert not any(path.is_symlink() for path in into.rglob("python*"))


def test_legacy_run_parallel(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    run_parallel = mocker.patch("tox.session.cmd.legacy.run_parallel", autospec=True)

    tox_project({"tox.ini": ""}).run("le", "-p", "all", "-e", "py")

    assert run_parallel.call_count == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("auto", 3, id="auto"),
        pytest.param("all", None, id="all"),
        pytest.param("2", 2, id="number"),
    ],
)
def test_legacy_parallel_from_env_var(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    expected: int | None,
) -> None:
    mocker.patch("tox.session.cmd.run.parallel.auto_detect_cpus", autospec=True, return_value=3)
    run_parallel = mocker.patch("tox.session.cmd.legacy.run_parallel", autospec=True, return_value=0)
    monkeypatch.setenv("TOX_PARALLEL", value)

    outcome = tox_project({"tox.ini": ""}).run("le", "-e", "py")

    assert (run_parallel.call_count, outcome.state.conf.options.parallel) == (1, expected)


def test_legacy_parallel_from_env_var_off(
    tox_project: ToxProjectCreator, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_sequential = mocker.patch("tox.session.cmd.legacy.run_sequential", autospec=True, return_value=0)
    monkeypatch.setenv("TOX_PARALLEL", "0")

    outcome = tox_project({"tox.ini": ""}).run("le", "-e", "py")

    assert (run_sequential.call_count, outcome.state.conf.options.parallel) == (1, 0)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        pytest.param("-2", "value must be positive, is -2", id="negative"),
        pytest.param("true", "value must be a positive number, is 'true'", id="not-a-number"),
        pytest.param("--password=hunter2", "value must be a positive number, is '--password=****", id="secret-masked"),
    ],
)
def test_legacy_parallel_from_env_var_rejected(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, value: str, message: str
) -> None:
    monkeypatch.setenv("TOX_PARALLEL", value)

    outcome = tox_project({"tox.ini": ""}).run("le", "-e", "py")

    outcome.assert_failed(code=2)
    assert (f"argument -p/--parallel: {message}" in outcome.err, "hunter2" in outcome.out + outcome.err) == (
        True,
        False,
    )


def test_legacy_parallel_from_user_config(
    tox_project: ToxProjectCreator, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mocker.patch("tox.session.cmd.run.parallel.auto_detect_cpus", autospec=True, return_value=3)
    run_parallel = mocker.patch("tox.session.cmd.legacy.run_parallel", autospec=True, return_value=0)
    config_file = tmp_path / "user.ini"
    config_file.write_text("[tox]\nparallel = auto\n", encoding="utf-8")
    monkeypatch.setenv("TOX_USER_CONFIG_FILE", str(config_file))

    outcome = tox_project({"tox.ini": ""}).run("le", "-e", "py")

    assert (run_parallel.call_count, outcome.state.conf.options.parallel) == (1, 3)


def test_legacy_run_sequential(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    run_sequential = mocker.patch("tox.session.cmd.legacy.run_sequential", autospec=True)

    tox_project({"tox.ini": ""}).run("le", "-e", "py")

    assert run_sequential.call_count == 1


def test_legacy_run_sequential_ci(
    tox_project: ToxProjectCreator, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Test legacy run sequential in CI by default.
    run_sequential = mocker.patch("tox.session.cmd.legacy.run_sequential", autospec=True)
    monkeypatch.setenv("CI", "1")

    tox_project({"tox.ini": ""}).run("le", "-e", "py")

    assert run_sequential.call_count == 1


def test_legacy_no_spinner_does_not_suppress_output(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOX_PARALLEL_NO_SPINNER", "1")
    ini = "[testenv]\npackage=skip\ncommands=python -c 'print(\"hello-from-env\")'"
    result = tox_project({"tox.ini": ini}).run("le", "-e", "py")
    result.assert_success()
    assert "hello-from-env" in result.out


def test_legacy_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("le", "-h").assert_success()


def test_legacy_cli_flags(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    session = mocker.create_autospec(
        Session,
        instance=True,
        creator=mocker.create_autospec(
            Creator,
            instance=True,
            bin_dir="bin",
            script_dir="bin",
            interpreter=mocker.create_autospec(
                PythonInfo, instance=True, version_info=SimpleNamespace(), marker_environment={}
            ),
        ),
    )

    interpreter = session.creator.interpreter
    interpreter.system_executable = "I"
    interpreter.implementation = "CPython"
    interpreter.version = "3.14.0"
    interpreter.architecture = 64
    interpreter.platform = "darwin"
    interpreter.free_threaded = False
    interpreter.debug_build = False
    interpreter.version_info.major = 3
    interpreter.version_info.minor = 14
    interpreter.version_info.micro = 0
    interpreter.version_info.releaselevel = "final"
    interpreter.version_info.serial = 0
    virtualenv_session = mocker.patch(
        "tox.tox_env.python.virtual_env.api.session_via_cli", autospec=True, return_value=session
    )
    proj = tox_project({"tox.ini": "[testenv]\ndeps = p>6\n c\n -rr.txt\npackage=skip\nset_env = PIP_PRE = 0"})
    (proj.path / "r.txt").write_text("d")
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    args = ["--pre", "--force-dep", "p<1", "--force-dep", "b>2", "--sitepackages", "--alwayscopy"]
    proj.run("le", "-e", "py", *args).assert_success()

    calls = [(i[0][0].conf.name, i[0][3].run_id, i[0][3].cmd[5:]) for i in execute_calls.call_args_list]
    assert calls[0] == ("py", "install_deps", ["c", "p<1", "-r", "r.txt", "b>2"])
    assert {call[0][3].env["PIP_PRE"] for call in execute_calls.call_args_list if call[0][0].name == "py"} == {"1"}
    assert len(virtualenv_session.call_args_list) == 1
    v_env = virtualenv_session.call_args_list[0][1]["env"]
    assert (v_env["VIRTUALENV_SYSTEM_SITE_PACKAGES"], v_env["VIRTUALENV_COPIES"]) == ("True", "True")


def test_legacy_force_dep_matches_normalized_name(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\ndeps = Typing_Extensions>=4\npackage=skip"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("le", "-e", "py", "--force-dep", "typing-extensions<4.10").assert_success()

    install = next(i[0][3].cmd for i in execute_calls.call_args_list if i[0][3].run_id == "install_deps")
    assert install[5:] == ["typing-extensions<4.10"]


@pytest.mark.parametrize(
    ("deps", "expected"),
    [
        pytest.param(["app", "--only-binary helper"], ["app", "--only-binary", "helper", "helper<2"], id="only-binary"),
        pytest.param(["app", "--no-binary helper"], ["app", "--no-binary", "helper", "helper<2"], id="no-binary"),
        pytest.param(["app", "-f helper"], ["app", "-f", "helper", "helper<2"], id="find-links"),
        pytest.param(
            ["app", "--trusted-host helper"], ["app", "--trusted-host", "helper", "helper<2"], id="trusted-host"
        ),
        pytest.param(["app", "-e helper"], ["app", "-e", "helper", "helper<2"], id="editable"),
        pytest.param(
            ["https://example.invalid/app-1.0.tar.gz", "--only-binary helper"],
            ["https://example.invalid/app-1.0.tar.gz", "--only-binary", "helper", "helper<2"],
            id="url",
        ),
        pytest.param(["-e helper", "helper>=1"], ["helper<2", "-e", "helper"], id="listed-after-editable"),
        pytest.param(
            ["helper>=1", "--only-binary helper"], ["helper<2", "--only-binary", "helper"], id="listed-with-option"
        ),
        pytest.param(["--pre", "helper>=1"], ["helper<2", "--pre"], id="option-before-requirement"),
        pytest.param(["helper", "helper>=1"], ["helper<2", "helper<2"], id="listed-twice"),
    ],
)
def test_legacy_force_dep_replaces_requirements_only(
    tox_project: ToxProjectCreator, deps: list[str], expected: list[str]
) -> None:
    deps_lines = "\n    ".join(deps)
    proj = tox_project({"tox.ini": f"[testenv]\npackage = skip\ndeps =\n    {deps_lines}"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("le", "-e", "py", "--force-dep", "helper<2").assert_success()

    install = next(i[0][3].cmd for i in execute_calls.call_args_list if i[0][3].run_id == "install_deps")
    assert install[5:] == expected
