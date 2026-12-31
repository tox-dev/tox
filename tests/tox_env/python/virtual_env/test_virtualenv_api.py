from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from virtualenv import __version__ as virtualenv_version
from virtualenv import session_via_cli
from virtualenv.config.cli.parser import VirtualEnvOptions
from virtualenv.create.creator import Creator
from virtualenv.discovery.py_info import PythonInfo
from virtualenv.util.subprocess import LogCmd

from tox.report import HandledError
from tox.tox_env.errors import Fail
from tox.tox_env.python.virtual_env.api import VirtualEnv
from tox.tox_env.python.virtual_env.subprocess_adapter import ensure_bootstrap

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from pytest_mock import MockerFixture, MockType

    from tox.execute import ExecuteRequest
    from tox.pytest import MonkeyPatch, ToxProject, ToxProjectCreator, ToxRunOutcome


@pytest.fixture
def virtualenv_opt(monkeypatch: MonkeyPatch, mocker: MockerFixture) -> VirtualEnvOptions:
    for key in os.environ:
        if key.startswith("VIRTUALENV_"):  # pragma: no cover  # setup not built by tests
            monkeypatch.delenv(key)  # pragma: no cover  # setup not built by tests
    opts = VirtualEnvOptions()
    mocker.patch(
        "tox.tox_env.python.virtual_env.api.session_via_cli",
        autospec=True,
        # side_effect signature fixed by session_via_cli
        side_effect=lambda args, options, setup_logging, env: session_via_cli(  # ruff:ignore[unused-lambda-parameter]
            args,
            opts,
            setup_logging,
            env,
        ),
    )
    return opts


def test_virtualenv_default_settings(tox_project: ToxProjectCreator, virtualenv_opt: VirtualEnvOptions) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    result = proj.run("r", "-e", "py3", "--discover", sys.executable, str(proj.path / "a"))
    result.assert_success()

    conf = result.env_conf("py3")
    assert conf["system_site_packages"] is False
    assert conf["always_copy"] is False
    assert conf["download"] is False

    assert virtualenv_opt.clear is False
    assert virtualenv_opt.system_site is False
    assert virtualenv_opt.download is False
    assert virtualenv_opt.no_periodic_update is True
    assert virtualenv_opt.copies is False
    # Older virtualenv parsers retain <0 and append candidates on each parsing pass.
    assert list(dict.fromkeys(spec for spec in virtualenv_opt.python if spec != "<0")) == ["py3"]
    assert list(dict.fromkeys(virtualenv_opt.try_first_with)) == [str(sys.executable), str(proj.path / "a")]


@pytest.mark.parametrize(
    ("variable", "key"),
    [
        ("VIRTUALENV_SYSTEM_SITE_PACKAGES", "system_site_packages"),
        ("VIRTUALENV_DOWNLOAD", "download"),
        ("VIRTUALENV_COPIES", "always_copy"),
        ("VIRTUALENV_ALWAYS_COPY", "always_copy"),
    ],
)
def test_invalid_virtualenv_boolean_default(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, variable: str, key: str
) -> None:
    monkeypatch.delenv("VIRTUALENV_COPIES", raising=False)
    monkeypatch.delenv("VIRTUALENV_ALWAYS_COPY", raising=False)
    monkeypatch.setenv(variable, "secret-invalid-value")
    project = tox_project({"tox.ini": "[testenv]\npackage = skip\n"})
    result = project.run("r", "-e", "py")
    result.assert_failed(code=1)
    assert f"{variable} must be a boolean" in result.out
    assert "secret-invalid-value" not in result.out
    assert "Traceback" not in result.out
    assert not (project.path / ".tox" / "py").exists()

    result = project.run("c", "-e", "py", "-k", key, "--format", "json", raise_on_config_fail=False)
    result.assert_failed(code=-1)
    error = json.loads(result.out)["env"]["py"][key]["error"]
    assert f"{variable} must be a boolean" in error
    assert "secret-invalid-value" not in result.out


@pytest.mark.parametrize(
    ("variable", "key"),
    [
        ("VIRTUALENV_SYSTEM_SITE_PACKAGES", "system_site_packages"),
        ("VIRTUALENV_DOWNLOAD", "download"),
        ("VIRTUALENV_COPIES", "always_copy"),
        ("VIRTUALENV_ALWAYS_COPY", "always_copy"),
    ],
)
@pytest.mark.parametrize(("value", "expected"), [(" YES ", True), ("off", False), ("", False)])
def test_virtualenv_boolean_default(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, variable: str, key: str, value: str, *, expected: bool
) -> None:
    monkeypatch.delenv("VIRTUALENV_COPIES", raising=False)
    monkeypatch.delenv("VIRTUALENV_ALWAYS_COPY", raising=False)
    monkeypatch.setenv(variable, value)
    result = tox_project({"tox.ini": "[testenv]\npackage = skip\n"}).run("c", "-e", "py", "-k", key)
    result.assert_success()
    assert result.env_conf("py")[key] is expected


