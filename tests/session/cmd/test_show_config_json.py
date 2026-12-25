from __future__ import annotations

import json
import tomllib
from typing import TYPE_CHECKING, Any, Final

import pytest
from colorama import Fore

from tox.session.cmd.show_config.json_format import colorize as colorize_json
from tox.session.cmd.show_config.toml_format import colorize as colorize_toml

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tox.pytest import ToxProjectCreator
    from tox.util.json_types import JsonValue

_FORMATS: Final[list[pytest.ParameterSet]] = [
    pytest.param("json", json.loads, id="json"),
    pytest.param("toml", tomllib.loads, id="toml"),
]


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_basic_structure(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\n[testenv]\ncommands = python -c pass"})
    result = project.run("c", "-e", "py", "--format", fmt)
    result.assert_success()
    env = loader(result.out)["env"]["py"]
    assert (env["type"], env["env_name"]) == ("VirtualEnvRunner", "py")


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_core_with_flag(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    result = tox_project({"tox.ini": "[tox]\nno_package = true"}).run("c", "-e", "py", "--core", "--format", fmt)
    result.assert_success()
    assert "tox_root" in loader(result.out)["tox"]


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_no_core_by_default(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    result = tox_project({"tox.ini": "[tox]\nno_package = true"}).run("c", "-e", "py", "--format", fmt)
    result.assert_success()
    assert "tox" not in loader(result.out)


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_core_with_all_envs(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    result = tox_project({"tox.ini": "[tox]\nno_package = true\nenv_list = py"}).run("c", "-e", "ALL", "--format", fmt)
    result.assert_success()
    assert "tox" in loader(result.out)


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_key_filtering(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\n[testenv]\ncommands = python -c pass"})
    result = project.run("c", "-e", "py", "--format", fmt, "-k", "env_name", "commands")
    result.assert_success()
    env = loader(result.out)["env"]["py"]
    assert "env_name" in env
    assert "commands" in env
    assert "type" not in env


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_key_filter_runner_type(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], JsonValue],
) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage = skip"})
    result = project.run("c", "-e", "py", "--format", fmt, "-k", "type", "--core")
    result.assert_success()
    assert loader(result.out) == {"env": {"py": {"type": "VirtualEnvRunner"}}, "tox": {}}


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_skip_env_warning_on_stderr(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], JsonValue],
) -> None:
    project = tox_project({"tox.ini": "[tox]\nenv_list = lint,docs"})
    result = project.run("config", "--skip-env", "lint", "-k", "type", "--format", fmt)
    result.assert_success()
    assert loader(result.out) == {"env": {"docs": {"type": "VirtualEnvRunner"}}}
    assert result.err == "ROOT: skip environment lint, matches filter 'lint'\n"


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_native_types(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\n[testenv]\npackage = skip"})
    result = project.run("c", "-e", "py", "--format", fmt, "-k", "suicide_timeout", "allowlist_externals")
    result.assert_success()
    env = loader(result.out)["env"]["py"]
    assert isinstance(env["suicide_timeout"], float)
    assert isinstance(env["allowlist_externals"], list)


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_multiple_envs(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\nenv_list = a,b\n[testenv]\npackage = skip"})
    result = project.run("c", "-e", "a,b", "--format", fmt)
    result.assert_success()
    data = loader(result.out)
    assert "a" in data["env"]
    assert "b" in data["env"]


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_unused_keys(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    result = tox_project({"tox.ini": "[testenv:py]\nmagical = yes\nmagic = yes"}).run("c", "-e", "py", "--format", fmt)
    result.assert_success()
    assert sorted(loader(result.out)["env"]["py"]["unused"]) == ["magic", "magical"]


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_no_unused_with_key_filter(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[testenv:py]\nmagical = yes"})
    result = project.run("c", "-e", "py", "--format", fmt, "-k", "env_name")
    result.assert_success()
    assert "unused" not in loader(result.out)["env"]["py"]


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_output_to_file(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
    tmp_path: Path,
) -> None:
    out_file = tmp_path / f"config.{fmt}"
    project = tox_project({"tox.ini": "[tox]\nno_package = true"})
    result = project.run("c", "-e", "py", "--format", fmt, "-o", str(out_file))
    result.assert_success()
    assert not result.out
    assert "py" in loader(out_file.read_text())["env"]


@pytest.mark.parametrize("fmt", [pytest.param("json", id="json"), pytest.param("toml", id="toml")])
def test_file_output_no_ansi(tox_project: ToxProjectCreator, fmt: str, tmp_path: Path) -> None:
    out_file = tmp_path / f"config.{fmt}"
    project = tox_project({"tox.ini": "[tox]\nno_package = true"})
    project.run("c", "-e", "py", "--format", fmt, "-o", str(out_file)).assert_success()
    assert "\x1b[" not in out_file.read_text()


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_set_env(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\n[testenv]\nset_env =\n    A=1\n    B=hello"})
    result = project.run("c", "-e", "py", "--format", fmt, "-k", "set_env")
    result.assert_success()
    se = loader(result.out)["env"]["py"]["set_env"]
    assert (se["A"], se["B"]) == ("1", "hello")


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_deps(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\n[testenv]\ndeps =\n    pytest\n    flask>=2.0"})
    result = project.run("c", "-e", "py", "--format", fmt, "-k", "deps")
    result.assert_success()
    deps = loader(result.out)["env"]["py"]["deps"]
    assert isinstance(deps, list)
    assert "pytest" in deps
    assert "flask>=2.0" in deps


@pytest.mark.parametrize(("fmt", "loader"), _FORMATS)
def test_commands_exit_code_prefix(
    tox_project: ToxProjectCreator,
    fmt: str,
    loader: Callable[[str], Any],  # simplint: ignore[imprecise-annotation]  # the loaded JSON has any shape
) -> None:
    ini = "[tox]\nno_package = true\n[testenv]\ncommands =\n    - python -c pass\n    ! python -c fail"
    result = tox_project({"tox.ini": ini}).run("c", "-e", "py", "--format", fmt, "-k", "commands")
    result.assert_success()
    assert loader(result.out)["env"]["py"]["commands"] == ["- python -c pass", "! python -c fail"]


def test_json_exception(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv:a]\nbase_python = missing-python"})
    result = project.run("c", "-e", "a", "--format", "json", "-k", "env_site_packages_dir", raise_on_config_fail=False)
    result.assert_failed(code=-1)
    assert "error" in json.loads(result.out)["env"]["a"]["env_site_packages_dir"]


def test_json_pass_env(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true\n[testenv]\npass_env = HOME,PATH"})
    result = project.run("c", "-e", "py", "--format", "json", "-k", "pass_env")
    result.assert_success()
    pe = json.loads(result.out)["env"]["py"]["pass_env"]
    assert isinstance(pe, list)
    assert "HOME" in pe


def test_json_alias_key(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true"})
    result = project.run("c", "-e", "py", "--format", "json", "-k", "setenv")
    result.assert_success()
    assert "set_env" in json.loads(result.out)["env"]["py"]


@pytest.mark.parametrize("fmt", [pytest.param("json", id="json"), pytest.param("toml", id="toml")])
def test_key_filter_skips_missing(tox_project: ToxProjectCreator, fmt: str) -> None:
    project = tox_project({"tox.ini": "[tox]\nno_package = true"})
    project.run("c", "-e", "py", "--format", fmt, "-k", "no_such_key").assert_success()


def test_core_exception_json(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv:a]\nbase_python = missing-python"})
    result = project.run(
        "c", "-e", "a", "--core", "--format", "json", "-k", "env_site_packages_dir", raise_on_config_fail=False
    )
    result.assert_failed(code=-1)
    data = json.loads(result.out)
    assert "error" in data["env"]["a"]["env_site_packages_dir"]
    assert "tox" in data


@pytest.mark.parametrize("key", ["env", 'quoted"key', ""])
def testcolorize_json(key: str) -> None:
    plain = json.dumps({key: "value"}, indent=2)
    result = colorize_json(plain)
    assert f"{Fore.GREEN}{json.dumps(key)}{Fore.RESET}" in result
    assert result.replace(Fore.GREEN, "").replace(Fore.RESET, "") == plain


def testcolorize_toml() -> None:
    result = colorize_toml("[env.py]\nname = true")
    assert "\x1b[" in result
    assert "env.py" in result


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("2ND", id="leading-digit"),
        pytest.param("-option", id="leading-hyphen"),
        pytest.param('"UI.THEME"', id="quoted"),
        pytest.param(r'"quoted\"key"', id="escaped-quote"),
        pytest.param('""', id="empty"),
    ],
)
def test_colorize_toml_keys(key: str) -> None:
    result = colorize_toml(f'{key} = "value"')
    assert result == f'{Fore.GREEN}{key}{Fore.RESET} = "value"'


@pytest.mark.parametrize(
    ("quote", "body"),
    [
        pytest.param('"""', "[fake_header]\nfake_key = 1\n", id="basic"),
        pytest.param("'''", "[fake_header]\nfake_key = 1\n", id="literal"),
        pytest.param('"""', '\\"""\n[fake_header]\nfake_key = 1\n', id="escaped-triple-quote"),
    ],
)
def test_colorize_toml_ignores_multiline_string_contents(quote: str, body: str) -> None:
    result = colorize_toml(f"[env.py]\ndescription = {quote}\n{body}{quote}\nafter = 2\n")
    assert result == (
        f"{Fore.YELLOW}[env.py]{Fore.RESET}\n"
        f"{Fore.GREEN}description{Fore.RESET} = {quote}\n"
        f"{body}{quote}\n"
        f"{Fore.GREEN}after{Fore.RESET} = 2\n"
    )
