from __future__ import annotations

import sys
import sysconfig
from textwrap import dedent
from typing import TYPE_CHECKING, Final

import pytest
from python_discovery import normalize_isa

from tox.config.loader.ini import IniLoader
from tox.config.loader.ini.factor import (
    LATEST_PYTHON_MINOR_MAX,
    LATEST_PYTHON_MINOR_MIN,
    expand_ranges,
    filter_for_env,
    find_envs,
)
from tox.config.source.ini_section import IniSection

if TYPE_CHECKING:
    from collections.abc import Callable
    from configparser import ConfigParser

    from tests.conftest import ToxIniCreator
    from tox.config.main import Config

_MACHINE_ISA: Final[str] = normalize_isa(sysconfig.get_platform().rsplit("-", 1)[-1])


def test_literal_name_does_not_introduce_a_condition() -> None:
    assert filter_for_env("c++: compile", name="c++") == "c++: compile"


def test_factor_env_discover_empty() -> None:
    result = list(find_envs("\n\n"))
    assert result == []


@pytest.fixture(scope="session")
def complex_example() -> str:
    return dedent(
        """
    default
    lines
    py: py only
    !py: not py
    {py,!pi}-{a,b}{,-dev},c: complex
    py, d: space
    extra: extra
    more-default
    no:space
    trailingcolon:
    tab:\ttab
    """,
    )


def test_factor_env_discover(complex_example: str) -> None:
    result = list(find_envs(complex_example))
    assert result == [
        "py",
        "py-a",
        "py-a-dev",
        "py-b",
        "py-b-dev",
        "pi-a",
        "pi-a-dev",
        "pi-b",
        "pi-b-dev",
        "c",
        "d",
        "extra",
        "trailingcolon",
        "tab",
    ]


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        pytest.param("py", ["default", "lines", "py only", "space", "more-default", "no:space"], id="py"),
        pytest.param(
            "py-a",
            ["default", "lines", "py only", "complex", "space", "more-default", "no:space"],
            id="py-dash-a",
        ),
        pytest.param(
            "py-a-dev",
            ["default", "lines", "py only", "complex", "space", "more-default", "no:space"],
            id="py-dash-a-dash-dev",
        ),
        pytest.param(
            "py-b",
            ["default", "lines", "py only", "complex", "space", "more-default", "no:space"],
            id="py-dash-b",
        ),
        pytest.param(
            "py-b-dev",
            ["default", "lines", "py only", "complex", "space", "more-default", "no:space"],
            id="py-dash-b-dash-dev",
        ),
        pytest.param("pi-a", ["default", "lines", "not py", "more-default", "no:space"], id="pi-dash-a"),
        pytest.param("pi-a-dev", ["default", "lines", "not py", "more-default", "no:space"], id="pi-dash-a-dash-dev"),
        pytest.param("pi-b", ["default", "lines", "not py", "more-default", "no:space"], id="pi-dash-b"),
        pytest.param("pi-b-dev", ["default", "lines", "not py", "more-default", "no:space"], id="pi-dash-b-dash-dev"),
        pytest.param(
            "c",
            ["default", "lines", "not py", "complex", "more-default", "no:space"],
            id="c",
        ),
        pytest.param(
            "extra",
            ["default", "lines", "not py", "extra", "more-default", "no:space"],
            id="extra",
        ),
        pytest.param("trailingcolon", ["default", "lines", "not py", "more-default", "no:space"], id="trailingcolon"),
        pytest.param("tab", ["default", "lines", "not py", "more-default", "no:space", "tab"], id="tab"),
    ],
)
def test_factor_env_filter(env: str, expected: list[str], complex_example: str) -> None:
    assert filter_for_env(complex_example, name=env).splitlines() == expected


def test_factor_env_list(tox_ini_conf: ToxIniCreator) -> None:
    result = list(tox_ini_conf("[tox]\nenv_list = {py27,py36}-django{ 15, 16 }{,-dev}, docs, flake"))
    assert result == [
        "py27-django15",
        "py27-django15-dev",
        "py27-django16",
        "py27-django16-dev",
        "py36-django15",
        "py36-django15-dev",
        "py36-django16",
        "py36-django16-dev",
        "docs",
        "flake",
    ]


