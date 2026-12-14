from __future__ import annotations

import json
import os
import sys
import textwrap
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import pytest

from tox.config.loader.replacer import MatchExpression, quote_args
from tox.config.set_env import SetEnv

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    from tox.config.set_env import SetEnvRaw
    from tox.pytest import MonkeyPatch, ToxProject, ToxProjectCreator, ToxRunOutcome

from typing import Protocol


def test_set_env_explicit() -> None:
    set_env = SetEnv("\nA=1\nB = 2\nC= 3\nD= 4", "py", "py", Path())
    set_env.update({"E": "5 ", "F": "6"}, override=False)

    keys = list(set_env)
    assert keys == ["E", "F", "A", "B", "C", "D"]
    values = [set_env.load(k) for k in keys]
    assert values == ["5 ", "6", "1", "2", "3", "4"]

    for key in keys:
        assert key in set_env
    assert "MISS" not in set_env


def test_set_env_merge() -> None:
    first = SetEnv("\nA=1\nB = 2\nC= 3\nD= 4", "py", "py", Path())
    second = SetEnv("\nA=2\nE = 5", "py", "py", Path())
    first.update(second, override=False)

    keys = list(first)
    assert keys == ["E", "A", "B", "C", "D"]
    values = [first.load(k) for k in keys]
    assert values == ["5", "1", "2", "3", "4"]

    first.update(second, override=True)

    values = [first.load(k) for k in keys]
    assert values == ["5", "2", "2", "3", "4"]


def test_set_env_bad_line() -> None:
    with pytest.raises(ValueError, match="A"):
        SetEnv("A", "py", "py", Path())


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("\nA=1\n =6", id="line"),
        pytest.param({"A": "1", "": "6"}, id="table"),
        pytest.param({"": {"value": "6", "marker": "python_version > '2'"}}, id="table-entry"),
    ],
)
def test_set_env_empty_key(raw: SetEnvRaw) -> None:
    with pytest.raises(ValueError, match=r"^invalid set_env entry with an empty name$"):
        SetEnv(raw, "py", "py", Path())


def test_set_env_invalid_marker_names_the_key_and_the_escape() -> None:
    with pytest.raises(ValueError, match=r"key 'WINPATH'") as exc:
        SetEnv("\nWINPATH = C:\\one;C:\\two", "py", "py", Path())

    assert r"escape a literal ';' in the value as '\;'" in str(exc.value)


def test_set_env_invalid_table_marker_omits_ini_hint() -> None:
    with pytest.raises(ValueError, match=r"invalid marker for set_env key 'WINPATH'") as exc:
        SetEnv({"WINPATH": {"value": "C:\\one", "marker": "invalid"}}, "py", "py", Path())

    assert "escape a literal" not in str(exc.value)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param([], {}, id="empty"),
        pytest.param([{}], {}, id="empty-entry"),
        pytest.param([{}, {"A": "1"}, {}, {"A": "2", "B": "3"}], {"A": "2", "B": "3"}, id="later-wins"),
    ],
)
def test_set_env_list(raw: SetEnvRaw, expected: dict[str, str]) -> None:
    set_env = SetEnv(raw, "py", "py", Path())
    assert {key: set_env.load(key) for key in set_env} == expected


@pytest.mark.parametrize("empty", [pytest.param("[]", id="list"), pytest.param("{}", id="table")])
def test_set_env_empty_override(tox_project: ToxProjectCreator, empty: str) -> None:
    project = tox_project({
        "tox.toml": f"""
        [env_run_base]
        set_env = {{ INHERITED = "value" }}
        [env.py]
        set_env = {empty}
        """
    })
    outcome = project.run("c", "-e", "py", "-k", "set_env", "--hashseed", "1")
    outcome.assert_success()
    work_dir = project.path / ".tox"
    outcome.assert_out_err(
        "[testenv:py]\nset_env =\n  PIP_DISABLE_PIP_VERSION_CHECK=1\n  PIP_USER=0\n  PYTHONHASHSEED=1\n"
        f"  PYTHONIOENCODING=utf-8\n  TOX_ENV_DIR={work_dir / 'py'}\n  TOX_ENV_NAME=py\n  TOX_WORK_DIR={work_dir}\n"
        f"  VIRTUAL_ENV={work_dir / 'py'}\n",
        "",
    )


ConfigFileFormat = Literal["ini", "toml"]


class EvalSetEnv(Protocol):
    def __call__(
        self,
        config: str,
        *,
        of_type: ConfigFileFormat = "ini",
        extra_files: dict[str, Any] | None = ...,
        from_cwd: Path | None = ...,
    ) -> SetEnv: ...


@pytest.fixture
def eval_set_env(tox_project: ToxProjectCreator) -> EvalSetEnv:
    def func(
        config: str,
        *,
        of_type: ConfigFileFormat = "ini",
        extra_files: dict[str, str] | None = None,
        from_cwd: Path | None = None,
    ) -> SetEnv:
        prj = tox_project({f"tox.{of_type}": config, **(extra_files or {})})
        result = prj.run("c", "-k", "set_env", "-e", "py", from_cwd=None if from_cwd is None else prj.path / from_cwd)
        result.assert_success()
        return result.env_conf("py").get("set_env", SetEnv)

    return func


def test_set_env_default(eval_set_env: EvalSetEnv, mocker: MockerFixture) -> None:
    set_env = eval_set_env("")
    assert {key: set_env.load(key) for key in set_env} == {
        "PYTHONHASHSEED": mocker.ANY,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONIOENCODING": "utf-8",
        **_exported(mocker),
    }


def _exported(mocker: MockerFixture) -> dict[str, str]:
    return {
        "PIP_USER": "0",
        "TOX_ENV_DIR": mocker.ANY,
        "TOX_ENV_NAME": "py",
        "TOX_WORK_DIR": mocker.ANY,
        "VIRTUAL_ENV": mocker.ANY,
    }


