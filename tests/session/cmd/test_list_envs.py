from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tox.pytest import ToxProject, ToxProjectCreator


@pytest.fixture
def project(tox_project: ToxProjectCreator) -> ToxProject:
    ini = """
    [tox]
    env_list=py32,py31,py
    [testenv]
    package = wheel
    wheel_build_env = pkg
    description = with {basepython}
    deps = pypy:
    [testenv:py]
    basepython=py32,py31
    [testenv:fix]
    description = fix it
    [testenv:pkg]
    """
    return tox_project({"tox.ini": ini})


def test_list_env(project: ToxProject) -> None:
    outcome = project.run("l")

    outcome.assert_success()
    expected = """
    default environments:
    py32 -> with py32
    py31 -> with py31
    py   -> with py32 py31

    additional environments:
    fix  -> fix it
    pypy -> with pypy
    """
    outcome.assert_out_err(expected, "")


def test_list_env_default(project: ToxProject) -> None:
    outcome = project.run("l", "-d")

    outcome.assert_success()
    expected = """
    default environments:
    py32 -> with py32
    py31 -> with py31
    py   -> with py32 py31
    """
    outcome.assert_out_err(expected, "")


def test_list_env_quiet(project: ToxProject) -> None:
    outcome = project.run("l", "--no-desc")

    outcome.assert_success()
    expected = """
    py32
    py31
    py
    fix
    pypy
    """
    outcome.assert_out_err(expected, "")


def test_list_env_quiet_default(project: ToxProject) -> None:
    outcome = project.run("l", "--no-desc", "-d")

    outcome.assert_success()
    expected = """
    py32
    py31
    py
    """
    outcome.assert_out_err(expected, "")


def test_list_env_package_env_before_run(tox_project: ToxProjectCreator) -> None:
    ini = """
        [testenv:pkg]
        [testenv:run]
        package = wheel
        wheel_build_env = pkg
    """
    outcome = tox_project({"tox.ini": ini}).run("l")

    outcome.assert_success()
    expected = """
    default environments:
    py  -> [no description]

    additional environments:
    run -> [no description]
    """
    outcome.assert_out_err(expected, "")


def test_list_env_package_self(tox_project: ToxProjectCreator) -> None:
    ini = """
        [tox]
        env_list = pkg
        [testenv:pkg]
        package = wheel
        wheel_build_env = pkg
    """
    outcome = tox_project({"tox.ini": ini}).run("l")

    outcome.assert_failed()
    assert outcome.out.splitlines() == ["ROOT: HandledError| pkg cannot self-package"]


def test_list_envs_help(tox_project: ToxProjectCreator) -> None:
    tox_project({"tox.ini": ""}).run("l", "-h").assert_success()


@pytest.mark.parametrize(
    "config",
    [
        pytest.param({"tox.ini": "[tox]\nenv_list=lint\n[testenv:c++-debug]\ndescription = debug: compile"}, id="ini"),
        pytest.param(
            {
                "tox.toml": """
            env_list = ["lint"]
            [env."c++-debug"]
            description = { replace = "if", condition = "factor.debug", then = "compile" }
            """
            },
            id="toml",
        ),
    ],
)
def test_list_literal_env_name(tox_project: ToxProjectCreator, config: dict[str, str]) -> None:
    outcome = tox_project(config).run("list")
    outcome.assert_success()
    expected = """
    default environments:
    lint      -> [no description]

    additional environments:
    c++-debug -> compile
    """
    outcome.assert_out_err(expected, "")


@pytest.mark.parametrize(
    "newline", [pytest.param(r"\r", id="cr"), pytest.param(r"\n", id="lf"), pytest.param(r"\r\n", id="crlf")]
)
def test_list_description_line_breaks(tox_project: ToxProjectCreator, newline: str) -> None:
    config = f'env_list = ["check"]\n[env.check]\ndescription = "lint{newline}and test"'
    outcome = tox_project({"tox.toml": config}).run("list")
    outcome.assert_success()
    outcome.assert_out_err("default environments:\ncheck -> lint and test\n", "")