def test_simple_env_list(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf("[tox]\nenv_list = docs, flake8")
    assert list(config) == ["docs", "flake8"]


@pytest.fixture
def factor_config(tox_ini_conf: ToxIniCreator) -> Config:
    return tox_ini_conf(
        """
        [tox]
        env_list = {py36,py37}-{django15,django16}
        [testenv]
        deps-x =
            pytest
            django15: Django>=1.5,<1.6
            django16: Django>=1.6,<1.7
            py36: unittest2
            !py37,!django16: negation-or
            !py37-!django16: negation-and
        """,
    )


def test_factor_config_env_list(factor_config: Config) -> None:
    assert list(factor_config) == ["py36-django15", "py36-django16", "py37-django15", "py37-django16"]


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        pytest.param(
            "py36-django15",
            ["pytest", "Django>=1.5,<1.6", "unittest2", "negation-or", "negation-and"],
            id="py36-django15",
        ),
        pytest.param(
            "py36-django16",
            ["pytest", "Django>=1.6,<1.7", "unittest2", "negation-or"],
            id="py36-django16",
        ),
        pytest.param("py37-django15", ["pytest", "Django>=1.5,<1.6", "negation-or"], id="py37-django15"),
        pytest.param("py37-django16", ["pytest", "Django>=1.6,<1.7"], id="py37-django16"),
    ],
)
def test_factor_config_deps(factor_config: Config, env: str, expected: list[str]) -> None:
    env_config = factor_config.get_env(env)
    env_config.add_config(keys="deps-x", of_type=list[str], default=[], desc="deps")
    assert env_config["deps-x"] == expected


def test_factor_config_do_not_replace_unescaped_comma(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf("[tox]\nenv_list = py37-{base,i18n},b")
    assert list(config) == ["py37-base", "py37-i18n", "b"]


def test_factor_config_no_env_list_creates_env(tox_ini_conf: ToxIniCreator) -> None:
    # If we have a factor that is not specified within the core env-list then that's also an environment
    config = tox_ini_conf(
        """
        [tox]
        env_list = py37-{django15,django16}
        [testenv]
        deps =
            pytest
            django15: Django>=1.5,<1.6
            django16: Django>=1.6,<1.7
            py36: unittest2
        """,
    )

    assert list(config) == ["py37-django15", "py37-django16", "py36"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(" -13,lint", " -13,lint", id="no left-open range at the start of a line"),
        pytest.param("{py,db}-13,lint", "{py,db}-13,lint", id="factor separator after a brace group"),
        pytest.param("c++17-2, 3-4,lint", "c++17-2, 3,4,lint", id="literal-and-range"),
        pytest.param("test 3-4,lint", "test 3-4,lint", id="number-after-space"),
        pytest.param("x2-4y-{2-4}", "x2-4y-{2,3,4}", id="literal range text before an identical braced range"),
        pytest.param("{2-4}", "{2,3,4}", id="braced range only"),
        pytest.param("a{1-2}-b{1-2}", "a{1,2}-b{1,2}", id="two identical braced ranges"),
        pytest.param(
            "py313-django4-2,py313-django5-1",
            "py313-django4-2,py313-django5-1",
            id="digit run continuing a factor name is not a range",
        ),
        pytest.param(
            "3.10-2,3.11-2",
            "3.10-2,3.11-2",
            id="digit run continuing a dotted version is not a range",
        ),
        pytest.param(
            "py-django-4-2,py-django-5-0",
            "py-django-4-2,py-django-5-0",
            id="digit run after a factor separator is not a range",
        ),
        pytest.param(
            "py-1-3,x",
            "py-1-3,x",
            id="unbraced range after a factor separator is not a range",
        ),
        pytest.param(
            "py-3-,x",
            "py-3-,x",
            id="unbraced open range after a factor separator is not a range",
        ),
        pytest.param(
            "py-django-{4-5},x",
            "py-django-{4,5},x",
            id="braced range after a factor separator still expands",
        ),
        pytest.param(
            "{py-1-3,x}",
            "{py-1-3,x}",
            id="range after a factor separator inside braces is not a range",
        ),
        pytest.param(
            "py3{12 - 14}",
            "py3{12,13,14}",
            id="spaces around the range dash are ignored",
        ),
        pytest.param(
            "py3{ 12 - 14 }",
            "py3{ 12,13,14 }",
            id="spaces around the range and its dash are ignored",
        ),
    ],
)
def test_expand_ranges_targets_matched_range(value: str, expected: str) -> None:
    assert expand_ranges(value) == expected