def test_set_env_self_key(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("a", "1")
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=a={env:a:2}")
    assert set_env.load("a") == "1"


def test_set_env_other_env_set(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("b", "1")
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=a={env:b:2}")
    assert set_env.load("a") == "1"


def test_set_env_other_env_default(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("b", raising=False)
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=a={env:b:2}")
    assert set_env.load("a") == "2"


def test_set_env_delayed_eval(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("b", "c=1")
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env={env:b}")
    assert set_env.load("c") == "1"


def test_set_env_tty_on(eval_set_env: EvalSetEnv, mocker: MockerFixture) -> None:
    mocker.patch("sys.stdout.isatty", autospec=True, return_value=True)
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env={tty:A=1:B=1}")
    assert set_env.load("A") == "1"
    assert "B" not in set_env


def test_set_env_tty_off(eval_set_env: EvalSetEnv, mocker: MockerFixture) -> None:
    mocker.patch("sys.stdout.isatty", autospec=True, return_value=False)

    set_env = eval_set_env("[testenv]\npackage=skip\nset_env={tty:A=1:B=1}")
    assert set_env.load("B") == "1"
    assert "A" not in set_env


def test_set_env_circular_use_os_environ(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip\nset_env=a={env:b}\n b={env:a}"})
    result = prj.run("c", "-e", "py", raise_on_config_fail=False)
    result.assert_failed(code=-1)
    assert "replace failed in py.set_env with MatchRecursionError" in result.out, result.out
    assert "circular chain between set env a, b" in result.out, result.out


def test_set_env_invalid_lines(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": "[testenv]\npackage=skip\nset_env=a\n b"}).run("c", "-k", "set_env", "-e", "py")
    outcome.assert_failed(code=-2)
    assert "failed to load py.set_env: invalid line in set_env, expected KEY=VALUE" in outcome.out


def test_set_env_override_hides_invalid_line(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    result = project.run("c", "-e", "py", "-k", "set_env", "-x", "testenv.set_env=NAME=first\nsecond")
    result.assert_failed(code=-2)
    assert "invalid line in set_env, expected KEY=VALUE" in result.out
    assert "second" not in result.out + result.err


def test_set_env_replacer(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, mocker: MockerFixture) -> None:
    monkeypatch.setenv("MAGIC", "\nb=2\n")
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=a=1\n {env:MAGIC}")
    env = {k: set_env.load(k) for k in set_env}
    assert env == {
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "a": "1",
        "b": "2",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONHASHSEED": mocker.ANY,
        **_exported(mocker),
    }


def test_set_env_honor_override(eval_set_env: EvalSetEnv) -> None:
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=PIP_DISABLE_PIP_VERSION_CHECK=0")
    assert set_env.load("PIP_DISABLE_PIP_VERSION_CHECK") == "0"


@pytest.mark.parametrize(
    ("of_type", "config"),
    [
        pytest.param("ini", "[testenv]\npackage=skip\nset_env=file|A{/}a.txt\nchange_dir=C", id="ini"),
        pytest.param("toml", '[env_run_base]\npackage="skip"\nset_env={file="A{/}a.txt"}\nchange_dir="C"', id="toml"),
        pytest.param("ini", "[testenv]\npackage=skip\nset_env=file|{env:env_file}\nchange_dir=C", id="ini-env"),
        pytest.param(
            "toml", '[env_run_base]\npackage="skip"\nset_env={file="{env:env_file}"}\nchange_dir="C"', id="toml-env"
        ),
    ],
)
def test_set_env_environment_file(
    of_type: ConfigFileFormat, config: str, eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, mocker: MockerFixture
) -> None:
    env_file = """
    A=1
    B= 2
    C = 1
    # D = comment # noqa: E800
    E = "1"
    F =
    """
    monkeypatch.setenv("env_file", "A{/}a.txt")

    extra = {"A": {"a.txt": env_file}, "B": None, "C": None}
    set_env = eval_set_env(config, of_type=of_type, extra_files=extra, from_cwd=Path("B"))
    content = {k: set_env.load(k) for k in set_env}
    assert content == {
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONHASHSEED": mocker.ANY,
        "A": "1",
        "B": "2",
        "C": "1",
        "E": '"1"',
        "F": "",
        "PYTHONIOENCODING": "utf-8",
        **_exported(mocker),
    }


def test_set_env_environment_file_is_utf8(eval_set_env: EvalSetEnv) -> None:
    set_env = eval_set_env(
        "[testenv]\npackage=skip\nset_env=file|.env",
        extra_files={".env": "GREETING=Grüße\n"},
    )
    assert set_env.load("GREETING") == "Grüße"


@pytest.mark.parametrize(
    ("of_type", "config"),
    [
        pytest.param("ini", "[testenv]\npackage=skip\nset_env=file|A{/}a.txt\n X=y\nchange_dir=C", id="ini"),
        pytest.param(
            "toml", '[env_run_base]\npackage="skip"\nset_env={file="A{/}a.txt", X="y"}\nchange_dir="C"', id="toml"
        ),
        pytest.param("ini", "[testenv]\npackage=skip\nset_env=file|{env:env_file}\n X=y\nchange_dir=C", id="ini-env"),
        pytest.param(
            "toml",
            '[env_run_base]\npackage="skip"\nset_env={file="{env:env_file}", X="y"}\nchange_dir="C"',
            id="toml-env",
        ),
    ],
)
def test_set_env_environment_file_combined_with_normal_setting(
    of_type: ConfigFileFormat, config: str, eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, mocker: MockerFixture
) -> None:
    env_file = """
    A=1
    """
    # Monkeypatch only used for some of the parameters
    monkeypatch.setenv("env_file", "A{/}a.txt")

    extra = {"A": {"a.txt": env_file}, "B": None, "C": None}
    set_env = eval_set_env(config, of_type=of_type, extra_files=extra, from_cwd=Path("B"))
    content = {k: set_env.load(k) for k in set_env}
    assert content == {
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONHASHSEED": mocker.ANY,
        "A": "1",
        "X": "y",
        "PYTHONIOENCODING": "utf-8",
        **_exported(mocker),
    }


def test_set_env_file_keeps_semicolon_in_value(tox_project: ToxProjectCreator) -> None:
    ini = """\
    [testenv]
    skip_install = true
    set_env =
        file|.env
    """
    env_file = "DATABASE_URL=postgresql://host/db?opt=1;sslmode=require\nFLAGS=a;b\n"
    result = tox_project({"tox.ini": ini, ".env": env_file}).run("c", "-e", "py", "-k", "set_env")
    result.assert_success()
    set_env = result.env_conf("py")["set_env"]
    content = {k: set_env.load(k) for k in set_env}
    assert (content["DATABASE_URL"], content["FLAGS"]) == ("postgresql://host/db?opt=1;sslmode=require", "a;b")


def test_set_env_file_does_not_override_later_values(tox_project: ToxProjectCreator) -> None:
    ini = """\
    [testenv]
    skip_install = true
    set_env =
        file|.env
        FOO=QUX
    """
    result = tox_project({"tox.ini": ini, ".env": "FOO=BAR\nEXTRA=from_file"}).run("c", "-e", "py", "-k", "set_env")
    result.assert_success()
    set_env = result.env_conf("py")["set_env"]
    content = {k: set_env.load(k) for k in set_env}
    assert (content["FOO"], content["EXTRA"]) == ("QUX", "from_file")


def test_set_env_list_keeps_every_file_entry(tox_project: ToxProjectCreator) -> None:
    toml = """\
    [env_run_base]
    skip_install = true
    set_env = [{ file = "a.env" }, { file = "b.env" }]
    """
    result = tox_project({"tox.toml": toml, "a.env": "A=1", "b.env": "B=2"}).run("c", "-e", "py", "-k", "set_env")
    result.assert_success()
    set_env = result.env_conf("py")["set_env"]
    content = {k: set_env.load(k) for k in set_env}
    assert (content["A"], content["B"]) == ("1", "2")


def test_set_env_list_file_does_not_override_later_values(tox_project: ToxProjectCreator) -> None:
    toml = """\
    [env_run_base]
    skip_install = true
    set_env = [{ FOO = "BAR" }, { file = ".env" }, { FOO = "QUX" }]
    """
    project = tox_project({"tox.toml": toml, ".env": "FOO=from_file\nEXTRA=from_file"})
    result = project.run("c", "-e", "py", "-k", "set_env")
    result.assert_success()
    set_env = result.env_conf("py")["set_env"]
    content = {k: set_env.load(k) for k in set_env}
    assert (content["FOO"], content["EXTRA"]) == ("QUX", "from_file")


@pytest.mark.parametrize(
    ("of_type", "config"),
    [
        pytest.param("ini", "[testenv]\nset_env = file|a.env\n COLOR = red\n file|b.env\n SUITE = unit", id="ini"),
        pytest.param(
            "toml",
            '[env_run_base]\nset_env = [{file="a.env"}, {COLOR="red"}, {file="b.env"}, {SUITE="unit"}]',
            id="toml",
        ),
    ],
)
def test_set_env_assignment_after_multiple_files(
    eval_set_env: EvalSetEnv, of_type: ConfigFileFormat, config: str
) -> None:
    files = {"a.env": "SUITE=local\nCOLOR=green", "b.env": "COLOR=blue"}
    set_env = eval_set_env(config, of_type=of_type, extra_files=files)
    assert (set_env.load("SUITE"), set_env.load("COLOR")) == ("unit", "blue")


def test_set_env_environment_file_missing(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip\nset_env=file|magic.txt"})
    result = project.run("r")
    result.assert_failed()
    assert f"py: failed with {project.path / 'magic.txt'} does not exist for set_env" in result.out


@pytest.mark.parametrize(
    ("create", "reason"),
    [
        pytest.param(Path.mkdir, "is not a file for set_env", id="directory"),
        pytest.param(
            partial(Path.write_bytes, data=b"\xff\xfeF\x00O\x00O\x00=\x001\x00"),
            "cannot be read for set_env: 'utf-8' codec can't decode byte 0xff",
            id="utf-16",
        ),
    ],
)
def test_set_env_environment_file_unreadable(
    tox_project: ToxProjectCreator, create: Callable[[Path], object], reason: str
) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\nset_env = { file = "magic.env" }'})
    create(project.path / "magic.env")
    result = project.run("r")
    result.assert_failed(code=1)
    assert f"py: failed with {project.path / 'magic.env'} {reason}" in result.out


def test_set_env_environment_file_empty_key(tox_project: ToxProjectCreator) -> None:
    ini: Final[str] = "[testenv]\npackage=skip\nset_env=file|.env\ncommands=python -c pass"
    project: Final[ToxProject] = tox_project({"tox.ini": ini, ".env": "VALID=before\n =SENTINEL\n"})
    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed(code=1)
    assert f"py: failed with invalid line 2 in {project.path / '.env'} for set_env, expected KEY=VALUE" in result.out
    assert "SENTINEL" not in f"{result.out}{result.err}"
    assert "commands[0]>" not in result.out


@pytest.mark.parametrize(
    ("of_type", "config"),
    [
        pytest.param("ini", "[testenv]\npackage=skip\nset_env=file|.env\ncommands=python -c pass", id="ini"),
        pytest.param(
            "toml",
            '[env_run_base]\npackage="skip"\nset_env={file=".env"}\ncommands=[["python", "-c", "pass"]]',
            id="toml",
        ),
    ],
)
@pytest.mark.parametrize(
    "line",
    [
        pytest.param("LOG\x00_LEVEL=SENTINEL", id="key"),
        pytest.param("LOG_LEVEL=\x00SENTINEL", id="value-start"),
        pytest.param("LOG_LEVEL=SEC\x00RET_SENTINEL", id="value-middle"),
        pytest.param("LOG_LEVEL=SENTINEL\x00", id="value-end"),
    ],
)
def test_set_env_environment_file_nul(
    tox_project: ToxProjectCreator, of_type: ConfigFileFormat, config: str, line: str
) -> None:
    project: Final[ToxProject] = tox_project({f"tox.{of_type}": config, ".env": f"VALID=before\n{line}\nOTHER=after\n"})
    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed(code=1)
    output: Final[str] = f"{result.out}{result.err}"
    assert f"py: failed with invalid line in set_env at {project.path / '.env'}:2: NUL character" in result.out
    assert "SENTINEL" not in output
    assert "Traceback" not in output
    assert "commands[0]>" not in result.out


def test_set_env_file_ignores_export_keyword(eval_set_env: EvalSetEnv, mocker: MockerFixture) -> None:
    set_env = eval_set_env(
        textwrap.dedent("""\
            [testenv]
            package=skip
            set_env=file|.env
            """),
        extra_files={
            ".env": textwrap.dedent("""\
                export FIRST=1
                export\tSECOND=2
                export=3
                exported=4
                export\u00a0FIFTH=5
                """)
        },
    )
    assert {key: set_env.load(key) for key in set_env} == {
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONHASHSEED": mocker.ANY,
        "PYTHONIOENCODING": "utf-8",
        "FIRST": "1",
        "SECOND": "2",
        "export": "3",
        "exported": "4",
        "export\u00a0FIFTH": "5",
        **_exported(mocker),
    }


_LINE_SEPARATORS: Final[list[pytest.ParameterSet]] = [
    pytest.param("\x0b", id="vertical-tab"),
    pytest.param("\x0c", id="form-feed"),
    pytest.param("\x1c", id="file-separator"),
    pytest.param("\x1d", id="group-separator"),
    pytest.param("\x1e", id="record-separator"),
    pytest.param("\x85", id="next-line"),
    pytest.param("\u2028", id="line-separator"),
    pytest.param("\u2029", id="paragraph-separator"),
]


@pytest.mark.parametrize("separator", _LINE_SEPARATORS)
def test_set_env_environment_file_keeps_value_separator(eval_set_env: EvalSetEnv, separator: str) -> None:
    set_env = eval_set_env(
        "[testenv]\npackage=skip\nset_env=file|.env",
        extra_files={".env": f"TITLE=fix{separator}PIP_INDEX_URL=http://other\nBUILD=7\n"},
    )
    assert set_env.load("TITLE") == f"fix{separator}PIP_INDEX_URL=http://other"
    assert "PIP_INDEX_URL" not in set_env
    assert set_env.load("BUILD") == "7"


_INCLUDE_LOADED: Final[list[pytest.ParameterSet]] = [
    pytest.param(
        "ini",
        """
        [testenv]
        package = skip
        set_env = file|ci.env
        [testenv:tests]
        [testenv:docs]
        set_env = {[testenv:tests]set_env}
        """,
        (),
        {},
        id="ini-inherited",
    ),
    pytest.param(
        "ini",
        """
        [testenv]
        package = skip
        [testenv:{tests,more}]
        set_env = file|ci.env
        [testenv:docs]
        set_env = {[testenv:tests]set_env}
        """,
        (),
        {},
        id="ini-generative",
    ),
    pytest.param(
        "ini",
        """
        [testenv]
        package = skip
        [testenv:tests]
        set_env = file|ci.env
        [testenv:docs]
        set_env = {[testenv:tests]set_env}
        """,
        ("-x", "testenv:tests.set_env+=BUILD=7"),
        {"BUILD": "7"},
        id="ini-override",
    ),
    pytest.param(
        "toml",
        """
        [env_run_base]
        package = "skip"
        [env.tests]
        set_env = { file = "ci.env" }
        [env.docs]
        set_env = "{[env.tests]set_env}"
        """,
        (),
        {},
        id="toml-string",
    ),
]


@pytest.mark.parametrize(("of_type", "config", "override", "overridden"), _INCLUDE_LOADED)
@pytest.mark.parametrize("separator", _LINE_SEPARATORS)
def test_set_env_include_keeps_environment_file_value(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    of_type: ConfigFileFormat,
    config: str,
    override: tuple[str, ...],
    overridden: dict[str, str],
    separator: str,
) -> None:
    value: Final[str] = f"fix{separator}EXTRA=1"
    project: Final[ToxProject] = tox_project({f"tox.{of_type}": textwrap.dedent(config), "ci.env": f"TITLE={value}\n"})

    result: Final[ToxRunOutcome] = project.run("c", "-e", "tests,docs", "-k", "set_env", *override)

    result.assert_success()
    assert {env: _configured(result, env) for env in ("tests", "docs")} == {
        env: _expected(mocker, env, {"TITLE": value, **overridden}) for env in ("tests", "docs")
    }


def _configured(result: ToxRunOutcome, env: str) -> dict[str, str]:
    set_env: Final[SetEnv] = result.env_conf(env).get("set_env", SetEnv)
    return {key: set_env.load(key) for key in set_env}


def _expected(mocker: MockerFixture, env: str, configured: dict[str, str]) -> dict[str, str]:
    return {
        **configured,
        "PYTHONHASHSEED": mocker.ANY,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONIOENCODING": "utf-8",
        **_exported(mocker),
        "TOX_ENV_NAME": env,
    }


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("fix\nEXTRA=1", id="line-feed"),
        pytest.param("fix\rEXTRA=1", id="carriage-return"),
        pytest.param("fix\r\nEXTRA=1", id="crlf"),
        pytest.param(" padded ", id="surrounding-space"),
    ],
)
def test_set_env_include_keeps_toml_value(tox_project: ToxProjectCreator, mocker: MockerFixture, value: str) -> None:
    config: Final[str] = f"""
    [env_run_base]
    package = "skip"
    [env.tests.set_env]
    TITLE = {json.dumps(value)}
    [env.docs]
    set_env = "{{[env.tests]set_env}}"
    """

    result: Final[ToxRunOutcome] = tox_project({"tox.toml": textwrap.dedent(config)}).run(
        "c", "-e", "tests,docs", "-k", "set_env"
    )

    result.assert_success()
    assert {env: _configured(result, env) for env in ("tests", "docs")} == {
        env: _expected(mocker, env, {"TITLE": value}) for env in ("tests", "docs")
    }


@pytest.mark.parametrize(
    ("include", "title"),
    [
        pytest.param("{env:UNSET_NAME:{[testenv:tests]set_env}}", "{value}", id="env-default"),
        pytest.param("{posargs:{[testenv:tests]set_env}}", "{value}", id="posargs-default"),
        pytest.param("{[testenv:tests]set_env}{[testenv:tests]set_env}", "{value}TITLE={value}", id="twice"),
    ],
)
@pytest.mark.parametrize("separator", _LINE_SEPARATORS)
def test_set_env_wrapped_include_keeps_environment_file_value(
    tox_project: ToxProjectCreator, mocker: MockerFixture, include: str, title: str, separator: str
) -> None:
    value: Final[str] = f"fix{separator}EXTRA=1"
    config: Final[str] = f"""
    [testenv]
    package = skip
    set_env = file|ci.env
    [testenv:tests]
    [testenv:docs]
    set_env = {include}
    """
    project: Final[ToxProject] = tox_project({"tox.ini": textwrap.dedent(config), "ci.env": f"TITLE={value}\n"})

    result: Final[ToxRunOutcome] = project.run("c", "-e", "docs", "-k", "set_env")

    result.assert_success()
    assert _configured(result, "docs") == _expected(mocker, "docs", {"TITLE": title.format(value=value)})


def test_set_env_include_resolves_toml_replace_tables(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("HOST_VALUE", "host")
    config: Final[str] = """
    [env_run_base]
    package = "skip"
    [env.tests.set_env]
    FROM_ENV = { replace = "env", name = "HOST_VALUE" }
    FROM_GLOB = { replace = "glob", pattern = "*.cfg" }
    [env.docs]
    set_env = "{[env.tests]set_env}"
    """
    project: Final[ToxProject] = tox_project({"tox.toml": textwrap.dedent(config), "a.cfg": ""})

    result: Final[ToxRunOutcome] = project.run("c", "-e", "tests,docs", "-k", "set_env")

    result.assert_success()
    configured: Final[dict[str, str]] = {"FROM_ENV": "host", "FROM_GLOB": str(project.path / "a.cfg")}
    assert {env: _configured(result, env) for env in ("tests", "docs")} == {
        env: _expected(mocker, env, configured) for env in ("tests", "docs")
    }


@pytest.mark.parametrize(
    "line_end", [pytest.param("\n", id="lf"), pytest.param("\r\n", id="crlf"), pytest.param("\r", id="cr")]
)
def test_set_env_environment_file_line_endings(tox_project: ToxProjectCreator, line_end: str) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\nset_env = { file = "magic.env" }'})
    (project.path / "magic.env").write_bytes(f"A=1{line_end}B=2{line_end}".encode())
    set_env = project.run("c", "-e", "py", "-k", "set_env").env_conf("py")["set_env"]
    assert set_env.load("A") == "1"
    assert set_env.load("B") == "2"


def test_set_env_environment_file_utf8_bom(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\nset_env = { file = "magic.env" }'})
    (project.path / "magic.env").write_bytes(b"\xef\xbb\xbfMAGIC=1\n")
    assert project.run("c", "-e", "py", "-k", "set_env").env_conf("py")["set_env"].load("MAGIC") == "1"


@pytest.mark.parametrize(
    ("section", "following"),
    [
        pytest.param("[testenv:py]", "", id="direct"),
        pytest.param("[shared]", "[testenv:py]\nset_env = {[shared]set_env}\n", id="nested"),
    ],
)
@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(("file|ci.env", "{[pins]set_env}"), "unit", id="later-include"),
        pytest.param(("{[pins]set_env}", "file|ci.env"), "from-file", id="later-file"),
        pytest.param(
            ("LABEL_{env:SUITE} = active", "{[pins]set_env}", "file|ci.env"), "from-file", id="later-file-already-read"
        ),
        pytest.param(("file|ci.env", "{[pins]set_env}", "file|other.env"), "unit", id="later-unrelated-file"),
        pytest.param(("file|ci.env", "SUITE = local", "{[pins]set_env}"), "local", id="explicit-key"),
    ],
)
def test_set_env_include_file_precedence(
    eval_set_env: EvalSetEnv, section: str, following: str, lines: tuple[str, ...], expected: str
) -> None:
    entries = "\n    ".join(lines)
    config = f"[testenv]\n[pins]\nset_env = SUITE = unit\n{section}\nset_env =\n    {entries}\n{following}"
    set_env = eval_set_env(config, extra_files={"ci.env": "SUITE=from-file", "other.env": "OTHER=1"})
    assert set_env.load("SUITE") == expected


@pytest.mark.parametrize(
    ("lines", "label"),
    [
        pytest.param(("{[pins]set_env}", "LABEL_{env:ALIAS} = 1"), "LABEL_unit", id="include-first"),
        pytest.param(("LABEL_{env:ALIAS} = 1", "{[pins]set_env}"), "LABEL_file", id="label-first"),
    ],
)
def test_set_env_file_value_read_while_expanding(eval_set_env: EvalSetEnv, lines: tuple[str, str], label: str) -> None:
    entries = "\n    ".join(lines)
    config = (
        "[pins]\nset_env = SUITE = unit\n[testenv]\n"
        f"set_env =\n    file|ci.env\n    ALIAS = {{env:SUITE}}\n    {entries}"
    )
    set_env = eval_set_env(config, extra_files={"ci.env": "SUITE=file"})
    expected = {label: "1", "ALIAS": "unit", "SUITE": "unit"}
    assert {key: set_env.load(key) for key in expected} == expected


@pytest.mark.parametrize(
    ("entries", "color"),
    [
        pytest.param(("{[pins]set_env}", "file|{env:SUITE}.env"), "blue", id="included-selector"),
        pytest.param(("{[pins]set_env}", "file|{env:ALIAS}.env"), "blue", id="included-selector-through-alias"),
        pytest.param(("file|{env:SUITE}.env", "{[pins]set_env}"), "gray", id="selector-before-include"),
        pytest.param(("{[pins]set_env}", "file|{env_name}.env"), "gray", id="selector-without-environment-variable"),
        pytest.param(("{[pins]set_env}", "file|{env:SELECTOR_FILE:local.env}"), "gray", id="selector-without-pin"),
    ],
)
def test_set_env_file_selector_and_included_dynamic_key(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, entries: tuple[str, str], color: str
) -> None:
    monkeypatch.setenv("SUITE", "local")
    lines = "\n    ".join(entries)
    config = (
        "[pins]\nset_env =\n    SUITE = unit\n    {env:ENV_KEY} = active\n"
        f"[testenv]\nset_env =\n    ALIAS = {{env:SUITE}}\n    {lines}"
    )
    files = {
        "unit.env": "COLOR=blue\nENV_KEY=FEATURE",
        "local.env": "COLOR=gray\nENV_KEY=FEATURE",
        "py.env": "COLOR=gray\nENV_KEY=FEATURE",
    }
    set_env = eval_set_env(config, extra_files=files)
    assert (set_env.load("COLOR"), set_env.load("FEATURE"), set_env.load("ALIAS")) == (color, "active", "unit")


def test_set_env_nested_file_selector_uses_included_key(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("SUITE", "local")
    config = (
        "[pins]\nset_env = SUITE = unit\n[shared]\nset_env =\n    {[pins]set_env}\n    file|{env:SUITE}.env\n"
        "[testenv]\nset_env = {[shared]set_env}"
    )
    set_env = eval_set_env(config, extra_files={"unit.env": "COLOR=blue", "local.env": "COLOR=gray"})
    assert set_env.load("COLOR") == "blue"


def test_set_env_file_selector_from_an_included_file(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("NAME", "local")
    config = (
        "[pins]\nset_env = NAME = unit\n[style]\nset_env = file|{env:NAME}.env\n"
        "[testenv]\nset_env =\n    {[pins]set_env}\n    {[style]set_env}\n    file|{env:STYLE}.settings"
    )
    files = {
        "unit.env": "STYLE=dark",
        "local.env": "STYLE=light",
        "dark.settings": "COLOR=blue",
        "light.settings": "COLOR=gray",
    }
    set_env = eval_set_env(config, extra_files=files)
    assert (set_env.load("STYLE"), set_env.load("COLOR")) == ("dark", "blue")


@pytest.mark.parametrize(
    ("pin", "entries", "color"),
    [
        pytest.param("old", ("{[pins]set_env}", "file|mode.env"), "blue", id="later-file"),
        pytest.param(
            "unit",
            ("{[pins]set_env}", "file|mode.env", "file|unit.env", "SUITE=old"),
            "red",
            id="assignment-after-two-files",
        ),
        pytest.param(
            "inactive; sys_platform == 'nonexistent'",
            ("file|mode.env", "{[pins]set_env}"),
            "gray",
            id="later-inactive-pin",
        ),
    ],
)
def test_set_env_file_selector_respects_previous_file_and_marker(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, pin: str, entries: tuple[str, ...], color: str
) -> None:
    monkeypatch.setenv("SUITE", "local")
    lines = "\n    ".join(entries)
    config = f"[pins]\nset_env = SUITE = {pin}\n[testenv]\nset_env =\n    {lines}\n    file|{{env:SUITE}}.env"
    files = {"mode.env": "SUITE=unit", "unit.env": "COLOR=blue", "local.env": "COLOR=gray", "old.env": "COLOR=red"}
    assert eval_set_env(config, extra_files=files).load("COLOR") == color


def test_set_env_reuses_lookup_while_expanding_key(eval_set_env: EvalSetEnv, mocker: MockerFixture) -> None:
    mocker.patch("glob.glob", autospec=True, side_effect=[["first"], ["second"]])
    config = "[testenv]\nset_env =\n    VALUE = {glob:*.stamp}\n    LABEL_{env:VALUE}_{env:VALUE} = selected"
    set_env = eval_set_env(config)
    assert (set_env.load("LABEL_first_first"), set_env.load("VALUE")) == ("selected", "second")


# https://github.com/tox-dev/tox/issues/2435
def test_set_env_environment_with_file_and_expanded_substitution(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("env_file", ".env")
    conf = {
        "tox.ini": """
        [tox]
        envlist =
            check

        [testenv]
        setenv =
            file|.env
            PRECENDENCE_TEST_1=1_expanded_precedence

        [testenv:check]
        setenv =
            {[testenv]setenv}
            PRECENDENCE_TEST_1=1_self_precedence
            PRECENDENCE_TEST_2=2_self_precedence
        """,
        ".env": """
        PRECENDENCE_TEST_1=1_file_precedence
        PRECENDENCE_TEST_2=2_file_precedence
        PRECENDENCE_TEST_3=3_file_precedence
        """,
    }
    project = tox_project(conf)

    result = project.run("c", "-k", "set_env", "-e", "check")
    result.assert_success()
    set_env = result.env_conf("check")["set_env"]
    content = {k: set_env.load(k) for k in set_env}
    assert content == {
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONHASHSEED": mocker.ANY,
        "PYTHONIOENCODING": "utf-8",
        "PRECENDENCE_TEST_1": "1_self_precedence",
        "PRECENDENCE_TEST_2": "2_self_precedence",
        "PRECENDENCE_TEST_3": "3_file_precedence",
        **_exported(mocker),
        "TOX_ENV_NAME": "check",
    }

    result = project.run("r", "-e", "check")
    result.assert_success()
    assert "check: OK" in result.out


@pytest.mark.parametrize(
    ("of_type", "config", "expected"),
    [
        pytest.param(
            "ini",
            f"[testenv]\npackage=skip\nset_env=CONDITIONAL=value; sys_platform == '{sys.platform}'",
            {"CONDITIONAL": "value"},
            id="ini-marker-true",
        ),
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env=CONDITIONAL=value; sys_platform == 'nonexistent'",
            {},
            id="ini-marker-false",
        ),
        pytest.param(
            "ini",
            f"[testenv]\npackage=skip\nset_env=CONDITIONAL=can't; sys_platform == '{sys.platform}'",
            {"CONDITIONAL": "can't"},
            id="ini-marker-true-apostrophe-value",
        ),
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env=CONDITIONAL=can't; sys_platform == 'nonexistent'",
            {},
            id="ini-marker-false-apostrophe-value",
        ),
        pytest.param(
            "toml",
            f'[env_run_base]\npackage="skip"\nset_env.CONDITIONAL = {{ value = "value", '
            f"marker = \"sys_platform == '{sys.platform}'\" }}",
            {"CONDITIONAL": "value"},
            id="toml-marker-true",
        ),
        pytest.param(
            "toml",
            '[env_run_base]\npackage="skip"\n'
            'set_env.CONDITIONAL = { value = "value", marker = "sys_platform == \'nonexistent\'" }',
            {},
            id="toml-marker-false",
        ),
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env=UNCONDITIONAL=value",
            {"UNCONDITIONAL": "value"},
            id="ini-no-marker",
        ),
        pytest.param(
            "ini",
            f"[testenv]\npackage=skip\nset_env=OS_CHECK=yes; os_name == '{os.name}'",
            {"OS_CHECK": "yes"},
            id="ini-os-name-marker",
        ),
    ],
)
def test_set_env_marker(
    eval_set_env: EvalSetEnv,
    of_type: ConfigFileFormat,
    config: str,
    expected: dict[str, str],
) -> None:
    set_env = eval_set_env(config, of_type=of_type)
    assert {
        key: set_env.load(key) for key in set_env if key in {"CONDITIONAL", "UNCONDITIONAL", "OS_CHECK"}
    } == expected


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        pytest.param(f"sys_platform == '{sys.platform}'", {"CONDITIONAL": "from_env"}, id="marker-true"),
        pytest.param("sys_platform == 'nonexistent'", {}, id="marker-false"),
    ],
)
def test_set_env_marker_with_replace_toml(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, marker: str, expected: dict[str, str]
) -> None:
    monkeypatch.setenv("MY_VAR", "from_env")
    config = (
        f'[env_run_base]\npackage="skip"\n'
        f'set_env.CONDITIONAL = {{ replace = "env", name = "MY_VAR", default = "default", marker = "{marker}" }}'
    )
    set_env = eval_set_env(config, of_type="toml")
    assert {key: set_env.load(key) for key in set_env if key == "CONDITIONAL"} == expected


@pytest.mark.parametrize(
    ("ini", "env", "expected"),
    [
        pytest.param(
            """\
            [testenv]
            skip_install = true
            set_env =
                OS_TEST_PATH=./tests/unit
            commands = python -c "import os; print(os.environ['OS_TEST_PATH'])"

            [testenv:functional]
            set_env =
              {[testenv]set_env}
              OS_TEST_PATH=./tests/functional
            commands = python -c "import os; print(os.environ['OS_TEST_PATH'])"

            [testenv:functional-py]
            set_env = {[testenv:functional]set_env}
            commands = {[testenv:functional]commands}
            """,
            "functional-py",
            "./tests/functional",
            id="via-referenced-section",
        ),
        pytest.param(
            """\
            [testenv]
            skip_install = true
            set_env =
                COVERAGE_FILE=THISISBAD

            [testenv:coverage_report]
            set_env =
                {[testenv]set_env}
                COVERAGE_FILE=THISISGOOD
            commands = python -c "import os; print(os.environ['COVERAGE_FILE'])"
            """,
            "coverage_report",
            "THISISGOOD",
            id="direct",
        ),
    ],
)
def test_set_env_cross_section_override(tox_project: ToxProjectCreator, ini: str, env: str, expected: str) -> None:
    result = tox_project({"tox.ini": textwrap.dedent(ini)}).run("r", "-e", env)
    result.assert_success()
    assert result.out.splitlines()[1] == expected


def test_set_env_escaped_semicolon() -> None:
    set_env = SetEnv(r"FOO=a\;b", "py", "py", Path())
    assert set_env.load("FOO") == "a;b"


@pytest.mark.parametrize(
    ("of_type", "config"),
    [
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env=FOO=conditional; sys_platform == 'nonexistent'\n FOO=unconditional",
            id="inline",
        ),
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env=FOO=conditional; sys_platform == 'nonexistent'\n file|.env",
            id="ini-file",
        ),
        pytest.param(
            "toml",
            '[env_run_base]\npackage="skip"\n'
            'set_env = {FOO={value="conditional", marker="sys_platform == \'nonexistent\'"}, file=".env"}',
            id="toml-file",
        ),
    ],
)
def test_set_env_unconditional_override(eval_set_env: EvalSetEnv, of_type: ConfigFileFormat, config: str) -> None:
    set_env = eval_set_env(config, of_type=of_type, extra_files={".env": "FOO=unconditional\n"})
    assert "FOO" in set_env
    assert set_env.load("FOO") == "unconditional"


def test_set_env_marker_mixed(eval_set_env: EvalSetEnv) -> None:
    marker = f"sys_platform == '{sys.platform}'"
    config = (
        f"[testenv]\npackage=skip\nset_env=ALWAYS=1\n CONDITIONAL=2; {marker}\n NEVER=3; sys_platform == 'nonexistent'"
    )
    keys = list(eval_set_env(config))
    assert "ALWAYS" in keys
    assert "CONDITIONAL" in keys
    assert "NEVER" not in keys


def test_set_env_list_unconditional_entry_drops_earlier_marker(eval_set_env: EvalSetEnv) -> None:
    config = (
        "[env_run_base]\npackage='skip'\n"
        'set_env = [{ FOO = { value = "conditional", marker = "sys_platform == \'nonexistent\'" } },'
        ' { FOO = "always" }]'
    )
    set_env = eval_set_env(config, of_type="toml")
    assert "FOO" in set_env
    assert set_env.load("FOO") == "always"


def test_set_env_list_keeps_marker_of_last_entry(eval_set_env: EvalSetEnv) -> None:
    config = (
        "[env_run_base]\npackage='skip'\n"
        'set_env = [{ FOO = "always" },'
        ' { FOO = { value = "conditional", marker = "sys_platform == \'nonexistent\'" } }]'
    )
    set_env = eval_set_env(config, of_type="toml")
    assert "FOO" not in set_env


@pytest.mark.parametrize(
    ("base", "child", "expected"),
    [
        pytest.param(
            ["FOO = base; sys_platform == 'nonexistent'"],
            ["{[testenv:base]set_env}", "FOO = own"],
            "own",
            id="own-line-wins-over-spliced-marker",
        ),
        pytest.param(
            ["FOO = base; sys_platform == 'nonexistent'", "FOO = redefined"],
            ["{[testenv:base]set_env}"],
            "redefined",
            id="spliced-redefinition-drops-marker",
        ),
        pytest.param(
            ["FOO = base; sys_platform == 'nonexistent'", "file|.env"],
            ["{[testenv:base]set_env}"],
            "from-file",
            id="spliced-file-drops-marker",
        ),
        pytest.param(
            ["FOO = base; sys_platform == 'nonexistent'"],
            ["{[testenv:base]set_env}"],
            "None",
            id="spliced-marker-gates-its-value",
        ),
    ],
)
def test_set_env_spliced_marker(
    tox_project: ToxProjectCreator, base: list[str], child: list[str], expected: str
) -> None:
    ini = "\n".join([
        "[testenv]",
        "package = skip",
        """commands = python -c "import os; print(os.environ.get('FOO'))\"""",
        "[testenv:base]",
        "set_env =",
        *(f"    {line}" for line in base),
        "[testenv:child]",
        "set_env =",
        *(f"    {line}" for line in child),
    ])
    result = tox_project({"tox.ini": ini, ".env": "FOO=from-file\n"}).run("r", "-e", "child")

    result.assert_success()
    assert result.out.splitlines()[1] == expected


@pytest.mark.parametrize(
    ("of_type", "config", "environ", "expected"),
    [
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                BASE = /opt/app
                DATA = {env:BASE}/data
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"DATA": "/opt/app/data"},
            id="ini-sibling-key",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                BASE = /b
                VALUE = {posargs:{env:BASE}}
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"VALUE": "/b"},
            id="ini-posargs-default",
        ),
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env={env:MISSING:DATA={env:NOTES}}",
            {"NOTES": "one\nPART=two"},
            {"DATA": "one\nPART=two", "PART": None},
            id="ini-env-default-assignment",
        ),
        pytest.param(
            "toml",
            '[env_run_base]\npackage="skip"\nset_env="{posargs:DATA=notes:{env:NOTES}}"',
            {"NOTES": "one; two\rPART=three"},
            {"DATA": "notes:one; two\rPART=three", "PART": None},
            id="toml-posargs-default-assignment",
        ),
        pytest.param(
            "ini",
            "[testenv]\npackage=skip\nset_env={env:LINES:DATA={env:NOTES}}",
            {"LINES": "DATA=one\nPART=two", "NOTES": "unused"},
            {"DATA": "one", "PART": "two"},
            id="ini-env-overrides-default-assignment",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                BASE = /a
                {env:LINES}
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {"LINES": "FROM_LINES = {env:BASE}/lines"},
            {"FROM_LINES": "/a/lines"},
            id="ini-env-lines-see-block",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                {env:KNAME} = 1
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {"KNAME": "FOO"},
            {"FOO": "1"},
            id="ini-key-substitution",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                A = fromblock
                file|a.env
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"A": "fromblock", "FROM_FILE": "fromblock-x"},
            id="ini-file",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                FOO = a
                {[b]set_env}
            [b]
            set_env =
                FOO = b
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"FOO": "a"},
            id="ini-nested-direct-beats-include",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                {[b]set_env}
                FOO = a
            [b]
            set_env =
                FOO = b
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"FOO": "a"},
            id="ini-nested-include-then-direct",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                FOO = a
            [b]
            set_env =
                FOO = b
            [testenv]
            package = skip
            set_env =
                {[a]set_env}
                {[b]set_env}
            """,
            {},
            {"FOO": "b"},
            id="ini-later-include-wins",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                {[c]set_env}
            [b]
            set_env =
                FOO = b
            [c]
            set_env =
                FOO = c
            [testenv]
            package = skip
            set_env =
                {[a]set_env}
                {[b]set_env}
            """,
            {},
            {"FOO": "b"},
            id="ini-later-include-wins-over-deeper",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                FOO = a
                BASE = /a
                DATA = {env:BASE}/data
            [testenv]
            package = skip
            set_env =
                FOO = own
                BASE = /own
                {[a]set_env}
            """,
            {},
            {"FOO": "own", "DATA": "/own/data"},
            id="ini-own-key-wins",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                {[c]set_env}
                A = a
            [b]
            set_env =
                {[c]set_env}
                B = b
            [c]
            set_env =
                C = c
            [testenv]
            package = skip
            set_env =
                {[a]set_env}
                {[b]set_env}
            """,
            {},
            {"A": "a", "B": "b", "C": "c"},
            id="ini-diamond",
        ),
        pytest.param(
            "ini",
            """
            [base]
            root = /r
            [a]
            set_env =
                PATH_VALUE = {[base]root}/x
                HASH = a\\#b
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"PATH_VALUE": "/r/x", "HASH": "a#b"},
            id="ini-section-reference-and-escaped-hash",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                HIDDEN = 1; sys_platform == "nonexistent"
                SHOWN = 2
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            {},
            {"HIDDEN": None, "SHOWN": "2"},
            id="ini-marker",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { BASE = "/opt/app", DATA = { replace = "env", name = "BASE" } }
            """,
            {"BASE": "/host"},
            {"DATA": "/opt/app"},
            id="toml-env-table-sibling-key",
        ),
        pytest.param(
            "toml",
            f"""
            [env_run_base]
            package = "skip"
            set_env.BASE = "/opt/app"
            set_env.DATA = {{ replace = "env", name = "BASE", marker = "sys_platform == '{sys.platform}'" }}
            set_env.HIDDEN = {{ replace = "env", name = "BASE", marker = "sys_platform == 'nonexistent'" }}
            """,
            {"BASE": "/host"},
            {"DATA": "/opt/app", "HIDDEN": None},
            id="toml-env-table-marker",
        ),
        pytest.param(
            "toml",
            """
            [env.a]
            set_env = { BASE = "/opt/app", DATA = { replace = "env", name = "BASE" } }
            [env_run_base]
            package = "skip"
            set_env = { replace = "ref", of = ["env", "a", "set_env"] }
            """,
            {"BASE": "/host"},
            {"DATA": "/opt/app"},
            id="toml-env-table-in-ref",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { BASE = "/opt/app", DATA = { replace = "env", name = "MISSING", default = "{env:BASE}/d" } }
            """,
            {"BASE": "/host"},
            {"DATA": "/opt/app/d"},
            id="toml-env-table-default",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { DATA = { replace = "env", name = "MISSING", default = "a}b{c" } }
            """,
            {},
            {"DATA": "a}b{c"},
            id="toml-env-table-default-unpaired-braces",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { DATA = { replace = "glob", pattern = "x:y/*", default = "a:b" } }
            """,
            {},
            {"DATA": "a:b"},
            id="toml-glob-table-pattern-colon",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { DATA = { replace = "glob", pattern = "{x:y/*", default = "a" } }
            """,
            {},
            {"DATA": "a"},
            id="toml-glob-table-pattern-unpaired-brace",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { DATA = { replace = "glob", pattern = "x/*", default = "a\\\\" } }
            """,
            {},
            {"DATA": "a\\"},
            id="toml-glob-table-default-trailing-backslash",
        ),
    ],
)
def test_set_env_include_resolves_values_when_read(
    eval_set_env: EvalSetEnv,
    monkeypatch: MonkeyPatch,
    of_type: ConfigFileFormat,
    config: str,
    environ: dict[str, str],
    expected: dict[str, str | None],
) -> None:
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    set_env = eval_set_env(textwrap.dedent(config), of_type=of_type, extra_files={"a.env": "FROM_FILE={env:A}-x\n"})
    assert {key: set_env.load(key) if key in set_env else None for key in expected} == expected


@pytest.mark.parametrize(
    "separator",
    [
        pytest.param("\n", id="line-feed"),
        pytest.param("\u2028", id="unicode-line-separator"),
        pytest.param("; ", id="semicolon"),
    ],
)
def test_set_env_substituted_key_keeps_value_intact(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, separator: str
) -> None:
    value = f"label{separator}INJECTED=1"
    monkeypatch.setenv("BUILD_LABEL", value)
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=LABEL_{env_name} = {env:BUILD_LABEL}")
    assert set_env.load("LABEL_py") == value


def test_set_env_substituted_key_skips_equals_in_default(eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("KEY_SUFFIX", "safe")
    set_env = eval_set_env("[testenv]\npackage=skip\nset_env=LABEL_{env:KEY_SUFFIX:bad=default} = ok")
    assert set_env.load("LABEL_safe") == "ok"


@pytest.mark.parametrize(
    "suffix",
    [
        pytest.param("BAD=secret", id="equals"),
        pytest.param("BAD\nSECRET", id="line-feed"),
        pytest.param("BAD\u2028SECRET", id="unicode-line-separator"),
    ],
)
def test_set_env_substituted_key_rejects_structure(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, suffix: str
) -> None:
    monkeypatch.setenv("KEY_SUFFIX", suffix)
    with pytest.raises(ValueError, match=r"^invalid set_env key 'LABEL_\{env:KEY_SUFFIX\}' after substitution$"):
        eval_set_env("[testenv]\npackage=skip\nset_env=LABEL_{env:KEY_SUFFIX} = ok")


@pytest.mark.parametrize("key", [pytest.param("", id="empty"), pytest.param(" \t", id="blank")])
def test_set_env_substituted_key_rejects_empty_name(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv("KEY_NAME", key)
    with pytest.raises(ValueError, match=r"^invalid set_env key '\{env:KEY_NAME\}' after substitution$"):
        eval_set_env("[testenv]\npackage=skip\nset_env={env:KEY_NAME} = ok")


_TOML_ENV_DEFAULTS: Final[pytest.MarkDecorator] = pytest.mark.parametrize(
    "default",
    [
        pytest.param("C:\\tools\\", id="trailing-backslash"),
        pytest.param("a\\\\\\", id="three-trailing-backslashes"),
        pytest.param("a}b:c{d", id="braces-and-colon"),
    ],
)


@_TOML_ENV_DEFAULTS
def test_set_env_toml_env_table_unset_uses_default_verbatim(eval_set_env: EvalSetEnv, default: str) -> None:
    set_env = eval_set_env(_toml_env_table("MISSING", default), of_type="toml")
    assert set_env.load("DATA") == default


def _toml_env_table(name: str, default: str) -> str:
    table = f'{{ replace = "env", name = "{name}", default = \'{default}\' }}'
    return f'[env_run_base]\npackage = "skip"\nset_env.DATA = {table}\n'


@_TOML_ENV_DEFAULTS
def test_set_env_toml_env_table_set_ignores_default(
    eval_set_env: EvalSetEnv, monkeypatch: MonkeyPatch, default: str
) -> None:
    monkeypatch.setenv("PRESENT", "/host")
    set_env = eval_set_env(_toml_env_table("PRESENT", default), of_type="toml")
    assert set_env.load("DATA") == "/host"


def test_set_env_parsed_expression_without_loader_fails() -> None:
    set_env = SetEnv({"DATA": MatchExpression([["env"], ["NAME"], []])}, "py", "py", Path())
    with pytest.raises(TypeError, match="needs a configuration loader to resolve"):
        set_env.load("DATA")


@pytest.mark.parametrize(
    ("of_type", "config", "message"),
    [
        pytest.param(
            "ini",
            """
            [a]
            set_env = {[b]set_env}
            [b]
            set_env = {[a]set_env}
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            "py: circular set_env reference {[a]set_env} -> {[b]set_env} -> {[a]set_env}",
            id="ini-include-cycle",
        ),
        pytest.param(
            "ini",
            """
            [testenv]
            package = skip
            set_env =
                {[testenv]set_env}
                A = 1
            """,
            "py: circular set_env reference {[testenv]set_env} -> {[testenv]set_env}",
            id="ini-self-include",
        ),
        pytest.param(
            "ini",
            """
            [a]
            set_env =
                A = {env:B}x
                B = {env:A}y
            [testenv]
            package = skip
            set_env = {[a]set_env}
            """,
            "py: replace failed in py.set_env with MatchRecursionError('circular chain between set env A, B')",
            id="ini-included-value-cycle",
        ),
        pytest.param(
            "ini",
            """
            [testenv]
            package = skip
            set_env =
                A = {env:B}x
                B = {env:A}y
            """,
            "py: replace failed in py.set_env with MatchRecursionError('circular chain between set env A, B')",
            id="ini-value-cycle",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { A = "{env:B}x", B = "{env:A}y" }
            """,
            "py: failed to load py.set_env: circular chain between set env A, B",
            id="toml-value-cycle",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { replace = "ref", of = ["env_run_base", "set_env"] }
            """,
            "py: failed to load py.set_env: circular reference env_run_base.set_env -> env_run_base.set_env",
            id="toml-self-ref",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            [env.py]
            set_env = { replace = "ref", env = "other", key = "set_env" }
            [env.other]
            set_env = { replace = "ref", env = "py", key = "set_env" }
            """,
            "py: failed to load other.set_env: circular chain detected env.py.set_env, env.other.set_env",
            id="toml-env-ref-cycle",
        ),
        pytest.param(
            "ini",
            """
            [testenv]
            package = skip
            set_env = {[testenv:other]set_env}
            [testenv:other]
            """,
            "py: replace failed in other.set_env with CircularChainError('"
            "circular chain detected other@testenv.set_env')",
            id="ini-inherited-include-cycle",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = "{[env.other]set_env}"
            [env.other]
            """,
            "py: failed to load other.set_env: circular chain detected other@env_run_base.set_env",
            id="toml-inherited-include-cycle",
        ),
        pytest.param(
            "ini",
            """
            [testenv]
            package = skip
            set_env = A = {glob:}
            """,
            "py: replace failed in py.set_env with MatchError('No pattern was supplied in glob substitution')",
            id="ini-string",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { A = "{glob:}" }
            """,
            "py: failed to load py.set_env: No pattern was supplied in glob substitution",
            id="toml-string",
        ),
        pytest.param(
            "toml",
            """
            [env_run_base]
            package = "skip"
            set_env = { A = { replace = "glob" } }
            """,
            "py: failed to load py.set_env: No pattern was supplied in glob substitution",
            id="toml-table",
        ),
    ],
)
def test_set_env_substitution_error_fails_env(
    tox_project: ToxProjectCreator, of_type: ConfigFileFormat, config: str, message: str
) -> None:
    result = tox_project({f"tox.{of_type}": textwrap.dedent(config)}).run("r", "-e", "py")

    result.assert_failed(code=1)
    assert f"{message}\n" in result.out


_INCLUDE_ENV: Final[list[pytest.ParameterSet]] = [
    pytest.param(
        "ini",
        """
        [testenv]
        package = skip
        set_env =
            MESSAGE = {env:HOST_MESSAGE}
            NAME = {env_name}
            ESCAPED = a\\;b
            NEVER = 1; sys_platform == 'nonexistent'
            other: FACTOR = other
        [testenv:other]
        [testenv:py]
        set_env = {[testenv:other]set_env}
        """,
        id="ini-inherited",
    ),
    pytest.param(
        "ini",
        """
        [testenv]
        package = skip
        [testenv:other]
        setenv =
            MESSAGE = {env:HOST_MESSAGE}
            NAME = {env_name}
            ESCAPED = a\\;b
            NEVER = 1; sys_platform == 'nonexistent'
            FACTOR = other
        [testenv:py]
        set_env = {[testenv:other]set_env}
        """,
        id="ini-alias",
    ),
    pytest.param(
        "ini",
        """
        [testenv]
        package = skip
        [testenv:{other,more}]
        set_env =
            MESSAGE = {env:HOST_MESSAGE}
            NAME = {env_name}
            ESCAPED = a\\;b
            NEVER = 1; sys_platform == 'nonexistent'
            other: FACTOR = other
        [testenv:py]
        set_env = {[testenv:other]set_env}
        """,
        id="ini-generative",
    ),
    pytest.param(
        "toml",
        """
        [env_run_base]
        package = "skip"
        [env.other.set_env]
        MESSAGE = "{env:HOST_MESSAGE}"
        NAME = "{env_name}"
        ESCAPED = "a;b"
        NEVER = { value = "1", marker = "sys_platform == 'nonexistent'" }
        FACTOR = { replace = "if", condition = "factor.other", then = "other", else = "" }
        [env.py]
        set_env = "{[env.other]set_env}"
        """,
        id="toml-string",
    ),
    pytest.param(
        "toml",
        """
        [env_run_base]
        package = "skip"
        [env.source.set_env]
        MESSAGE = "{env:HOST_MESSAGE}"
        NAME = "{env_name}"
        ESCAPED = "a;b"
        NEVER = { value = "1", marker = "sys_platform == 'nonexistent'" }
        FACTOR = { replace = "if", condition = "factor.source", then = "other", else = "" }
        [env.other]
        set_env = { replace = "ref", env = "source", key = "set_env" }
        [env.py]
        set_env = "{[env.other]set_env}"
        """,
        id="toml-string-of-ref",
    ),
]


@pytest.mark.parametrize(
    "envs", [pytest.param("py", id="selected-only"), pytest.param("other,py", id="source-and-target")]
)
@pytest.mark.parametrize(("of_type", "config"), _INCLUDE_ENV)
def test_set_env_include_env_keeps_values_as_data(
    tox_project: ToxProjectCreator,
    monkeypatch: MonkeyPatch,
    of_type: ConfigFileFormat,
    config: str,
    envs: str,
    mocker: MockerFixture,
) -> None:
    message: Final[str] = "subject; 'x' # y\nINJECTED = 1\nfile|missing\u2028OTHER = 2"
    monkeypatch.setenv("HOST_MESSAGE", message)

    result: Final[ToxRunOutcome] = tox_project({f"tox.{of_type}": textwrap.dedent(config)}).run(
        "c", "-k", "set_env", "-e", envs
    )

    result.assert_success()
    set_env: Final[SetEnv] = result.env_conf("py").get("set_env", SetEnv)
    assert {key: set_env.load(key) for key in set_env} == {
        "MESSAGE": message,
        "NAME": "py",
        "ESCAPED": "a;b",
        "FACTOR": "other",
        "PYTHONHASHSEED": mocker.ANY,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONIOENCODING": "utf-8",
        **_exported(mocker),
    }


def test_inherited_set_env_uses_referenced_environment(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("SUITE", "local")
    config = """
    [testenv]
    package = skip
    description = suite-{env:SUITE}-{env_name}
    set_env =
        SUITE = unit
        docs: file|{[testenv:tests]description}.env

    [testenv:tests]
    """
    project = tox_project({
        "tox.ini": config,
        "suite-unit-tests.env": "THEME=blue",
        "suite-local-tests.env": "THEME=gray",
    })
    result = project.run("c", "-e", "docs,tests", "-k", "set_env", "description")
    result.assert_success()
    assert result.env_conf("docs").get("set_env", SetEnv).load("THEME") == "blue"
    assert result.env_conf("tests")["description"] == "suite-unit-tests"


def test_set_env_include_env_file_named_by_sibling_key(eval_set_env: EvalSetEnv) -> None:
    config: Final[str] = """
    [testenv]
    package = skip
    set_env =
        DIR = conf
        file|{env:DIR}/{env_name}.env
    [testenv:other]
    [testenv:py]
    set_env = {[testenv:other]set_env}
    """
    set_env: Final[SetEnv] = eval_set_env(
        textwrap.dedent(config), extra_files={"conf": {"other.env": "FROM_FILE=a;b # c"}}
    )
    assert set_env.load("FROM_FILE") == "a;b # c"


def test_set_env_include_env_without_set_env(eval_set_env: EvalSetEnv) -> None:
    config: Final[str] = (
        "[testenv]\npackage=skip\n[testenv:other]\n[testenv:py]\nset_env=\n {[testenv:other]set_env}\n A=1"
    )
    assert eval_set_env(config).load("A") == "1"


@pytest.mark.parametrize("envs", ["other,source", "source,other"])
def test_set_env_toml_ref_env_is_not_shared(tox_project: ToxProjectCreator, envs: str) -> None:
    config: Final[str] = """
    [env_run_base]
    package = "skip"
    [env.source]
    set_env = { file = "{env_name}.env", NAME = "{env_name}" }
    [env.other]
    set_env = { replace = "ref", env = "source", key = "set_env" }
    """
    project: Final[ToxProject] = tox_project({
        "tox.toml": textwrap.dedent(config),
        "source.env": "FROM=source",
        "other.env": "FROM=other",
    })

    result: Final[ToxRunOutcome] = project.run("c", "-k", "set_env", "-e", envs)

    result.assert_success()
    loaded: Final[list[SetEnv]] = [result.env_conf(name).get("set_env", SetEnv) for name in ("other", "source")]
    assert [tuple(set_env.load(key) for key in ("FROM", "NAME", "TOX_ENV_NAME")) for set_env in loaded] == [
        ("source", "source", "other"),
        ("source", "source", "source"),
    ]


@pytest.mark.parametrize("envs", ["py", "other,py", "source,other,py"])
def test_set_env_toml_ref_env_included_as_written(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch, envs: str
) -> None:
    monkeypatch.setenv("HOST_MESSAGE", "subject\nINJECTED=1")
    monkeypatch.setenv("SECRET", "s3cret")
    config: Final[str] = """
    [env_run_base]
    package = "skip"
    [env.source]
    set_env = { MESSAGE = "{env:HOST_MESSAGE:}", ARGS = "{posargs}", NAME = "{env_name}" }
    [env.other]
    set_env = { replace = "ref", env = "source", key = "set_env" }
    [env.py]
    set_env = "{[env.other]set_env}"
    """

    result: Final[ToxRunOutcome] = tox_project({"tox.toml": textwrap.dedent(config)}).run(
        "c", "-k", "set_env", "-e", envs, "--", "{env:SECRET}"
    )

    result.assert_success()
    set_env: Final[SetEnv] = result.env_conf("py").get("set_env", SetEnv)
    assert ("INJECTED" in set_env, {key: set_env.load(key) for key in ("MESSAGE", "ARGS", "NAME")}) == (
        False,
        {"MESSAGE": "subject\nINJECTED=1", "ARGS": quote_args(["{env:SECRET}"]), "NAME": "py"},
    )


def test_set_env_unresolved_include_line(eval_set_env: EvalSetEnv) -> None:
    with pytest.raises(ValueError, match="invalid line in set_env, expected KEY=VALUE"):
        eval_set_env("[testenv]\npackage=skip\nset_env={[missing]set_env}")


@pytest.mark.parametrize(
    ("line", "key"),
    [
        pytest.param("a-{b: KEY={env:MISSING:value}", "a-{b: KEY", id="unclosed-brace"),
        pytest.param("{unknown} = {env:MISSING:value}", "{unknown}", id="unknown-substitution"),
    ],
)
def test_set_env_unresolved_key_kept_literal(eval_set_env: EvalSetEnv, line: str, key: str) -> None:
    set_env = eval_set_env(f"[testenv]\npackage=skip\nset_env={line}")
    assert set_env.load(key) == "value"


@pytest.mark.parametrize(
    "ini",
    [
        pytest.param("[testenv]\npackage=skip", id="defaults"),
        pytest.param("[testenv]\npackage=skip\nset_env=TOX_ENV_NAME=mine", id="tox-value-wins"),
        pytest.param(
            "[testenv]\npackage=skip\nset_env=FOO={work_dir}{/}custom\nenv_dir={env:FOO}", id="env-dir-from-set-env"
        ),
    ],
)
def test_set_env_shows_what_commands_get(tox_project: ToxProjectCreator, ini: str, mocker: MockerFixture) -> None:
    result = tox_project({"tox.ini": ini}).run("c", "-e", "py", "-k", "set_env")
    result.assert_success()
    shown, used = result.env_conf("py")["set_env"], result.state.envs["py"].environment_variables
    assert {key: shown.load(key) for key in shown if key in _exported(mocker)} == {
        key: used[key] for key in _exported(mocker)
    }


@pytest.mark.parametrize(
    ("materialized", "expected_loaded"),
    [
        pytest.param([], {}, id="raw"),
        pytest.param(["A"], {"A": "base"}, id="cached"),
    ],
)
@pytest.mark.parametrize(
    ("original", "appended", "expected"),
    [
        pytest.param("A=base", "A=override", {"A": "override"}, id="replace-value"),
        pytest.param("A=base; sys_platform == 'nope'", "A=override", {"A": "override"}, id="remove-marker"),
        pytest.param("A=base", "A=override; sys_platform == 'nope'", {}, id="add-false-marker"),
    ],
)
def test_set_env_extend_replaces_cached_values_and_markers(
    original: str,
    appended: str,
    expected: dict[str, str],
    materialized: list[str],
    expected_loaded: dict[str, str],
) -> None:
    values = SetEnv(original, "py", "py", Path())
    assert {key: values.load(key) for key in materialized} == expected_loaded
    values.extend(SetEnv(appended, "py", "py", Path()))
    assert {key: values.load(key) for key in values} == expected


def test_set_env_export_callback_can_read_another_export() -> None:
    values = SetEnv("", "py", "py", Path())
    values.export({"FIRST": lambda: values.load("SECOND"), "SECOND": lambda: "value"})
    assert {key: values.load(key) for key in values} == {"FIRST": "value", "SECOND": "value"}


@pytest.mark.parametrize(
    ("materialized", "expected_loaded"),
    [
        pytest.param([], {}, id="raw"),
        pytest.param(["TOX_ENV_NAME"], {"TOX_ENV_NAME": "py"}, id="cached"),
    ],
)
def test_set_env_export_clears_configured_marker(materialized: list[str], expected_loaded: dict[str, str]) -> None:
    values = SetEnv("TOX_ENV_NAME=wrong; sys_platform == 'nope'", "py", "py", Path())
    values.export({"TOX_ENV_NAME": lambda: "py"})
    assert {key: values.load(key) for key in materialized} == expected_loaded
    assert {key: values.load(key) for key in values} == {"TOX_ENV_NAME": "py"}