@pytest.mark.parametrize(
    ("variable", "key"),
    [
        ("VIRTUALENV_SYSTEM_SITE_PACKAGES", "system_site_packages"),
        ("VIRTUALENV_DOWNLOAD", "download"),
        ("VIRTUALENV_COPIES", "always_copy"),
        ("VIRTUALENV_ALWAYS_COPY", "always_copy"),
    ],
)
def test_virtualenv_boolean_explicit_config_and_lazy_default(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, variable: str, key: str
) -> None:
    monkeypatch.setenv(variable, "invalid")
    project = tox_project({"tox.ini": f"[testenv]\npackage = skip\n{key} = true\n"})
    result = project.run("c", "-e", "py", "-k", key)
    result.assert_success()
    assert result.env_conf("py")[key] is True
    project = tox_project({"tox.ini": "[testenv]\npackage = skip\n"})
    project.run("c", "-e", "py", "-k", "package").assert_success()


def test_virtualenv_copies_takes_priority(tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("VIRTUALENV_COPIES", "yes")
    monkeypatch.setenv("VIRTUALENV_ALWAYS_COPY", "invalid")
    result = tox_project({"tox.ini": "[testenv]\npackage = skip\n"}).run("c", "-e", "py", "-k", "always_copy")
    result.assert_success()
    assert result.env_conf("py")["always_copy"] is True


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("PYTHONPATH", id="uppercase"),
        pytest.param(
            "PythonPath",
            id="windows-case",
            marks=pytest.mark.skipif(
                sys.platform != "win32", reason="Windows environment variables are case-insensitive"
            ),
        ),
    ],
)
def test_discovery_pythonpath_uses_tox_root(tox_project: ToxProjectCreator, tmp_path: Path, key: str) -> None:
    project = tox_project({
        "tox.toml": f"""\
tox_root = "project"
[env.py]
set_env.{key} = "src{{:}}{{:}}shared{{:}}{{tox_root}}/lib"
"""
    })
    result = project.run("c", "-c", str(project.path), "-e", "py", "-k", "env_name", from_cwd=tmp_path)
    result.assert_success()
    env = result.state.envs["py"]
    assert isinstance(env, VirtualEnv)

    root = project.path / "project"
    assert env.virtualenv_env_vars()[key].split(os.pathsep) == [
        str(root / "src"),
        str(root),
        str(root / "shared"),
        str(root / "lib"),
    ]
    assert env.environment_variables[key].split(os.pathsep)[:3] == ["src", "", "shared"]