@pytest.mark.parametrize(
    ("env_list", "expected_envs"),
    [
        pytest.param("py3{10-13}", ["py310", "py311", "py312", "py313"], id="Expand positive range"),
        pytest.param("py3{10-11},a", ["py310", "py311", "a"], id="Expand range and add additional env"),
        pytest.param("py3{10-11},a{1-2}", ["py310", "py311", "a1", "a2"], id="Expand multiple env with ranges"),
        pytest.param(
            "py3{10-12,14}",
            ["py310", "py311", "py312", "py314"],
            id="Expand ranges, and allow extra parameter in generator",
        ),
        pytest.param(
            "py3{8-10,12,14-16}",
            ["py38", "py39", "py310", "py312", "py314", "py315", "py316"],
            id="Expand multiple ranges for one generator",
        ),
        pytest.param(
            "py3{10-11}-django1.{3-5}",
            [
                "py310-django1.3",
                "py310-django1.4",
                "py310-django1.5",
                "py311-django1.3",
                "py311-django1.4",
                "py311-django1.5",
            ],
            id="Expand ranges and factor multiple environment parts",
        ),
        pytest.param(
            "py3{10-11, 13}-django1.{3-4, 6}",
            [
                "py310-django1.3",
                "py310-django1.4",
                "py310-django1.6",
                "py311-django1.3",
                "py311-django1.4",
                "py311-django1.6",
                "py313-django1.3",
                "py313-django1.4",
                "py313-django1.6",
            ],
            id="Expand ranges and parameters and factor multiple environment parts",
        ),
        pytest.param(
            "py3{10-11},a{1-2}-b{3-4}",
            ["py310", "py311", "a1-b3", "a1-b4", "a2-b3", "a2-b4"],
            id="Expand ranges and parameters & factor multiple environment parts for multiple generative environments",
        ),
        pytest.param("py{311,312},c++", ["py311", "py312", "c++"], id="literal-with-matrix"),
        pytest.param("py3{13-11}", ["py313", "py312", "py311"], id="Expand negative ranges"),
        pytest.param("3.{10-13}", ["3.10", "3.11", "3.12", "3.13"], id="Expand new-style python envs"),
        pytest.param(
            "py3{9-}",
            [f"py3{v}" for v in range(9, LATEST_PYTHON_MINOR_MAX + 1)],
            id="Expand right-open range to LATEST_PYTHON_MINOR_MAX",
        ),
        pytest.param(
            "3.{10-}",
            [f"3.{v}" for v in range(10, LATEST_PYTHON_MINOR_MAX + 1)],
            id="Expand right-open range new-style envs",
        ),
        pytest.param(
            "py3{-13}",
            [f"py3{v}" for v in range(LATEST_PYTHON_MINOR_MIN, 14)],
            id="Expand left-open range from LATEST_PYTHON_MINOR_MIN",
        ),
        pytest.param(
            "foo{11-}",
            [f"foo{v}" for v in range(11, LATEST_PYTHON_MINOR_MAX + 1)],
            id="Expand right-open numerical range",
        ),
        pytest.param(
            "py3{-11}",
            [f"py3{v}" for v in range(LATEST_PYTHON_MINOR_MIN, 12)],
            id="Expand left-open numerical range",
        ),
        pytest.param(
            f"py3{{{LATEST_PYTHON_MINOR_MAX + 1}-}}",
            [f"py3{LATEST_PYTHON_MINOR_MAX + 1}"],
            id="Right-open range past LATEST_PYTHON_MINOR_MAX keeps its own start",
        ),
        pytest.param(
            f"py3{{-{LATEST_PYTHON_MINOR_MIN - 1}}}",
            [f"py3{LATEST_PYTHON_MINOR_MIN - 1}"],
            id="Left-open range below LATEST_PYTHON_MINOR_MIN keeps its own end",
        ),
        pytest.param(
            "py{310-}",
            [f"py{v}" for v in range(310, 300 + LATEST_PYTHON_MINOR_MAX + 1)],
            id="Expand compact right-open range to LATEST_PYTHON_MINOR_MAX",
        ),
        pytest.param(
            f"py{{-3{LATEST_PYTHON_MINOR_MIN + 1}}}",
            [f"py3{LATEST_PYTHON_MINOR_MIN}", f"py3{LATEST_PYTHON_MINOR_MIN + 1}"],
            id="Expand compact left-open range from LATEST_PYTHON_MINOR_MIN",
        ),
        pytest.param(
            f"py{{{300 + LATEST_PYTHON_MINOR_MAX + 1}-}}",
            [f"py{300 + LATEST_PYTHON_MINOR_MAX + 1}"],
            id="Compact right-open range past LATEST_PYTHON_MINOR_MAX keeps its own start",
        ),
        pytest.param(
            f"py{{-{300 + LATEST_PYTHON_MINOR_MIN - 1}}}",
            [f"py{300 + LATEST_PYTHON_MINOR_MIN - 1}"],
            id="Compact left-open range below LATEST_PYTHON_MINOR_MIN keeps its own end",
        ),
        pytest.param("db{105-}", ["db105"], id="non-python-start"),
        pytest.param("db{-105}", [f"db{v}" for v in range(LATEST_PYTHON_MINOR_MIN, 106)], id="non-python-stop"),
        pytest.param("py3{ 13-11 , 15 }", ["py313", "py312", "py311", "py315"], id="spaces around a closed range"),
        pytest.param(
            "py3{ -13 , 16 }",
            [f"py3{v}" for v in range(LATEST_PYTHON_MINOR_MIN, 14)] + ["py316"],
            id="spaces around a left-open range",
        ),
        pytest.param(
            "py3{10, 14- }",
            ["py310", *(f"py3{v}" for v in range(14, LATEST_PYTHON_MINOR_MAX + 1))],
            id="spaces around a right-open range",
        ),
        pytest.param("foo{a-}", ["fooa-"], id="Don't expand right-open range"),
        pytest.param("foo{-a}", ["foo-a"], id="Don't expand left-open range"),
        pytest.param("foo{a-11}", ["fooa-11"], id="Don't expand alpha-umerical range"),
        pytest.param("foo{13-a}", ["foo13-a"], id="Don't expand numerical-alpha range"),
        pytest.param("foo{a-b}", ["fooa-b"], id="Don't expand non-numerical range"),
        pytest.param(
            "py313-django4-2,py313-django5-1",
            ["py313-django4-2", "py313-django5-1"],
            id="Don't expand a digit run that continues a factor name",
        ),
        pytest.param(
            "3.10-2,3.11-2",
            ["3.10-2", "3.11-2"],
            id="Don't expand a digit run that continues a dotted version",
        ),
        pytest.param(
            "py-django-4-2,py-django-5-0",
            ["py-django-4-2", "py-django-5-0"],
            id="Don't expand a digit run after a factor separator",
        ),
        pytest.param(
            "py-django-5-0,py-django-4-2",
            ["py-django-5-0", "py-django-4-2"],
            id="Don't expand a digit run after a factor separator, reversed",
        ),
        pytest.param(
            "py-1-3,x",
            ["py-1-3", "x"],
            id="Don't expand an unbraced range after a factor separator",
        ),
        pytest.param(
            "py-django-{4-5},x",
            ["py-django-4", "py-django-5", "x"],
            id="Expand a braced range after a factor separator",
        ),
        pytest.param(
            "py3{10-11, 13-14}",
            ["py310", "py311", "py313", "py314"],
            id="Expand a range that follows a comma and whitespace",
        ),
        pytest.param(
            "py3{10 - 12}",
            ["py310", "py311", "py312"],
            id="Expand a range whose dash has spaces around it",
        ),
        pytest.param(
            "py3{13 -}",
            [f"py3{minor}" for minor in range(13, LATEST_PYTHON_MINOR_MAX + 1)],
            id="space before the dash in a right-open range",
        ),
        pytest.param(
            "py3{- 13}",
            [f"py3{minor}" for minor in range(LATEST_PYTHON_MINOR_MIN, 14)],
            id="space after the dash in a left-open range",
        ),
    ],
)
def test_env_list_expands_ranges(env_list: str, expected_envs: list[str], tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        f"""
        [tox]
        env_list = {env_list}
        """
    )

    assert list(config) == expected_envs


@pytest.mark.parametrize(
    ("env", "result"),
    [
        pytest.param(
            "py35",
            "python -m coverage html -d cov",
            id="py35-python-space-dash-m-space-coverage-space-html-space-dash-d-space-cov",
        ),
        pytest.param(
            "py36",
            "python -m coverage html -d cov\n--show-contexts",
            id="py36-python-space-dash-m-space-coverage-space-html-space-dash-d-space-cov-newline-dash-dash-show-dash-contexts",
        ),
    ],
)
def test_ini_loader_raw_with_factors(
    mk_ini_conf: Callable[[str], ConfigParser],
    env: str,
    result: str,
    empty_config: Config,
) -> None:
    commands = "python -m coverage html -d cov \n    !py35: --show-contexts"
    loader = IniLoader(
        section=IniSection(None, "testenv"),
        parser=mk_ini_conf(f"[tox]\nenvlist=py35,py36\n[testenv]\ncommands={commands}"),
        overrides=[],
        core_section=IniSection(None, "tox"),
    )
    outcome = loader.load_raw(key="commands", conf=empty_config, env_name=env)
    assert outcome == result


@pytest.mark.parametrize(
    ("env", "result"),
    [
        pytest.param(
            "foo",
            "python -c \"print('foo')\"\npython -c \"print('bar')\"",
            id="foo-python-space-dash-c-space-dquote-print-lparen-quote-foo-quote-rparen-dquote-newline-python-space-dash-c-space-dquote-print-lparen-quote-bar-quote-rparen-dquote",
        ),
        pytest.param(
            "bar",
            "python -c \"print('bar')\"",
            id="bar-python-space-dash-c-space-dquote-print-lparen-quote-bar-quote-rparen-dquote",
        ),
    ],
)
def test_ini_loader_factor_multiline_command(
    mk_ini_conf: Callable[[str], ConfigParser],
    env: str,
    result: str,
    empty_config: Config,
) -> None:
    commands = "foo: python -c \"\\\n        print('foo')\"\n    python -c \"print('bar')\""
    loader = IniLoader(
        section=IniSection(None, "testenv"),
        parser=mk_ini_conf(f"[tox]\nenvlist=foo,bar\n[testenv]\ncommands={commands}"),
        overrides=[],
        core_section=IniSection(None, "tox"),
    )
    outcome = loader.load_raw(key="commands", conf=empty_config, env_name=env)
    assert outcome == result