@pytest.mark.parametrize("value", [pytest.param("src", id="relative"), pytest.param("", id="empty")])
def test_discovery_passed_pythonpath(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("PYTHONPATH", value)
    project = tox_project({"tox.toml": '[env.py]\npass_env = ["PYTHONPATH"]\n'})

    result = project.run("c", "-e", "py", "-k", "env_name")
    result.assert_success()
    env = result.state.envs["py"]
    assert isinstance(env, VirtualEnv)
    assert (env.virtualenv_env_vars()["PYTHONPATH"], env.environment_variables["PYTHONPATH"]) == (
        value and str(project.path / value),
        value,
    )


def test_discovery_pythonpath_unrepresentable_root(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project = tox_project({
        "tox.toml": f"""\
tox_root = "app{os.pathsep}release"
work_dir = "{tmp_path.as_posix()}/work"
[env.py]
set_env.PYTHONPATH = "src"
"""
    })

    result = project.run("c", "-e", "py", "-k", "env_python", raise_on_config_fail=False)

    result.assert_failed()
    assert f"Cannot resolve PYTHONPATH entry 1: use a tox_root without {os.pathsep!r}." in result.out


@pytest.mark.skipif(sys.platform != "win32", reason="Windows drive-relative paths")
def test_discovery_drive_relative_pythonpath(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    drive = next(drive for drive in ("C:", "D:") if drive != tmp_path.drive.upper())
    project = tox_project({"tox.toml": f'[env.py]\nset_env.PYTHONPATH = "src{{:}}{drive}lib"\n'})

    result = project.run("c", "-e", "py", "-k", "env_python", raise_on_config_fail=False)

    result.assert_failed()
    assert "PYTHONPATH entry 2 is relative to another drive. Use an absolute path." in result.out


def test_virtualenv_flipped_settings(
    tox_project: ToxProjectCreator,
    virtualenv_opt: VirtualEnvOptions,
    monkeypatch: MonkeyPatch,
) -> None:
    proj = tox_project(
        {"tox.ini": "[testenv]\npackage=skip\nsystem_site_packages=True\nalways_copy=True\ndownload=True"},
    )
    monkeypatch.setenv("VIRTUALENV_CLEAR", "0")

    result = proj.run("r", "-e", "py3")
    result.assert_success()

    conf = result.env_conf("py3")
    assert conf["system_site_packages"] is True
    assert conf["always_copy"] is True
    assert conf["download"] is True

    assert virtualenv_opt.clear is False
    assert virtualenv_opt.system_site is True
    assert virtualenv_opt.download is True
    assert virtualenv_opt.copies is True
    assert list(dict.fromkeys(spec for spec in virtualenv_opt.python if spec != "<0")) == ["py3"]


def test_virtualenv_discover_paths_override_ini(
    tox_project: ToxProjectCreator, virtualenv_opt: VirtualEnvOptions, monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / "virtualenv.ini"
    config.write_text("[virtualenv]\ntry-first-with = from-ini\n")
    monkeypatch.setenv("VIRTUALENV_CONFIG_FILE", str(config))
    paths = [f"first{os.pathsep}path", "second,path", sys.executable]

    tox_project({"tox.ini": "[testenv]\npackage=skip"}).run("r", "-e", "py", "--discover", *paths).assert_success()
    assert list(dict.fromkeys(virtualenv_opt.try_first_with)) == paths


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        pytest.param("False", "True", "added system_site_packages=True", id="enable"),
        pytest.param("True", "False", "removed system_site_packages=True", id="disable"),
    ],
)
def test_virtualenv_system_site_packages_change_recreates(
    tox_project: ToxProjectCreator, first: str, second: str, reason: str
) -> None:
    proj = tox_project({"tox.ini": f"[testenv]\npackage=skip\nsystem_site_packages={first}"})
    proj.run("r", "-e", "py").assert_success()

    (proj.path / "tox.ini").write_text(f"[testenv]\npackage=skip\nsystem_site_packages={second}\n")
    result = proj.run("r", "-e", "py")

    result.assert_success()
    assert f"recreate env because python {reason}" in result.out
    # virtualenv writes this only while creating the environment
    cfg: Final[str] = (proj.path / ".tox" / "py" / "pyvenv.cfg").read_text()
    assert f"include-system-site-packages = {second.lower()}" in cfg


@pytest.mark.parametrize(
    ("setting", "key"),
    [
        pytest.param("always_copy", "always_copy", id="always-copy"),
        pytest.param("download", "download", id="download"),
        pytest.param("set_env=VIRTUALENV_COPIES", "always_copy", id="copies-env"),
        pytest.param("set_env=VIRTUALENV_ALWAYS_COPY", "always_copy", id="always-copy-env"),
        pytest.param("set_env=VIRTUALENV_DOWNLOAD", "download", id="download-env"),
    ],
)
@pytest.mark.parametrize(
    ("first", "second", "change"),
    [pytest.param("False", "True", "added", id="enable"), pytest.param("True", "False", "removed", id="disable")],
)
def test_virtualenv_creation_setting_change_recreates(
    tox_project: ToxProjectCreator, setting: str, key: str, first: str, second: str, change: str
) -> None:
    config = f"[testenv]\npackage=skip\ndisallow_pass_env=VIRTUALENV_COPIES\n{setting}="
    proj = tox_project({"tox.ini": config + first})
    proj.run("r", "-e", "py").assert_success()
    marker = proj.path / ".tox" / "py" / "marker"
    marker.touch()

    (proj.path / "tox.ini").write_text(config + second)
    result = proj.run("r", "-e", "py")

    result.assert_success()
    assert f"recreate env because python {change} {key}=True" in result.out
    assert not marker.exists()


def test_virtualenv_moved_env_dir_recreates(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    proj.run("r", "-e", "py").assert_success()
    moved = tmp_path / "moved"
    proj.path.rename(moved)
    result = proj.run("r", "-e", "py", from_cwd=moved)

    result.assert_success()
    assert "recreate env because python changed env_dir=" in result.out


def test_virtualenv_equivalent_env_dir_reused(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip", "sub": {}})
    proj.run("r", "-e", "py").assert_success()
    marker = proj.path / ".tox" / "py" / "marker"
    marker.touch()

    proj.run("r", "-e", "py", "-x", "testenv.env_dir=sub/../.tox/py").assert_success()

    assert marker.is_file()


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        pytest.param("0", "1", "added system_site_packages=True", id="enable"),
        pytest.param("1", "0", "removed system_site_packages=True", id="disable"),
    ],
)
def test_virtualenv_system_site_packages_env_change_recreates(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, first: str, second: str, reason: str
) -> None:
    # the config key stays unset, so the value comes from VIRTUALENV_SYSTEM_SITE_PACKAGES alone
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    monkeypatch.setenv("VIRTUALENV_SYSTEM_SITE_PACKAGES", first)
    proj.run("r", "-e", "py").assert_success()
    cfg_path: Final[Path] = proj.path / ".tox" / "py" / "pyvenv.cfg"
    assert f"include-system-site-packages = {str(first == '1').lower()}" in cfg_path.read_text()

    monkeypatch.setenv("VIRTUALENV_SYSTEM_SITE_PACKAGES", second)
    result = proj.run("r", "-e", "py")

    result.assert_success()
    assert f"recreate env because python {reason}" in result.out
    assert f"include-system-site-packages = {str(second == '1').lower()}" in cfg_path.read_text()


def test_virtualenv_reuses_cache_without_creation_settings(tox_project: ToxProjectCreator) -> None:
    config = "[testenv]\npackage=skip\nsystem_site_packages=False\nalways_copy=False\ndownload=False"
    proj = tox_project({"tox.ini": config})
    proj.run("r", "-e", "py").assert_success()
    env = proj.path / ".tox" / "py"
    cached = json.loads((env / ".tox-info.json").read_text())
    assert {"system_site_packages", "always_copy", "download"}.isdisjoint(cached["Python"])
    marker = env / "marker"
    marker.touch()

    proj.run("r", "-e", "py").assert_success()
    assert marker.is_file()


def test_virtualenv_base_python_entries_whole_and_in_order(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    monkeypatch: MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIRTUALENV_PYTHON", "from-env")
    get_interpreter: Final[MockType] = mocker.patch(
        "virtualenv.discovery.builtin.get_interpreter", autospec=True, return_value=None
    )
    base_python: Final[list[str]] = [f"first{os.pathsep}a", "second,b", ">=3.99,<4"]
    proj: Final[ToxProject] = tox_project({
        "tox.toml": f"[env_run_base]\npackage = 'skip'\nbase_python = {base_python}"
    })

    result: Final[ToxRunOutcome] = proj.run("r", "-e", "py")

    result.assert_failed()
    assert [call.args for call in get_interpreter.call_args_list if call.args[0] != "<0"] == [
        (spec, []) for spec in base_python
    ]


def test_virtualenv_config_file_cannot_override_base_python(
    tox_project: ToxProjectCreator,
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
) -> None:
    config: Final[Path] = tmp_path / "virtualenv.ini"
    config.write_text(f"[virtualenv]\npython = {sys.executable}\n")
    monkeypatch.setenv("VIRTUALENV_CONFIG_FILE", str(config))
    result: Final[ToxRunOutcome] = tox_project({"tox.ini": "[testenv]\npackage=skip\nbase_python=python3.99"}).run(
        "r", "-e", "py"
    )

    result.assert_failed()
    assert "could not find python interpreter matching any of the specs python3.99" in result.out


def test_virtualenv_env_ignored_if_set(
    tox_project: ToxProjectCreator,
    virtualenv_opt: VirtualEnvOptions,
    monkeypatch: MonkeyPatch,
) -> None:
    ini = "[testenv]\npackage=skip\nsystem_site_packages=True\nalways_copy=True\ndownload=True"
    proj = tox_project({"tox.ini": ini})
    monkeypatch.setenv("VIRTUALENV_COPIES", "0")
    monkeypatch.setenv("VIRTUALENV_DOWNLOAD", "0")
    monkeypatch.setenv("VIRTUALENV_SYSTEM_SITE_PACKAGES", "0")
    run_and_check_set(proj, virtualenv_opt)


def run_and_check_set(proj: ToxProject, virtualenv_opt: VirtualEnvOptions) -> None:
    result = proj.run("r", "-e", "py")
    result.assert_success()
    conf = result.env_conf("py")
    assert conf["system_site_packages"] is True
    assert conf["always_copy"] is True
    assert conf["download"] is True
    assert virtualenv_opt.system_site is True
    assert virtualenv_opt.download is True
    assert virtualenv_opt.copies is True


def test_virtualenv_env_used_if_not_set(
    tox_project: ToxProjectCreator,
    virtualenv_opt: VirtualEnvOptions,
    monkeypatch: MonkeyPatch,
) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    monkeypatch.setenv("VIRTUALENV_COPIES", "1")
    monkeypatch.setenv("VIRTUALENV_DOWNLOAD", "1")
    monkeypatch.setenv("VIRTUALENV_SYSTEM_SITE_PACKAGES", "1")
    run_and_check_set(proj, virtualenv_opt)


def test_honor_set_env_for_clear_periodic_update(
    tox_project: ToxProjectCreator,
    virtualenv_opt: VirtualEnvOptions,
) -> None:
    ini = "[testenv]\npackage=skip\nset_env=\n  VIRTUALENV_CLEAR=0\n  VIRTUALENV_NO_PERIODIC_UPDATE=0"
    tox_project({"tox.ini": ini}).run("r", "-e", "py").assert_success()

    assert virtualenv_opt.clear is False
    assert virtualenv_opt.no_periodic_update is False


def test_recreate_when_virtualenv_changes(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    proj.run("r")

    from tox.tox_env.python.virtual_env import api  # ruff:ignore[import-outside-top-level]  # deferred import

    mocker.patch.object(api, "virtualenv_version", "1.0")
    result = proj.run("r")
    assert f"recreate env because python changed virtualenv version='{virtualenv_version}'->'1.0'" in result.out
    assert "remove tox env folder" in result.out


@pytest.mark.parametrize(
    ("on", "options"),
    [pytest.param(True, ["--pre"], id="pre"), pytest.param(False, [], id="stable")],
)
@pytest.mark.parametrize(
    "install_command",
    [
        pytest.param("", id="default"),
        pytest.param("install_command=python -I -m pip install {opts} {packages}", id="custom"),
    ],
)
def test_pip_pre(tox_project: ToxProjectCreator, on: bool, options: list[str], install_command: str) -> None:
    proj: Final[ToxProject] = tox_project({
        "tox.ini": f"[testenv]\npackage=skip\npip_pre={on}\ndeps=magic\n{install_command}",
    })
    execute_calls: Final[MockType] = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "-e", "py").assert_success()
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", *options, "magic"]


def test_install_command_no_packages(tox_project: ToxProjectCreator, disable_pip_pypi_access: tuple[str, str]) -> None:
    install_cmd = "python -m pip install -i {env:PIP_INDEX_URL}"
    proj = tox_project({"tox.ini": f"[testenv]\npackage=skip\ninstall_command={install_cmd}\npip_pre=true\ndeps=magic"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    request: ExecuteRequest = execute_calls.call_args[0][3]
    found_cmd = request.cmd
    assert found_cmd == ["python", "-m", "pip", "install", "-i", disable_pip_pypi_access[0], "--pre", "magic"]


@pytest.mark.slow
def test_list_dependencies_command(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": f"[testenv]\npackage=skip\nlist_dependencies_command={'python -m pip freeze'}"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--result-json", str(proj.path / "out.json")).assert_success()
    request: ExecuteRequest = execute_calls.call_args[0][3]
    assert request.cmd == ["python", "-m", "pip", "freeze"]


def test_freeze_lists_only_installed_packages(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=skip\nsetenv=PYTHONPATH={tox_root}/other",
        "local_tree-1.dist-info": {"METADATA": "Metadata-Version: 2.1\nName: local-tree\nVersion: 1\n"},
        "other": {"local_path-1.dist-info": {"METADATA": "Metadata-Version: 2.1\nName: local-path\nVersion: 1\n"}},
    })
    journal = project.path / "out.json"
    project.run("r", "-e", "py", "--result-json", str(journal)).assert_success()
    packages = json.loads(journal.read_text())["testenvs"]["py"]["installed_packages"]
    assert any(package.startswith("pip==") for package in packages)
    assert {"local-tree==1", "local-path==1"}.isdisjoint(packages)


def test_posargs_colon_in_inactive_env_does_not_crash(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
            env_list = ["hello"]

            [env.hello]
            package = "skip"
            commands = [["python", "-c", "print('ok')"]]

            [env.dev]
            env_dir = "{posargs:venv}"
            package = "editable"
            commands = [["python", "-c", "print('dev')"]]
        """,
    })
    outcome = project.run("r", "-e", "hello", "--", "x:y")
    outcome.assert_success()
    assert "ok" in outcome.out


def test_env_site_packages_dir_plat(tox_project: ToxProjectCreator) -> None:
    toml = """\
[env_run_base]
package = "skip"
commands = [["python", "-c", "print('ok')"]]
"""
    result = tox_project({"tox.toml": toml}).run("c", "-e", "py", "-k", "env_site_packages_dir_plat")
    result.assert_success()
    assert "site-packages" in result.out


def test_pip_user_disabled(tox_project: ToxProjectCreator) -> None:
    proj = tox_project(
        {
            "tox.toml": """
                [env_run_base]
                package = "skip"
                commands = [
                    ["python", "-c", "import os; print('PIP_USER=' + os.environ.get('PIP_USER', 'NOT_SET'))"]
                ]
            """,
        },
    )
    result = proj.run("r", "-e", "py")
    result.assert_success()
    assert "PIP_USER=0" in result.out


def test_pip_seeder_debug_redacts_secret_env_vars(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    value: Final[str] = "s3cr3t-value"
    monkeypatch.setenv("VIRTUALENV_SEEDER", "pip")
    monkeypatch.setenv("DEPLOY_TOKEN", value)
    monkeypatch.setenv("VISIBLE", "public-value")
    # virtualenv 21.19 logs only names, so check the values on the log record.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(logging.getLogger("virtualenv.seed.embed.pip_invoke"), "handlers", [caplog.handler])
    result: Final[ToxRunOutcome] = tox_project(
        {"tox.toml": '[env_run_base]\npackage = "skip"\npass_env = ["DEPLOY_TOKEN", "VISIBLE"]'},
    ).run("r", "-e", "py", "-vv")

    result.assert_success()
    record = next(record for record in caplog.records if "pip seed by running:" in record.getMessage())
    seeder_line: Final[str] = record.getMessage()
    assert seeder_line in result.out
    assert "'DEPLOY_TOKEN'" in seeder_line
    assert "'VISIBLE'" in seeder_line
    assert value not in result.out
    assert isinstance(record.args, tuple)
    (command,) = record.args
    assert isinstance(command, LogCmd)
    assert command.env is not None
    assert (command.env["DEPLOY_TOKEN"], command.env["VISIBLE"]) == ("************", "public-value")


@pytest.mark.parametrize(
    ("var", "substitution", "expected_fragment"),
    [
        pytest.param("COVERAGE_SRC", "{env_site_packages_dir}", "site-packages", id="env_site_packages_dir"),
        pytest.param("MY_BIN", "{env_bin_dir}", "Scripts" if sys.platform == "win32" else "bin", id="env_bin_dir"),
        pytest.param("MY_PYTHON", "{env_python}", "python", id="env_python"),
    ],
)
def test_set_env_lazy_constant_no_circular_dependency(
    tox_project: ToxProjectCreator,
    var: str,
    substitution: str,
    expected_fragment: str,
) -> None:
    proj = tox_project(
        {
            "tox.toml": f"""\
[env_run_base]
package = "skip"
set_env.{var} = "{substitution}"
commands = [["python", "-c", "print('ok')"]]
""",
        },
    )
    result = proj.run("c", "-e", "py", "-k", "set_env")
    result.assert_success()
    assert f"{var}=" in result.out
    assert expected_fragment in result.out


def test_get_python_returns_none_when_system_executable_missing(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(
        VirtualEnv,
        "creator",
        new_callable=mocker.PropertyMock,
        return_value=mocker.create_autospec(
            Creator,
            instance=True,
            interpreter=mocker.create_autospec(PythonInfo, instance=True, system_executable=None),
        ),
    )
    result = tox_project({"tox.ini": "[testenv]\npackage=skip\nbase_python=missing-interp"}).run("r")
    result.assert_failed()
    assert "could not find python interpreter" in result.out


def test_get_virtualenv_py_info_raises_on_none(mocker: MockerFixture) -> None:
    mocker.patch("virtualenv.discovery.cached_py_info.from_exe", autospec=True, return_value=None)
    with pytest.raises(RuntimeError, match="could not query python information for"):
        VirtualEnv.get_virtualenv_py_info(Path("/no/such/python"))


def test_missing_interpreter_discovered_once(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    session_via_cli_mock = mocker.patch(
        "tox.tox_env.python.virtual_env.api.session_via_cli", autospec=True, wraps=session_via_cli
    )
    project = tox_project({"tox.ini": "[testenv]\npackage=skip\nbase_python=missing-interp"})
    result = project.run("c", "-e", "py", raise_on_config_fail=False)
    assert "env_bin_dir = # Exception: NoInterpreter(['missing-interp'])" in result.out
    assert session_via_cli_mock.call_count == 1


def test_env_bin_dir_reports_invalid_set_env(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[testenv]\npackage=skip\nset_env=INVALID"}).run(
        "c", "-e", "py", "-k", "env_bin_dir", raise_on_config_fail=False
    )
    result.assert_failed()
    assert "failed to load py.set_env: invalid line in set_env, expected KEY=VALUE" in result.out


@pytest.mark.slow
@pytest.mark.timeout(120)
def test_env_bin_dir_preserves_bootstrap_error(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    project = tox_project({
        "tox.ini": "[testenv]\npackage=skip\nvirtualenv_spec=virtualenv==9999999\nset_env=BIN={env_bin_dir}",
    })
    result = project.run("r")
    result.assert_failed(code=1)
    assert "failed to install virtualenv==9999999 into bootstrap env" in result.out


def test_bootstrap_failure_allows_retry(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    mocker.patch(
        "tox.tox_env.python.virtual_env.api.ensure_bootstrap",
        autospec=ensure_bootstrap,
        side_effect=[Fail("temporary bootstrap failure"), Path(sys.executable)],
    )
    project = tox_project({
        "tox.toml": dedent("""\
            [env_run_base]
            package = "skip"
            virtualenv_spec = "virtualenv<20.22.0"
            """),
    })
    result = project.run("c", "-e", "py", "-k", "package")
    result.assert_success()
    tox_env = result.state.envs["py"]
    assert isinstance(tox_env, VirtualEnv)
    with pytest.raises(Fail, match="temporary bootstrap failure"):
        tox_env.create_python_env()
    tox_env.create_python_env()
    assert tox_env.env_python().is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions")
def test_bootstrap_refuses_work_dir_changeable_by_other_account(
    tox_project: ToxProjectCreator, tmp_path: Path, mocker: MockerFixture
) -> None:
    mocker.patch(
        "tox.tox_env.python.virtual_env.api.get_interpreter",
        autospec=True,
        return_value=mocker.create_autospec(
            PythonInfo, instance=True, system_executable=sys.executable, marker_environment={}
        ),
    )
    ensure_bootstrap = mocker.patch("tox.tox_env.python.virtual_env.api.ensure_bootstrap", autospec=True)
    work_dir: Final[Path] = tmp_path / "shared"
    work_dir.mkdir()
    work_dir.chmod(0o777)
    project: Final[ToxProject] = tox_project({
        "tox.toml": dedent("""\
            [env_run_base]
            package = "skip"
            virtualenv_spec = "virtualenv<20.22.0"
            """),
    })
    result: Final[ToxRunOutcome] = project.run("--workdir", str(work_dir), "c", "-e", "py", "-k", "package")
    result.assert_success()
    tox_env = result.state.envs["py"]
    assert isinstance(tox_env, VirtualEnv)

    with pytest.raises(HandledError, match=rf"^directory {work_dir} \(owner uid \d+, mode 0777\) can be changed"):
        tox_env.create_python_env()

    ensure_bootstrap.assert_not_called()


@pytest.fixture
def resolve_virtualenv_spec(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
) -> Callable[[list[str], str], str]:
    def _resolve(base_pythons: list[str], installed: str) -> str:
        mocker.patch("tox.tox_env.python.virtual_env.api.virtualenv_version", installed)
        candidates = ", ".join(f'"{base_python}"' for base_python in base_pythons)
        proj = tox_project({
            "tox.toml": dedent(
                f"""\
                [env.foo]
                package = "skip"
                default_base_python = [{candidates}]
                commands = [["python", "-c", "print(1)"]]
                """,
            ),
        })
        result = proj.run("c", "-e", "foo", "-k", "virtualenv_spec")
        result.assert_success()
        line = next(ln for ln in result.out.splitlines() if ln.strip().startswith("virtualenv_spec ="))
        return line.split("=", 1)[1].strip()

    return _resolve


@pytest.mark.parametrize(
    ("base_pythons", "installed", "expected"),
    [
        pytest.param(["py38"], "21.5.1", "virtualenv<21.5.0", id="py38-new-virtualenv-pins"),
        pytest.param(["py38"], "20.26.0", "", id="py38-old-virtualenv-already-works"),
        pytest.param(["py37"], "21.5.1", "virtualenv<21.5.0", id="py37-new-virtualenv-pins"),
        pytest.param(["py39"], "21.5.1", "", id="py39-supported"),
        pytest.param(["py39"], "21.15.14", "", id="py39-last-supporting-virtualenv"),
        pytest.param(["py39"], "21.16.0", "virtualenv<21.16.0", id="py39-new-virtualenv-pins"),
        pytest.param(["py38"], "21.16.0", "virtualenv<21.5.0", id="py38-keeps-older-floor"),
        pytest.param(["py38", "py39"], "21.16.0", "virtualenv<21.5.0", id="py38-py39-both-unsupported"),
        pytest.param(["py39", "py310"], "21.16.0", "", id="py39-py310-one-supported-no-pin"),
        pytest.param(["py310"], "21.16.0", "", id="py310-supported"),
        pytest.param(["py313"], "21.5.1", "", id="py313-supported"),
        pytest.param(["py38", "py39"], "21.5.1", "", id="mixed-one-supported-no-pin"),
        pytest.param(["py38", "py37"], "21.5.1", "virtualenv<21.5.0", id="all-unsupported-pins"),
        pytest.param(["py38", "py36"], "21.5.1", "virtualenv<20.22.0", id="most-restrictive-floor"),
        pytest.param(["py36"], "20.26.0", "virtualenv<20.22.0", id="py36-needs-older-virtualenv"),
        pytest.param(["py36"], "20.21.0", "", id="py36-old-virtualenv-already-works"),
        pytest.param(["py3"], "21.5.1", "", id="underspecified-minor-unknown"),
        pytest.param(["/usr/bin/python3.8"], "21.5.1", "", id="bare-path-version-unknown"),
        pytest.param(["python3.8"], "21.5.1", "virtualenv<21.5.0", id="command-form-pins"),
        pytest.param([], "21.5.1", "", id="no-default-candidates"),
    ],
)
def test_virtualenv_spec_auto(
    resolve_virtualenv_spec: Callable[[list[str], str], str],
    base_pythons: list[str],
    installed: str,
    expected: str,
) -> None:
    assert resolve_virtualenv_spec(base_pythons, installed) == expected


@pytest.mark.parametrize(
    "resolved",
    [
        pytest.param(None, id="interpreter-unresolved"),
        pytest.param("probe-fails", id="resolved-but-probe-fails"),
    ],
)
def test_virtualenv_spec_subprocess_missing_interpreter(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    resolved: str | None,
) -> None:
    ensure_bootstrap = mocker.patch(
        "tox.tox_env.python.virtual_env.api.ensure_bootstrap",
        autospec=True,
        return_value=Path(sys.executable),
    )
    probe_fails = mocker.create_autospec(
        PythonInfo, instance=True, system_executable=sys.executable, marker_environment={}
    )
    interpreter = {"probe-fails": probe_fails}.get(resolved)
    mocker.patch("tox.tox_env.python.virtual_env.api.get_interpreter", autospec=True, return_value=interpreter)
    mocker.patch("tox.tox_env.python.virtual_env.api.probe_python", autospec=True, return_value=None)
    proj = tox_project({
        "tox.toml": dedent(
            """\
            [env_run_base]
            package = "skip"
            virtualenv_spec = "virtualenv<20.22.0"
            """,
        ),
    })
    result = proj.run("r", "-e", "py")
    result.assert_failed()
    assert "could not find python interpreter" in result.out
    ensure_bootstrap.assert_not_called()  # a missing interpreter must skip without bootstrapping


@pytest.mark.parametrize(
    ("package_root", "package", "build_dir"),
    [
        pytest.param("service root/.pkg", "", ".pkg", id="plain"),
        pytest.param(r"service root/\\{project\\}", "", "{project}", id="escaped-braces"),
        pytest.param("service root/{package_env}", 'package = "sdist"', ".pkg", id="substitution-explicit-package"),
        pytest.param("service root/{[env.py]package_env}", 'package = "sdist"', ".pkg", id="cross-env-reference"),
        pytest.param("service root/{[env.preflight]package}", 'package = "sdist"', "skip", id="package-reference"),
    ],
)
def test_install_from_package_root(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, package_root: str, package: str, build_dir: str
) -> None:
    toml = f"""
        env_list = ["preflight", "py"]
        package_root = "{package_root}"
        [env.preflight]
        [env.py]
        {package}
        commands = [["python", "-c", "from demo_pkg_inline import do; do()"]]
    """
    result = tox_project({
        "tox.toml": toml,
        "service root": {
            build_dir: {
                "build.py": (demo_pkg_inline / "build.py").read_text(encoding="utf-8"),
                "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(encoding="utf-8"),
            },
        },
    }).run("r")
    result.assert_success()
    assert "greetings from demo_pkg_inline" in result.out


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param({"tox.ini": ""}, "skip", id="no-project"),
        pytest.param({"tox.ini": "", "pyproject.toml": ""}, "sdist", id="project-in-tox-root"),
        pytest.param({"tox.ini": "[tox]\npackage_root = sub", "sub": {"pyproject.toml": ""}}, "sdist", id="pyproject"),
        pytest.param({"tox.ini": "[tox]\npackage_root = sub", "sub": {"setup.py": ""}}, "sdist", id="setup-py"),
        pytest.param({"tox.ini": "[tox]\nsetupdir = sub", "sub": {"setup.cfg": ""}}, "sdist", id="setupdir-alias"),
        pytest.param({"tox.toml": 'package_root = "sub"', "sub": {"pyproject.toml": ""}}, "sdist", id="toml"),
        pytest.param(
            {"tox.ini": "[tox]\npackage_root =\n    py: missing\n\n    {tox_root}/sub", "sub": {"setup.py": ""}},
            "sdist",
            id="ini-multiline-factors",
        ),
        pytest.param(
            {
                "tox.ini": "[tox]\npackage_root = {[tox:other]package:sub}\n[testenv:other]\npackage = skip",
                "sub": {"pyproject.toml": ""},
            },
            "skip",
            id="ini-env-reference-with-fallback",
        ),
        pytest.param(
            {
                "tox.ini": "[tox]\npackage_root = sub\n[testenv:.pkg]\npackage_root = service",
                "pyproject.toml": "",
                "sub": {"README": ""},
                "service": {"pyproject.toml": ""},
            },
            "sdist",
            id="package-env-override",
        ),
        pytest.param({"tox.ini": "[tox]\npackage_root = missing"}, "skip", id="missing-package-root"),
        pytest.param(
            {"tox.toml": 'package_root = "service/{package_env}"', "service": {".pkg": {"pyproject.toml": ""}}},
            "skip",
            id="package-env-unavailable-until-build-config",
        ),
        pytest.param(
            {"tox.toml": 'package_root = "{package_env:sub}"', "sub": {"setup.py": ""}},
            "skip",
            id="package-env-fallback",
        ),
        pytest.param(
            {"tox.ini": "[tox]\npackage_root = {package_env:sub}", "sub": {"setup.py": ""}},
            "skip",
            id="ini-package-env-fallback",
        ),
        pytest.param(
            {"tox.ini": "[tox]\npackage_root = {missing:sub}", "sub": {"setup.py": ""}},
            "sdist",
            id="ini-missing-key-fallback",
        ),
        pytest.param(
            {"tox.toml": 'package_root = "{missing:sub}"', "sub": {"setup.py": ""}},
            "sdist",
            id="toml-missing-key-fallback",
        ),
        pytest.param(
            {"tox.toml": 'package_root = "{unresolved,token}"', "{unresolved,token}": {"setup.py": ""}},
            "skip",
            id="unresolved-non-reference",
        ),
        pytest.param(
            {
                "tox.toml": """package_root = { replace = "if", condition = "'x' == 'x'", then = "sub" }""",
                "sub": {"pyproject.toml": ""},
            },
            "sdist",
            id="toml-substitution-table",
        ),
    ],
)
def test_default_package_follows_package_root(
    tox_project: ToxProjectCreator, files: dict[str, str | dict[str, str]], expected: str
) -> None:
    result = tox_project(files).run("c", "-e", "py", "-k", "package")
    result.assert_success()
    assert result.env_conf("py")["package"] == expected


@pytest.mark.parametrize(
    ("ini", "override", "expected"),
    [
        pytest.param("[tox]\npackage_root = missing", "tox.setupdir=service root", "sdist", id="replace-alias"),
        pytest.param("[tox]", "tox.setupdir+=service root", "sdist", id="append-without-value"),
        pytest.param("[tox]\npackage_root = missing", "tox.setupdir+=service root", "skip", id="invalid-append"),
    ],
)
def test_default_package_uses_package_root_override(
    tox_project: ToxProjectCreator, ini: str, override: str, expected: str
) -> None:
    project = tox_project({
        "tox.ini": ini,
        "service root": {"pyproject.toml": ""},
    })
    result = project.run("-x", override, "c", "-e", "py", "-k", "package")
    result.assert_success()
    assert result.env_conf("py")["package"] == expected


@pytest.mark.parametrize(
    "envs", [pytest.param("preflight,py", id="implicit-first"), pytest.param("py,preflight", id="explicit-first")]
)
def test_package_root_discovery_does_not_depend_on_env_order(tox_project: ToxProjectCreator, envs: str) -> None:
    project = tox_project({
        "tox.toml": """
            package_root = "service/{package_env}"
            [env.preflight]
            [env.py]
            package = "sdist"
        """,
        "service": {".pkg": {"pyproject.toml": ""}},
    })
    result = project.run("c", "-e", envs, "-k", "package")
    result.assert_success()
    assert result.env_conf("preflight")["package"] == "skip"