@pytest.mark.parametrize(
    ("env", "result"),
    [
        pytest.param("py-cov", "coverage run somefile.py", id="py-dash-cov-coverage-space-run-space-somefile-dot-py"),
        pytest.param("py-no_cov", "python somefile.py", id="py-dash-no-underscore-cov-python-space-somefile-dot-py"),
    ],
)
def test_ini_loader_factor_conditional_continuation(
    mk_ini_conf: Callable[[str], ConfigParser],
    env: str,
    result: str,
    empty_config: Config,
) -> None:
    commands = "cov: coverage run \\\n    !cov: python \\\n        somefile.py"
    loader = IniLoader(
        section=IniSection(None, "testenv"),
        parser=mk_ini_conf(f"[tox]\nenvlist=py-cov,py-no_cov\n[testenv]\ncommands={commands}"),
        overrides=[],
        core_section=IniSection(None, "tox"),
    )
    outcome = loader.load_raw(key="commands", conf=empty_config, env_name=env)
    assert outcome == result


@pytest.mark.parametrize(
    ("env", "result"),
    [
        pytest.param(
            "py312",
            "pytest --remote-data --durations=10",
            id="py312-pytest-space-dash-dash-remote-dash-data-space-dash-dash-durations-equal-10",
        ),
        pytest.param(
            "py312-coverage",
            "coverage run -m pytest --remote-data --durations=10",
            id="py312-dash-coverage-coverage-space-run-space-dash-m-space-pytest-space-dash-dash-remote-dash-data-space-dash-dash-durations-equal-10",
        ),
    ],
)
def test_ini_loader_factor_mixed_continuation(
    mk_ini_conf: Callable[[str], ConfigParser],
    env: str,
    result: str,
    empty_config: Config,
) -> None:
    ini = dedent("""\
        [tox]
        envlist = py312,py312-coverage,py312-devdeps,py312-compatibility,py312-mocks3
        [testenv]
        commands =
            coverage: coverage run -m \\
            pytest \\
            devdeps: -W some_warning
            compatibility: integration_tests/ \\
            mocks3: tests/ \\
            --remote-data \\
            --durations=10
        """)
    loader = IniLoader(
        section=IniSection(None, "testenv"),
        parser=mk_ini_conf(ini),
        overrides=[],
        core_section=IniSection(None, "tox"),
    )
    outcome = loader.load_raw(key="commands", conf=empty_config, env_name=env)
    assert outcome == result


@pytest.mark.parametrize(
    ("env", "result"),
    [
        pytest.param("py312", "echo a ", id="every-continuation-dropped"),
        pytest.param("py313", "echo a echo b ", id="last-continuation-dropped"),
        pytest.param("py314", "echo a echo c", id="middle-continuation-dropped"),
    ],
)
def test_ini_loader_trailing_backslash_when_last_continuation_is_dropped(
    mk_ini_conf: Callable[[str], ConfigParser],
    env: str,
    result: str,
    empty_config: Config,
) -> None:
    ini = dedent("""\
        [tox]
        envlist = py312,py313,py314
        [testenv]
        commands =
            echo a \\
          py313: echo b \\
          py314: echo c
        """)
    loader = IniLoader(
        section=IniSection(None, "testenv"),
        parser=mk_ini_conf(ini),
        overrides=[],
        core_section=IniSection(None, "tox"),
    )
    outcome = loader.load_raw(key="commands", conf=empty_config, env_name=env)
    assert outcome == result


@pytest.mark.parametrize(
    ("env", "result"),
    [
        pytest.param("a", "X = C:\\Tools", id="continuation-not-applied"),
        pytest.param("b", "X = C:\\ToolsY", id="continuation-applied"),
    ],
)
def test_ini_loader_set_env_trailing_backslash_when_continuation_is_dropped(
    mk_ini_conf: Callable[[str], ConfigParser],
    env: str,
    result: str,
    empty_config: Config,
) -> None:
    ini = dedent("""\
        [tox]
        envlist = a,b
        [testenv]
        set_env =
            X = C:\\Tools\\
          b: Y
        """)
    loader = IniLoader(
        section=IniSection(None, "testenv"),
        parser=mk_ini_conf(ini),
        overrides=[],
        core_section=IniSection(None, "tox"),
    )
    outcome = loader.load_raw(key="set_env", conf=empty_config, env_name=env)
    assert outcome == result


def test_generative_ranges_in_deps(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        """
        [testenv]
        deps-x =
            py{310-314}: black
        """,
    )
    assert list(config) == ["py310", "py311", "py312", "py313", "py314"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        pytest.param(f"py3{LATEST_PYTHON_MINOR_MIN}", ["black", "flake8"], id="both-ranges"),
        pytest.param(f"py3{LATEST_PYTHON_MINOR_MAX}", ["black"], id="right-open-only"),
    ],
)
def test_generative_open_ranges_in_deps(tox_ini_conf: ToxIniCreator, name: str, expected: list[str]) -> None:
    config = tox_ini_conf(
        f"""
        [testenv]
        deps-x =
            py{{310-}}: black
            py{{-3{LATEST_PYTHON_MINOR_MIN}}}: flake8
        """,
    )
    assert list(config) == [f"py3{v}" for v in range(10, LATEST_PYTHON_MINOR_MAX + 1)]
    env_config = config.get_env(name)
    env_config.add_config(keys="deps-x", of_type=list[str], default=[], desc="deps")
    assert env_config["deps-x"] == expected


def test_generative_ranges_in_deps_with_mixed_approach(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        """
        [testenv]
        deps-x =
            py3{10-14}: black
        """,
    )
    assert list(config) == ["py310", "py311", "py312", "py313", "py314"]


def test_generative_ranges_in_setenv(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        """
        [testenv]
        setenv =
            foo{1,2}: FOO=bar
            foo{3-5}: FOO=baz
        """,
    )
    assert list(config) == ["foo1", "foo2", "foo3", "foo4", "foo5"]


def test_generative_section_name_with_ranges(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        """
        [testenv:py3{11-13}-{black,lint}]
        deps-x =
            black: black
            lint: flake8
        """,
    )
    assert list(config) == ["py311-black", "py311-lint", "py312-black", "py312-lint", "py313-black", "py313-lint"]


def test_generative_section_name(tox_ini_conf: ToxIniCreator) -> None:
    config = tox_ini_conf(
        """
        [testenv:{py311,py310}-{black,lint}]
        deps-x =
            black: black
            lint: flake8
        """,
    )
    assert list(config) == ["py311-black", "py311-lint", "py310-black", "py310-lint"]

    env_config = config.get_env("py311-black")
    env_config.add_config(keys="deps-x", of_type=list[str], default=[], desc="deps")
    deps = env_config["deps-x"]
    assert deps == ["black"]

    env_config = config.get_env("py311-lint")
    env_config.add_config(keys="deps-x", of_type=list[str], default=[], desc="deps")
    deps = env_config["deps-x"]
    assert deps == ["flake8"]


def test_multiple_factor_match(tox_ini_conf: ToxIniCreator) -> None:
    env_config = tox_ini_conf("[testenv]\nconf = a{,-b}: x").get_env("a-b")
    env_config.add_config(keys="conf", of_type=str, default="", desc="conf")
    deps = env_config["conf"]
    assert deps == "x"


@pytest.mark.parametrize(
    "platform_line",
    [
        pytest.param(
            "Linux command",
            marks=pytest.mark.skipif(sys.platform != "linux", reason="linux only"),
            id="linux",
        ),
        pytest.param(
            "Darwin command",
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="darwin only"),
            id="darwin",
        ),
        pytest.param(
            "Windows command",
            marks=pytest.mark.skipif(sys.platform != "win32", reason="windows only"),
            id="win32",
        ),
    ],
)
def test_platform_factor_filter_for_env(platform_line: str) -> None:
    value = dedent(
        """
        linux: Linux command
        darwin: Darwin command
        win32: Windows command
        default command
        """,
    )

    assert filter_for_env(value, name="task").splitlines() == [platform_line, "default command"]


@pytest.fixture
def platform_commands_config(tox_ini_conf: ToxIniCreator) -> Config:
    return tox_ini_conf(
        """
        [testenv:task]
        commands =
            linux: python -c 'print("Linux")'
            darwin: python -c 'print("Darwin")'
            win32: python -c 'print("Windows")'
            default command
        """,
    )


@pytest.mark.parametrize(
    "platform_command",
    [
        pytest.param(
            "python -c 'print(\"Linux\")'",
            marks=pytest.mark.skipif(sys.platform != "linux", reason="linux only"),
            id="linux",
        ),
        pytest.param(
            "python -c 'print(\"Darwin\")'",
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="darwin only"),
            id="darwin",
        ),
        pytest.param(
            "python -c 'print(\"Windows\")'",
            marks=pytest.mark.skipif(sys.platform != "win32", reason="windows only"),
            id="win32",
        ),
    ],
)
def test_platform_factor(platform_commands_config: Config, platform_command: str) -> None:
    env_config = platform_commands_config.get_env("task")
    env_config.add_config(keys="commands", of_type=list[str], default=[], desc="commands")
    assert env_config["commands"] == [platform_command, "default command"]


@pytest.mark.parametrize(
    "other_isa",
    [
        pytest.param(
            "x86_64",
            marks=pytest.mark.skipif(_MACHINE_ISA == "x86_64", reason="machine is x86_64"),
            id="x86_64",
        ),
        pytest.param(
            "arm64",
            marks=pytest.mark.skipif(_MACHINE_ISA == "arm64", reason="machine is arm64"),
            id="arm64",
        ),
    ],
)
def test_machine_isa_does_not_override_explicit_env_factor(other_isa: str) -> None:
    # Regression test for #3903: explicit ISA in env name takes precedence over machine ISA.
    value = f"{other_isa}: {other_isa}_value\n{_MACHINE_ISA}: {_MACHINE_ISA}_value"
    # When the env name explicitly contains an ISA factor different from the machine,
    # only the env factor's condition should match, not the machine ISA.
    result = filter_for_env(value, name=f"py39-{other_isa}")
    assert f"{other_isa}_value" in result
    assert f"{_MACHINE_ISA}_value" not in result


def test_machine_isa_implicit_when_no_env_isa() -> None:
    # Machine ISA is added implicitly when no ISA factor is in the env name.
    value = f"{_MACHINE_ISA}: {_MACHINE_ISA}_value\nother: other_value"
    # No ISA in the env name, so machine ISA should be added implicitly.
    result = filter_for_env(value, name="py39")
    assert f"{_MACHINE_ISA}_value" in result
    assert "other_value" not in result
