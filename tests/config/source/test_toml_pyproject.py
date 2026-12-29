from __future__ import annotations

import os
import shlex
import sys
import sysconfig
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Final, NamedTuple

import pytest
from python_discovery import normalize_isa

from tox.config.loader.replacer import quote_args
from tox.config.set_env import SetEnv
from tox.config.types import Command, EnvList

_MACHINE_ISA: Final[str] = normalize_isa(sysconfig.get_platform().rsplit("-", 1)[-1])

if TYPE_CHECKING:
    from collections.abc import Callable

    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome


def test_config_in_toml_core(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
    [tool.tox]
    env_list = [ "A", "B"]

    [tool.tox.env_run_base]
    description = "Do magical things"
    commands = [
        ["python", "--version"],
        ["python", "-c", "import sys; print(sys.executable)"]
    ]
    """
    })

    outcome = project.run("c", "--core")
    outcome.assert_success()
    assert "# Exception: " not in outcome.out, outcome.out
    assert "# !!! unused: " not in outcome.out, outcome.out


def test_config_in_toml_non_default(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
    [tool.tox.env.C]
    description = "Do magical things in C"
    commands = [
        ["python", "--version"]
    ]
    """
    })

    outcome = project.run("c", "-e", "C", "--core")
    outcome.assert_success()
    assert "# Exception: " not in outcome.out, outcome.out
    assert "# !!! unused: " not in outcome.out, outcome.out


def test_config_in_toml_extra(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
    [tool.tox.env_run_base]
    description = "Do magical things"
    commands = [
        ["python", "--version"]
    ]
    """
    })

    outcome = project.run("c", "-e", ".".join(str(i) for i in sys.version_info[0:2]))
    outcome.assert_success()
    assert "# Exception: " not in outcome.out, outcome.out
    assert "# !!! unused: " not in outcome.out, outcome.out


def test_config_in_toml_explicit_mentioned(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
    [tool.tox.env_run_base]
    description = "Do magical things"
    commands = [
        ["python", "--version"]
    ]
    """
    })

    outcome = project.run("l", "-c", "pyproject.toml")
    outcome.assert_success()
    assert "could not recognize config file pyproject.toml" not in outcome.out, outcome.out


def test_config_in_toml_replace_from_section_absolute_nok(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        extra = ["https://user:demo@example.invalid"]
        [tool.tox.env.B]
        description = "{[tool.tox.extra.more]ok:failed}"
        """
    })
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(
        "[testenv:B]\nROOT: Cannot load key more from list (expected a table)\ndescription = failed\n", ""
    )


@pytest.mark.parametrize(
    ("posargs", "expected"),
    [
        pytest.param([], "python a b", id="default"),
        pytest.param(["--"], "python", id="empty"),
        pytest.param(["--", "c", "d"], "python c d", id="set"),
    ],
)
def test_config_in_toml_replace_posargs(tox_project: ToxProjectCreator, posargs: list[str], expected: str) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.A]
        commands = [["python", { replace = "posargs", default = ["a", "b"], extend = true } ]]
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "commands", *posargs)
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:A]\ncommands = {expected}\n", "")


@pytest.mark.parametrize(
    "reference",
    [
        pytest.param("{posargs}", id="direct"),
        pytest.param("{[tool.tox.shared]args}", id="raw-reference"),
        pytest.param("{[tool.tox.env.B]description}", id="env-reference"),
        pytest.param("{env:ARGS}", id="set-env"),
        pytest.param("{env:MISSING:{posargs}}", id="env-default"),
    ],
)
def test_config_in_toml_replace_posargs_str_literal(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    monkeypatch.delenv("MISSING", raising=False)
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
        [tool.tox.shared]
        args = "{{posargs}}"
        [tool.tox.env.A]
        set_env.ARGS = "{{posargs}}"
        commands = [["python", "{reference}"]]
        [tool.tox.env.B]
        description = "{{posargs}}"
        """
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "A", "-k", "commands", "--", "{env_name}")
    outcome.assert_success()
    assert shlex.split(outcome.env_conf("A")["commands"][0].args[1]) == ["{env_name}"]


_SET_ENV_REF_ENVS: Final[tuple[str, ...]] = (
    "direct",
    "nested",
    "listed",
    "fallback",
    "marked",
    "conditional",
    "shared",
    "raw",
    "included",
)


class _HostTextSource(NamedTuple):
    env_name: str
    config: str
    files: Callable[[str], dict[str, dict[str, str]]]
    relative: Callable[[str], str]


_GLOB: Final[_HostTextSource] = _HostTextSource(
    "src",
    '[tool.tox.env.src]\nchange_dir = "{glob:unpacked/*}"',
    lambda text: {"unpacked": {text: ""}},
    "unpacked/{}".format,
)
_POSARGS: Final[_HostTextSource] = _HostTextSource(
    "src", '[tool.tox.env.src]\nchange_dir = "{posargs}"', lambda _: {}, lambda text: quote_args([text])
)
_FACTOR: Final[_HostTextSource] = _HostTextSource(
    "src-a",
    '[tool.tox.env_base.src]\nfactors = [{ kind = ["a"] }]\nchange_dir = "{factor:kind}"',
    lambda _: {},
    str,
)
_HOST: Final[_HostTextSource] = _HostTextSource(
    "src", '[tool.tox.env.src]\nchange_dir = "{env:HOST_VALUE}"', lambda _: {}, str
)
_NOT_WINDOWS_FILE_NAME: Final[pytest.MarkDecorator] = pytest.mark.skipif(
    sys.platform == "win32", reason="not a valid Windows file name"
)


# A file name cannot hold a path separator, a positional argument is quoted onto one line, and a host variable is
# substituted again by design, so only its line break is data.
@pytest.mark.parametrize(
    ("source", "text"),
    [
        pytest.param(_GLOB, "{env:SECRET}", id="glob-env", marks=_NOT_WINDOWS_FILE_NAME),
        pytest.param(_GLOB, "{posargs}", id="glob-posargs"),
        pytest.param(_GLOB, "{tty:on:off}", id="glob-tty", marks=_NOT_WINDOWS_FILE_NAME),
        pytest.param(_GLOB, "{[tool.tox.shared]value}", id="glob-section-reference"),
        pytest.param(_GLOB, r"\{env:SECRET\}", id="glob-backslash-escape", marks=_NOT_WINDOWS_FILE_NAME),
        pytest.param(_GLOB, "first\nINJECTED=1", id="glob-line-break", marks=_NOT_WINDOWS_FILE_NAME),
        pytest.param(_POSARGS, "{env:SECRET}", id="posargs-env"),
        pytest.param(_POSARGS, "{posargs}", id="posargs-posargs"),
        pytest.param(_POSARGS, "{tty:on:off}", id="posargs-tty"),
        pytest.param(_POSARGS, "{/}", id="posargs-slash"),
        pytest.param(_POSARGS, "{[tool.tox.shared]value}", id="posargs-section-reference"),
        pytest.param(_POSARGS, r"\{env:SECRET\}", id="posargs-backslash-escape"),
        pytest.param(_FACTOR, "{env:SECRET}", id="factor-env"),
        pytest.param(_FACTOR, "{posargs}", id="factor-posargs"),
        pytest.param(_FACTOR, "{tty:on:off}", id="factor-tty"),
        pytest.param(_FACTOR, "{/}", id="factor-slash"),
        pytest.param(_FACTOR, "{[tool.tox.shared]value}", id="factor-section-reference"),
        pytest.param(_FACTOR, r"\{env:SECRET\}", id="factor-backslash-escape"),
        pytest.param(_FACTOR, "first\nINJECTED=1", id="factor-line-break"),
        pytest.param(_HOST, "first\nINJECTED=1", id="host-line-break"),
    ],
)
def test_config_in_toml_set_env_ref_keeps_host_text(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, source: _HostTextSource, text: str
) -> None:
    monkeypatch.setenv("SECRET", "s3cret")
    monkeypatch.setenv("TOX_FACTOR_kind", text)
    monkeypatch.setenv("HOST_VALUE", text)
    monkeypatch.delenv("UNSET_VALUE", raising=False)
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"{source.config}\n{_set_env_ref_config(source.env_name, prefix='tool.tox.')}",
        **source.files(text),
    })

    outcome: Final[ToxRunOutcome] = project.run("c", "-k", "set_env", "-e", ",".join(_SET_ENV_REF_ENVS), "--", text)

    outcome.assert_success()
    assert (_set_env_ref_values(outcome), "s3cret" in outcome.out) == (
        dict.fromkeys(_SET_ENV_REF_ENVS, (str(project.path / source.relative(text)), False)),
        False,
    )


def _set_env_ref_config(source: str, *, prefix: str) -> str:
    forms: Final[str] = """
    [PREFIXenv_run_base]
    package = "skip"
    [PREFIXshared]
    value = "from-config"
    [PREFIXenv.mid]
    change_dir = { replace = "ref", env = "SOURCE", key = "change_dir" }
    [PREFIXenv.direct.set_env]
    VALUE = { replace = "ref", env = "SOURCE", key = "change_dir" }
    [PREFIXenv.nested.set_env]
    VALUE = { replace = "ref", env = "mid", key = "change_dir" }
    [PREFIXenv.listed]
    set_env = [{ VALUE = { replace = "ref", env = "SOURCE", key = "change_dir" } }]
    [PREFIXenv.fallback.set_env.VALUE]
    replace = "env"
    name = "UNSET_VALUE"
    default = { replace = "ref", env = "SOURCE", key = "change_dir" }
    [PREFIXenv.marked.set_env]
    VALUE = { replace = "ref", env = "SOURCE", key = "change_dir", marker = "python_version > '1'" }
    [PREFIXenv.conditional.set_env.VALUE]
    replace = "if"
    condition = "env_name == 'conditional'"
    then = { replace = "ref", env = "SOURCE", key = "change_dir" }
    [PREFIXenv.shared]
    set_env = { replace = "ref", env = "direct", key = "set_env" }
    [PREFIXenv.raw]
    set_env = { replace = "ref", of = [PATH"env", "direct", "set_env"] }
    [PREFIXenv.included]
    set_env = "{[PREFIXenv.direct]set_env}"
    """
    return (
        dedent(forms)
        .replace("PREFIX", prefix)
        .replace("PATH", "".join(f'"{part}", ' for part in prefix.split(".") if part))
        .replace("SOURCE", source)
    )


def _set_env_ref_values(outcome: ToxRunOutcome) -> dict[str, tuple[str, bool]]:
    set_envs: Final[dict[str, SetEnv]] = {
        name: outcome.env_conf(name).get("set_env", SetEnv) for name in _SET_ENV_REF_ENVS
    }
    return {name: (set_env.load("VALUE"), "INJECTED" in set_env) for name, set_env in set_envs.items()}


@pytest.mark.parametrize(
    ("file_name", "prefix"),
    [pytest.param("tox.toml", "", id="tox-toml"), pytest.param("pyproject.toml", "tool.tox.", id="pyproject")],
)
@pytest.mark.parametrize(
    ("change_dir", "relative"),
    [
        pytest.param("{env:AUTHOR_VALUE}{/}{env_name}", f"author{os.sep}src", id="substituted"),
        pytest.param(r"\{env:AUTHOR_VALUE\}", "{env:AUTHOR_VALUE}", id="escaped"),
    ],
)
def test_config_in_toml_set_env_ref_substitutes_config_text_once(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    file_name: str,
    prefix: str,
    change_dir: str,
    relative: str,
) -> None:
    monkeypatch.setenv("AUTHOR_VALUE", "author")
    monkeypatch.delenv("UNSET_VALUE", raising=False)
    source_config: Final[str] = f"[{prefix}env.src]\nchange_dir = '{change_dir}'"
    project: Final[ToxProject] = tox_project({
        file_name: f"{source_config}\n{_set_env_ref_config('src', prefix=prefix)}"
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-k", "set_env", "-e", ",".join(_SET_ENV_REF_ENVS))

    outcome.assert_success()
    assert _set_env_ref_values(outcome) == dict.fromkeys(_SET_ENV_REF_ENVS, (str(project.path / relative), False))


@pytest.mark.parametrize(
    ("env", "key", "line"),
    [
        pytest.param("a{b}[]", "description", "  VALUE=braced", id="braced-env-name"),
        pytest.param(
            "src",
            "unknown",
            "ROOT: HandledError| failed to load dest.set_env: 'unknown'",
            id="unknown-key",
        ),
    ],
)
def test_config_in_toml_set_env_ref_names(tox_project: ToxProjectCreator, env: str, key: str, line: str) -> None:
    config: Final[str] = f"""
    [env_run_base]
    package = "skip"
    [env."a{{b}}[]"]
    description = "braced"
    [env.src]
    description = "plain"
    [env.dest.set_env]
    VALUE = {{ replace = "ref", env = "{env}", key = "{key}" }}
    """
    outcome: Final[ToxRunOutcome] = tox_project({"tox.toml": dedent(config)}).run("c", "-e", "dest", "-k", "set_env")

    assert line in outcome.out.splitlines()


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        pytest.param("deps", "a\nb", id="deps"),
        pytest.param("commands", "python -c x\npython -c y", id="commands"),
    ],
)
def test_config_in_toml_set_env_ref_list_value(tox_project: ToxProjectCreator, key: str, expected: str) -> None:
    config: Final[str] = f"""
    [env_run_base]
    package = "skip"
    [env.src]
    deps = ["a", "b"]
    commands = [["python", "-c", "x"], ["python", "-c", "y"]]
    [env.dest.set_env]
    VALUE = {{ replace = "ref", env = "src", key = "{key}" }}
    """
    outcome: Final[ToxRunOutcome] = tox_project({"tox.toml": dedent(config)}).run("c", "-e", "dest", "-k", "set_env")

    outcome.assert_success()
    set_env: Final[SetEnv] = outcome.env_conf("dest").get("set_env", SetEnv)
    assert (set_env.load("VALUE"), "b" in set_env) == (expected, False)


@pytest.mark.parametrize(
    ("reference", "arg", "expected"),
    [
        pytest.param("{env:ARGS}", "{env_name}", ["{env_name}-7"], id="set-env"),
        pytest.param("{missing:{posargs}-{env:HOST}}", "{env_name}", ["{env_name}-7"], id="key-reference-default"),
        pytest.param("{env:SHELL_ARGS}", "[] ; echo injected #", ["7", "[] ; echo injected #"], id="shell-quoting"),
    ],
)
def test_config_in_toml_replace_posargs_str_literal_next_to_host_variable(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, reference: str, arg: str, expected: list[str]
) -> None:
    monkeypatch.setenv("HOST", "7")
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
        [tool.tox.env.A]
        set_env.ARGS = "{{posargs}}-{{env:HOST}}"
        set_env.SHELL_ARGS = "{{env:HOST}} {{posargs}}"
        commands = [["python", "{reference}"]]
        """
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "A", "-k", "commands", "--", arg)
    outcome.assert_success()
    assert shlex.split(outcome.env_conf("A")["commands"][0].args[1]) == expected


@pytest.mark.parametrize(
    ("substitute", "posargs", "expected"),
    [
        pytest.param("", ["--report={env_name}.xml"], ["--report={env_name}.xml"], id="default-literal"),
        pytest.param(
            ", substitute = false", ["--report={env_name}.xml"], ["--report={env_name}.xml"], id="explicit-literal"
        ),
        pytest.param(", substitute = true", ["--report={env_name}.xml"], ["--report=A.xml"], id="substituted"),
        pytest.param(", substitute = true", ["--report={env:REPORT}"], ["--report=with spaces.xml"], id="spaces"),
        pytest.param(", substitute = true", [r"\{env_name}"], ["{env_name}"], id="escaped"),
        pytest.param(", substitute = true", [], [], id="empty"),
    ],
)
def test_config_in_toml_replace_posargs_substitute(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    substitute: str,
    posargs: list[str],
    expected: list[str],
) -> None:
    monkeypatch.setenv("REPORT", "with spaces.xml")
    project = tox_project({
        "pyproject.toml": f"""
        [tool.tox.env.A]
        commands = [["pytest", {{ replace = "posargs", extend = true{substitute} }}]]
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "commands", "--", *posargs)
    outcome.assert_success()
    assert outcome.env_conf("A")["commands"][0].args == ["pytest", *expected]


@pytest.mark.parametrize(
    "substitute",
    [
        pytest.param("", id="default"),
        pytest.param(", substitute = false", id="false"),
        pytest.param(", substitute = true", id="true"),
    ],
)
def test_config_in_toml_replace_posargs_substitute_default(tox_project: ToxProjectCreator, substitute: str) -> None:
    project = tox_project({
        "tox.toml": f"""
        [env.A]
        commands = [["pytest", {{ replace = "posargs", default = ["{{env_name}}"], extend = true{substitute} }}]]
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    assert outcome.env_conf("A")["commands"][0].args == ["pytest", "A"]


def test_config_in_toml_replace_posargs_empty_optional(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.A]
        commands = [{ replace = "posargs", default = ["a", "b"] }, ["python"]]
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "commands", "--")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:A]\ncommands = python\n", "")


def test_config_in_toml_replace_env_default(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.A]
        description = { replace = "env", name = "NAME", default = "OK" }
        """
    })
    monkeypatch.delenv("NAME", raising=False)

    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:A]\ndescription = OK\n", "")


def test_config_in_toml_replace_env_set(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.A]
        description = { replace = "env", name = "NAME", default = "OK" }
        """
    })
    monkeypatch.setenv("NAME", "OK2")

    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:A]\ndescription = OK2\n", "")


def test_config_in_toml_replace_ref_of(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env_run_base]
        extras = ["A", "{env_name}"]
        [tool.tox.env.c]
        extras = [{ replace = "ref", of = ["tool", "tox", "env_run_base", "extras"], extend = true}, "B"]
        """
    })
    monkeypatch.setenv("NAME", "OK2")

    outcome = project.run("c", "-e", "c", "-k", "extras")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:c]\nextras =\n  a\n  b\n  c\n", "")


def test_raw_ref_distinguishes_dotted_key_from_nested_keys(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.py]
        package = "skip"
        deps = [{ replace = "ref", of = ["tool", "pins", "test.py3"], extend = true }]
        [tool.pins]
        "test.py3" = ["pytest==8.4.2", { replace = "ref", of = ["tool", "pins", "test", "py3"], extend = true }]
        test.py3 = ["coverage"]
        """
    })

    outcome = project.run("c", "-e", "py", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndeps =\n  pytest==8.4.2\n  coverage\n", "")


@pytest.mark.parametrize(
    ("override", "first", "second"),
    [
        pytest.param(r"tool.pins\.test.deps=pytest==9", "pytest==9", "ruff==0.11", id="dotted-table"),
        pytest.param("tool.pins.test.deps=ruff==0.12", "pytest==8", "ruff==0.12", id="nested-table"),
    ],
)
def test_raw_ref_override_distinguishes_dotted_table_from_nested_tables(
    tox_project: ToxProjectCreator, override: str, first: str, second: str
) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.py]
        package = "skip"
        deps = [
          { replace = "ref", of = ["tool", "pins.test", "deps"], extend = true },
          { replace = "ref", of = ["tool", "pins", "test", "deps"], extend = true },
        ]
        [tool."pins.test"]
        deps = ["pytest==8"]
        [tool.pins.test]
        deps = ["ruff==0.11"]
        """
    })

    outcome = project.run("c", "-e", "py", "-k", "deps", "-x", override)
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:py]\ndeps =\n  {first}\n  {second}\n", "")


def test_raw_ref_dotted_shorthand_uses_nested_override(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.py]
        package = "skip"
        deps = [{ replace = "ref", of = ["tool.pins", "deps"], extend = true }]
        [tool.pins]
        deps = ["pytest"]
        """
    })

    outcome = project.run("c", "-e", "py", "-k", "deps", "-x", "tool.pins.deps+=ruff")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndeps =\n  pytest\n  ruff\n", "")


def test_raw_ref_missing_key_in_literal_table_does_not_read_nested_table(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.py]
        package = "skip"
        deps = [{ replace = "ref", of = ["tool", "pins.test", "deps"], extend = true }]
        [tool."pins.test"]
        [tool.pins.test]
        deps = ["ruff"]
        """
    })

    outcome = project.run("c", "-e", "py", "-k", "deps")
    outcome.assert_failed()
    assert "failed to load py.deps" in outcome.out


def test_config_in_toml_replace_ref_env(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.b]
        extras = ["{env_name}"]
        [tool.tox.env.a]
        extras = [{ replace = "ref", env = "b", "key" = "extras", extend = true }, "a"]
        """
    })
    monkeypatch.setenv("NAME", "OK2")

    outcome = project.run("c", "-e", "a", "-k", "extras")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:a]\nextras =\n  a\n  b\n", "")


def test_config_in_toml_replace_env_circular_set(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.a]
        set_env.COVERAGE_FILE = { replace = "env", name = "COVERAGE_FILE", default = "{env_name}" }
        """
    })
    monkeypatch.setenv("COVERAGE_FILE", "OK")

    outcome = project.run("c", "-e", "a", "-k", "set_env")
    outcome.assert_success()
    assert "COVERAGE_FILE=OK" in outcome.out, outcome.out


def test_config_in_toml_replace_env_circular_unset(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.a]
        set_env.COVERAGE_FILE = { replace = "env", name = "COVERAGE_FILE", default = "{env_name}" }
        """
    })
    monkeypatch.delenv("COVERAGE_FILE", raising=False)

    outcome = project.run("c", "-e", "a", "-k", "set_env")
    outcome.assert_success()
    assert "COVERAGE_FILE=a" in outcome.out, outcome.out


def test_config_in_toml_replace_env_repeated_in_list(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.a]
        deps = [
          { replace = "env", name = "A", default = "aa" },
          { replace = "env", name = "B", default = "bb" },
          { replace = "env", name = "A", default = "cc" },
        ]
        """
    })
    monkeypatch.delenv("A", raising=False)
    monkeypatch.delenv("B", raising=False)

    outcome = project.run("c", "-e", "a", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:a]\ndeps =\n  aa\n  bb\n  cc\n", "")


def test_config_in_toml_replace_fails(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.B]
        description = "{[tool.tox.extra]ok:d}"
        """
    })
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:B]\ndescription = d\n", "")


def test_config_in_toml_replace_from_core(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env.B]
        description = "{[tool.tox]no_package}"
        """
    })
    outcome = project.run("c", "-e", "B", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:B]\ndescription = False\n", "")


def test_config_in_toml_with_legacy(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        legacy_tox_ini = '''
            [testenv]
            description=legacy
        '''
        """
    })
    outcome = project.run("c", "-e", "py", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndescription = legacy\n", "")


def test_config_in_toml_bad_type_env_name(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        env = [1]
        """
    })
    outcome = project.run("l")
    outcome.assert_failed()
    outcome.assert_out_err("ROOT: HandledError| Environment key must be string, got 1\n", "")


def test_config_in_toml_bad_type_env(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        env = {a = 1}
        """
    })
    outcome = project.run("l")
    outcome.assert_failed()
    outcome.assert_out_err("ROOT: HandledError| tool.tox.env.a must be a table, is 'int'\n", "")


@pytest.mark.parametrize(
    ("filename", "table", "key"),
    [
        pytest.param("tox.toml", "", "env", id="tox-toml"),
        pytest.param("pyproject.toml", "[tool.tox]\n", "tool.tox.env", id="pyproject-toml"),
    ],
)
@pytest.mark.parametrize(
    ("value", "type_name"),
    [
        pytest.param("5", "int", id="int"),
        pytest.param('"abc"', "str", id="str"),
        pytest.param("true", "bool", id="bool"),
    ],
)
def test_config_in_toml_env_not_table(
    tox_project: ToxProjectCreator, filename: str, table: str, key: str, value: str, type_name: str
) -> None:

    outcome = tox_project({filename: f"{table}env = {value}\n"}).run("l", "-c", filename)

    outcome.assert_failed()
    outcome.assert_out_err(f"ROOT: HandledError| {key} must be a table or a list of names, is {type_name!r}\n", "")


def test_config_in_toml_core_not_table(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool]
        tox = false
        """
    })
    outcome = project.run("l", "-c", "pyproject.toml")
    assert "could not recognize config file pyproject.toml" in outcome.out, outcome.out


def test_config_in_toml_bad_type_env_base(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        env_base = 1
        """
    })
    outcome = project.run("l")
    outcome.assert_failed()
    outcome.assert_out_err("ROOT: HandledError| env_base must be a table\n", "")


def test_config_deps(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env_run_base]
        deps = ['mypy>=1', 'ruff==1']
        """
    })
    outcome = project.run("c", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndeps =\n  mypy>=1\n  ruff==1\n", "")


def test_config_deps_req(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env_run_base]
        deps = ['-r requirements.txt']
        """
    })
    outcome = project.run("c", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\ndeps = -r requirements.txt\n", "")


def test_config_requires(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        requires = ['tox>=4']
        """
    })
    outcome = project.run("c", "-k", "requires", "--core")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:py]\n\n[tox]\nrequires =\n  tox>=4\n  tox\n", "")


def test_config_set_env_ref(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env_run_base]
        set_env = { A = "1", B = "2"}
        [tool.tox.env.t]
        set_env = [
            { replace = "ref", of = ["tool", "tox", "env_run_base", "set_env"]},
            { C = "3", D = "4"},
        ]
        """
    })
    outcome = project.run("c", "-et", "-k", "set_env", "--hashseed", "1")
    outcome.assert_success()
    out = (
        "[testenv:t]\n"
        "set_env =\n"
        "  A=1\n"
        "  B=2\n"
        "  C=3\n"
        "  D=4\n"
        "  PIP_DISABLE_PIP_VERSION_CHECK=1\n"
        "  PIP_USER=0\n"
        "  PYTHONHASHSEED=1\n"
        "  PYTHONIOENCODING=utf-8\n"
        f"  TOX_ENV_DIR={project.path / '.tox' / 't'}\n"
        "  TOX_ENV_NAME=t\n"
        f"  TOX_WORK_DIR={project.path / '.tox'}\n"
        f"  VIRTUAL_ENV={project.path / '.tox' / 't'}\n"
    )
    outcome.assert_out_err(out, "")


def test_config_set_env_substitution_deferred(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
        [env_run_base]
        package = "skip"
        set_env.COVERAGE_SRC = "{env_site_packages_dir}{/}mypackage"
        """
    })
    outcome = project.run("c", "-e", "py", "-k", "set_env")
    outcome.assert_success()
    assert "COVERAGE_SRC=" in outcome.out
    assert "mypackage" in outcome.out


def test_config_env_run_base_deps_reference_with_additional_deps(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env_run_base]
        deps = ["pytest>=8", "coverage>=7"]

        [tool.tox.env.test]
        deps = ["{[tool.tox.env_run_base]deps}", "pytest-xdist", "pytest-timeout"]
        """
    })
    outcome = project.run("c", "-e", "test", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:test]\ndeps =\n  pytest>=8\n  coverage>=7\n  pytest-xdist\n  pytest-timeout\n", "")


def test_config_env_pkg_base_deps_reference_with_additional_deps(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox.env_pkg_base]
        deps = ["build", "wheel"]

        [tool.tox.env.pkg]
        deps = ["{[tool.tox.env_pkg_base]deps}", "setuptools>=40"]
        """
    })
    outcome = project.run("c", "-e", "pkg", "-k", "deps")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:pkg]\ndeps =\n  build\n  wheel\n  setuptools>=40\n", "")


def test_config_env_base_inherit_from_arbitrary_section(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": """
        [tool.tox]
        env_list = ["a", "b"]

        [tool.tox.env.shared]
        description = "shared config"
        skip_install = true

        [tool.tox.env.a]
        base = ["shared"]

        [tool.tox.env.b]
        base = ["shared"]
        """
    })
    outcome = project.run("c", "-e", "a,b", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:a]\ndescription = shared config\n\n[testenv:b]\ndescription = shared config\n", "")


def test_config_in_toml_replace_glob_match(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    (tmp_path / "p" / "dist").mkdir(parents=True)
    (tmp_path / "p" / "dist" / "pkg-1.0.whl").touch()
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.A]
        description = { replace = "glob", pattern = "dist/*.whl" }
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    assert "pkg-1.0.whl" in outcome.out


def test_config_in_toml_replace_glob_no_match_default(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.A]
        description = { replace = "glob", pattern = "dist/*.xyz", default = "none" }
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:A]\ndescription = none\n", "")


def test_config_in_toml_replace_glob_extend(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    (tmp_path / "p" / "dist").mkdir(parents=True)
    (tmp_path / "p" / "dist" / "a.whl").touch()
    (tmp_path / "p" / "dist" / "b.whl").touch()
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.A]
        commands = [["echo", { replace = "glob", pattern = "dist/*.whl", extend = true }]]
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    assert "a.whl" in outcome.out
    assert "b.whl" in outcome.out


@pytest.mark.parametrize(
    ("glob_table", "expected"),
    [
        pytest.param('pattern = "{env_name}/*.whl"', str(Path("{tmp_path}", "p", "A", "a.whl")), id="pattern"),
        pytest.param('pattern = "dist/*.xyz", default = ["{env_name}.whl"]', "A.whl", id="default"),
    ],
)
def test_config_in_toml_replace_glob_substitutes(
    tox_project: ToxProjectCreator, tmp_path: Path, glob_table: str, expected: str
) -> None:
    (tmp_path / "p" / "A").mkdir(parents=True)
    (tmp_path / "p" / "A" / "a.whl").touch()
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env.A]
        commands = [["echo", {{ replace = "glob", {glob_table}, extend = true }}]]
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    assert f"echo {expected.format(tmp_path=tmp_path)}\n" in outcome.out


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param('"{env:D}"', id="sibling-key"),
        pytest.param('{ replace = "env", name = "D" }', id="env-table"),
    ],
)
def test_config_in_toml_replace_glob_in_set_env_substitutes_pattern(
    tox_project: ToxProjectCreator, tmp_path: Path, pattern: str
) -> None:
    (tmp_path / "p" / "sub").mkdir(parents=True)
    (tmp_path / "p" / "sub" / "a.txt").touch()
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env.A]
        set_env = {{ D = "sub/*.txt", G = {{ replace = "glob", pattern = {pattern} }} }}
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "set_env")
    outcome.assert_success()
    assert f"G={tmp_path / 'p' / 'sub' / 'a.txt'}\n" in outcome.out


@pytest.mark.parametrize(
    ("env_vars", "condition", "then", "else_val", "expected"),
    [
        pytest.param({"TAG": "v1"}, "env.TAG", "yes", "no", "yes", id="env_set"),
        pytest.param({}, "env.TAG", "yes", "no", "no", id="env_unset"),
        pytest.param({"TAG": ""}, "env.TAG", "yes", "no", "no", id="env_empty"),
        pytest.param({"CI": "true"}, "env.CI == 'true'", "ci", "local", "ci", id="eq_match"),
        pytest.param({"CI": "false"}, "env.CI == 'true'", "ci", "local", "local", id="eq_no_match"),
        pytest.param({"M": "s"}, "env.M != 'prod'", "dev", "prod", "dev", id="neq"),
        pytest.param({"CI": "1", "D": "1"}, "env.CI and env.D", "y", "n", "y", id="and_true"),
        pytest.param({"CI": "1"}, "env.CI and env.D", "y", "n", "n", id="and_partial"),
        pytest.param({}, "env.CI or env.L", "y", "n", "n", id="or_false"),
        pytest.param({"L": "1"}, "env.CI or env.L", "y", "n", "y", id="or_true"),
        pytest.param({}, "not env.CI", "local", "ci", "local", id="not_true"),
        pytest.param({"CI": "1"}, "not env.CI", "local", "ci", "ci", id="not_false"),
    ],
)
def test_config_in_toml_replace_if(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    env_vars: dict[str, str],
    condition: str,
    then: str,
    else_val: str,
    expected: str,
) -> None:
    for key in ("TAG", "CI", "D", "L", "M"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env.A]
        description = {{ replace = "if", condition = "{condition}", then = "{then}", else = "{else_val}" }}
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:A]\ndescription = {expected}\n", "")


def test_config_in_toml_replace_if_no_else(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEPLOY", raising=False)
    project = tox_project({
        "pyproject.toml": """\
        [tool.tox.env.A]
        description = { replace = "if", condition = "env.DEPLOY", then = "deploy mode" }
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:A]\ndescription = \n", "")


def test_config_in_toml_replace_if_nested_substitution(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEPLOY", "yes")
    project = tox_project({
        "pyproject.toml": """\
        [tool.tox.env.A]
        description = { replace = "if", condition = "env.DEPLOY", then = "{env_name}", else = "none" }
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:A]\ndescription = A\n", "")


def test_config_in_toml_replace_if_set_env(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAG_NAME", "v2.0")
    project = tox_project({
        "pyproject.toml": """\
        [tool.tox.env.A]
        set_env.MATURITY = { replace = "if", condition = "env.TAG_NAME", then = "production", else = "testing" }
        """
    })
    outcome = project.run("c", "-e", "A", "-k", "set_env")
    outcome.assert_success()
    assert "MATURITY=production" in outcome.out


def test_config_in_toml_replace_if_extend(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("V", "1")
    toml = """\
    [tool.tox.env.A]
    commands = [["echo", { replace = "if", condition = "env.V", then = ["-v"], else = ["-q"], extend = true }]]
    """
    outcome = tox_project({"pyproject.toml": toml}).run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    assert "-v" in outcome.out


@pytest.mark.parametrize(
    ("q_env", "expected_arg"),
    [
        pytest.param({"Q": "1"}, "-v", id="then_string_selected"),
        pytest.param({}, "-q", id="else_string_selected"),
    ],
)
def test_config_in_toml_replace_if_extend_scalar_string(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    q_env: dict[str, str],
    expected_arg: str,
) -> None:
    # Scalar-string then/else with extend=true must append as one item, not characters.
    #
    # Regression for a bug where ``commands = [["echo", { replace = "if", condition = "env.Q", then = "-v", else = "-q",
    # extend = true }]]`` produced ``commands = echo - v`` because ``list.extend(string)`` iterates over the string's
    # characters.
    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items() if k not in {"V", "Q"}} | q_env)
    toml = """\
    [tool.tox.env.A]
    commands = [["echo", { replace = "if", condition = "env.Q", then = "-v", else = "-q", extend = true }]]
    """
    outcome = tox_project({"pyproject.toml": toml}).run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    commands_line = outcome.out.split("commands = ", 1)[1].rstrip()
    assert commands_line.endswith(expected_arg), (
        f"commands line should end with the literal arg {expected_arg!r}, got: {commands_line!r}"
    )
    # The buggy output looked like "echo - v" or "echo - q"; assert no per-char splitting.
    assert " - " not in commands_line, f"commands line has per-character splitting: {commands_line!r}"


def test_config_in_toml_replace_if_extend_no_match_contributes_nothing(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A false ``if`` with no ``else`` and extend=true adds nothing, not an empty element.
    #
    # Regression for a bug where such an entry yielded ``commands = ''`` (failing as "'' is not list") because the
    # empty-string no-match result was appended instead of spread away.
    monkeypatch.delenv("Q", raising=False)
    toml = """\
    [tool.tox.env.A]
    commands = [
        ["echo", "hi"],
        { replace = "if", condition = "env.Q", then = [["echo", "bye"]], extend = true },
    ]
    """
    outcome = tox_project({"pyproject.toml": toml}).run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    commands_line = outcome.out.split("commands = ", 1)[1].rstrip()
    assert "echo hi" in commands_line
    assert "bye" not in commands_line


@pytest.mark.parametrize(
    ("key", "first", "then"),
    [
        pytest.param("deps", '"demo-base"', '["demo-linux-only"]', id="deps"),
        pytest.param("commands", '["echo", "hi"]', '[["echo", "bye"]]', id="commands"),
    ],
)
def test_config_in_toml_replace_extend_with_marker_rejected(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    first: str,
    then: str,
) -> None:
    monkeypatch.setenv("CI", "1")
    outcome = tox_project({
        "pyproject.toml": f"""\
        [tool.tox.env.A]
        {key} = [
            {first},
            {{ replace = "if", condition = "env.CI", then = {then}, extend = true, marker = "os_name == 'posix'" }},
        ]
        """
    }).run("c", "-e", "A", "-k", key)
    outcome.assert_failed()
    assert f"failed to load A.{key}: a replace with extend=true cannot have a marker" in outcome.out


def test_config_in_toml_replace_extend_with_marker_rejected_in_requires(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI", "1")
    outcome = tox_project({
        "tox.toml": """\
        requires = [
          "tox>=4",
          { replace = "if", condition = "env.CI", then = ["demo"], extend = true, marker = "extra == 'x'" },
        ]
        """
    }).run("c", "--core", "-k", "requires")
    outcome.assert_failed()
    assert "failed to load core.requires: a replace with extend=true cannot have a marker" in outcome.out


@pytest.mark.parametrize(
    ("condition_toml", "message"),
    [
        pytest.param(
            'then = "yes", else = "no"',
            "No condition was supplied in if replacement",
            id="missing_condition",
        ),
        pytest.param(
            'condition = "env.CI", else = "no"',
            "No 'then' value was supplied in if replacement",
            id="missing_then",
        ),
        pytest.param(
            'condition = "env.CI ===", then = "yes"',
            "Invalid condition expression: env.CI ===",
            id="invalid_syntax",
        ),
        pytest.param(
            'condition = "env.CI > env.X", then = "yes"',
            "Unsupported comparison operator in condition: env.CI > env.X",
            id="unsupported_compare",
        ),
        pytest.param(
            'condition = "1 + 2", then = "yes"',
            "Unsupported expression in condition: ",
            id="unsupported_expr",
        ),
    ],
)
def test_config_in_toml_replace_if_error(tox_project: ToxProjectCreator, condition_toml: str, message: str) -> None:
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env.A]
        description = {{ replace = "if", {condition_toml} }}
        """),
    })
    outcome = project.run("c", "-e", "A", "-k", "description")
    outcome.assert_failed()
    assert f"failed to load A.description: {message}" in outcome.out


def test_config_in_toml_invalid_substitution_fails_run(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """\
        [env.A]
        package = "skip"
        commands = [["python", "{glob:}"]]
        """,
    })
    outcome = project.run("r", "-e", "A")
    outcome.assert_failed(code=1)
    assert "A: failed to load A.commands: No pattern was supplied in glob substitution\n" in outcome.out
    assert "internal error" not in outcome.out


@pytest.mark.parametrize(
    ("env", "condition", "then", "else_", "expected"),
    [
        pytest.param("3.13-django50", "factor.django50", "has django50", "no django50", "has django50", id="positive"),
        pytest.param("3.13", "factor.django50", "has django50", "no django50", "no django50", id="negative"),
        pytest.param("py313-django50", "factor.django50 and factor.py313", "both", "not both", "both", id="and"),
        pytest.param("py313", "factor.django50 or factor.py313", "at least one", "neither", "at least one", id="or"),
    ],
)
def test_config_in_toml_replace_if_factor(
    tox_project: ToxProjectCreator, env: str, condition: str, then: str, else_: str, expected: str
) -> None:
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env."{env}"]
        description.replace = "if"
        description.condition = "{condition}"
        description.then = "{then}"
        description.else = "{else_}"
        """),
    })
    outcome = project.run("c", "-e", env, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env}]\ndescription = {expected}\n", "")


def test_config_in_toml_replace_if_factor_platform(tox_project: ToxProjectCreator) -> None:
    condition_val = f"factor.{sys.platform}"
    toml_str = f"""
        [tool.tox.env.task]
        description.replace = "if"
        description.condition = "{condition_val}"
        description.then = "correct platform"
        description.else = "wrong platform"
        """
    outcome = tox_project({"pyproject.toml": dedent(toml_str)}).run("c", "-e", "task", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:task]\ndescription = correct platform\n", "")


@pytest.mark.parametrize(
    "expected",
    [
        pytest.param(
            "not windows",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="windows takes the else branch"),
            id="not-windows",
        ),
        pytest.param(
            "windows",
            marks=pytest.mark.skipif(sys.platform != "win32", reason="only windows takes the else branch"),
            id="windows",
        ),
    ],
)
def test_config_in_toml_replace_if_factor_not(tox_project: ToxProjectCreator, expected: str) -> None:
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env."3.13"]
        description = { replace = "if", condition = "not factor.win32", then = "not windows", else = "windows" }
        """),
    })
    outcome = project.run("c", "-e", "3.13", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:3.13]\ndescription = {expected}\n", "")


def test_config_in_toml_replace_if_factor_combined_with_env(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI", "1")
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env."3.13-django50"]
        description.replace = "if"
        description.condition = "factor.django50 and env.CI"
        description.then = "django in CI"
        description.else = "other"
        """),
    })
    outcome = project.run("c", "-e", "3.13-django50", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:3.13-django50]\ndescription = django in CI\n", "")


@pytest.mark.parametrize(
    ("env_name", "condition", "expected"),
    [
        pytest.param("test-3.14", "factor['3.14']", "matched", id="match"),
        pytest.param("test-3.13", "factor['3.14']", "no match", id="no-match"),
        pytest.param("test-3.13", "not factor['3.14']", "not 3.14", id="negated"),
        pytest.param("test-3.14-3.13", "factor['3.14'] and factor['3.13']", "both", id="combined"),
    ],
)
def test_config_in_toml_replace_if_factor_subscript(
    tox_project: ToxProjectCreator, env_name: str, condition: str, expected: str
) -> None:
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env."{env_name}"]
        description.replace = "if"
        description.condition = "{condition}"
        description.then = "{expected}"
        description.else = "no match"
        """),
    })
    outcome = project.run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = {expected}\n", "")


@pytest.mark.parametrize(
    ("env_value", "condition", "expected"),
    [
        pytest.param("1", "env['CI']", "in CI", id="truthy"),
        pytest.param("true", "env['CI'] == 'true'", "ci true", id="compare"),
    ],
)
def test_config_in_toml_replace_if_env_subscript(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, env_value: str, condition: str, expected: str
) -> None:
    monkeypatch.setenv("CI", env_value)
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env.test]
        description.replace = "if"
        description.condition = "{condition}"
        description.then = "{expected}"
        description.else = "not CI"
        """),
    })
    outcome = project.run("c", "-e", "test", "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:test]\ndescription = {expected}\n", "")


@pytest.mark.parametrize(
    ("env_name", "condition", "expected"),
    [
        pytest.param("test-3.14", "env_name == 'test-3.14'", "exact", id="match"),
        pytest.param("test-3.13", "env_name == 'test-3.14'", "other", id="no-match"),
        pytest.param("test-3.14", "env_name != 'test-3.13'", "not 3.13", id="not-equal"),
    ],
)
def test_config_in_toml_replace_if_env_name(
    tox_project: ToxProjectCreator, env_name: str, condition: str, expected: str
) -> None:
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env."{env_name}"]
        description.replace = "if"
        description.condition = "{condition}"
        description.then = "{expected}"
        description.else = "other"
        """),
    })
    outcome = project.run("c", "-e", env_name, "-k", "description")
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:{env_name}]\ndescription = {expected}\n", "")


def test_config_in_toml_replace_if_list_without_extend_in_deps(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("X", "1")
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env_run_base]
        deps = [
            "pytest",
            { replace = "if", condition = "env.X", then = ["extra-pkg"] },
        ]
        """),
    })
    outcome = project.run("c", "-e", "py", "-k", "deps")
    outcome.assert_failed()
    assert "failed to load py.deps: deps expected str, list[str], or list[Requirement]" in outcome.out


def test_config_in_toml_replace_if_list_with_extend(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("X", "1")
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env_run_base]
        deps = [
            "pytest",
            { replace = "if", condition = "env.X", then = ["extra-pkg"], extend = true },
        ]
        """),
    })
    outcome = project.run("c", "-e", "py", "-k", "deps")
    outcome.assert_success()
    assert "extra-pkg" in outcome.out


_CMD: Final[str] = 'commands = [["python", "--version"]]'


@pytest.mark.parametrize(
    ("toml_body", "key", "expected_msg"),
    [
        pytest.param(f"description = 1\n{_CMD}", "description", "1 is not of type 'str'", id="description-int"),
        pytest.param(f"platform = 1\n{_CMD}", "platform", "1 is not of type 'str'", id="platform-int"),
        pytest.param(f"runner = 1\n{_CMD}", "runner", "1 is not of type 'str'", id="runner-int"),
        pytest.param(f"package = 1\n{_CMD}", "package", "1 is not of type 'str'", id="package-int"),
        pytest.param(f"pylock = 1\n{_CMD}", "pylock", "1 is not of type 'str'", id="pylock-int"),
        pytest.param(f"virtualenv_spec = 1\n{_CMD}", "virtualenv_spec", "1 is not of type 'str'", id="venv-spec-int"),
        pytest.param(f"ignore_errors = 42\n{_CMD}", "ignore_errors", "42 is not of type 'bool'", id="ignore-err-int"),
        pytest.param(
            f"parallel_show_output = 42\n{_CMD}", "parallel_show_output", "42 is not of type 'bool'", id="parallel-int"
        ),
        pytest.param(f"recreate = 42\n{_CMD}", "recreate", "42 is not of type 'bool'", id="recreate-int"),
        pytest.param(
            f"args_are_paths = 42\n{_CMD}", "args_are_paths", "42 is not of type 'bool'", id="args-are-paths-int"
        ),
        pytest.param(
            f"ignore_outcome = 42\n{_CMD}", "ignore_outcome", "42 is not of type 'bool'", id="ignore-outcome-int"
        ),
        pytest.param(f"fail_fast = 42\n{_CMD}", "fail_fast", "42 is not of type 'bool'", id="fail-fast-int"),
        pytest.param(f"skip_install = 42\n{_CMD}", "skip_install", "42 is not of type 'bool'", id="skip-install-int"),
        pytest.param(f"use_develop = 42\n{_CMD}", "use_develop", "42 is not of type 'bool'", id="use-develop-int"),
        pytest.param(
            f"system_site_packages = 42\n{_CMD}",
            "system_site_packages",
            "42 is not of type 'bool'",
            id="sys-site-pkg-int",
        ),
        pytest.param(f"always_copy = 42\n{_CMD}", "always_copy", "42 is not of type 'bool'", id="always-copy-int"),
        pytest.param(f"download = 42\n{_CMD}", "download", "42 is not of type 'bool'", id="download-int"),
        pytest.param(f"pip_pre = 42\n{_CMD}", "pip_pre", "42 is not of type 'bool'", id="pip-pre-int"),
        pytest.param(
            f"constrain_package_deps = 42\n{_CMD}",
            "constrain_package_deps",
            "42 is not of type 'bool'",
            id="constrain-pkg-deps-int",
        ),
        pytest.param(
            f"use_frozen_constraints = 42\n{_CMD}",
            "use_frozen_constraints",
            "42 is not of type 'bool'",
            id="frozen-constraints-int",
        ),
        pytest.param(
            f"skip_missing_interpreters = 42\n{_CMD}",
            "skip_missing_interpreters",
            "42 is not of type 'bool'",
            id="skip-missing-int",
        ),
        pytest.param(
            f'commands_retry = "bad"\n{_CMD}',
            "commands_retry",
            "value of type 'str' is not of type 'int'",
            id="cmd-retry-str",
        ),
        pytest.param(
            f"commands_retry = true\n{_CMD}",
            "commands_retry",
            "value of type 'bool' is not of type 'int'",
            id="cmd-retry-bool",
        ),
        pytest.param(
            f"commands_retry = 1.9\n{_CMD}",
            "commands_retry",
            "value of type 'float' is not of type 'int'",
            id="cmd-retry-float",
        ),
        pytest.param(
            f"suicide_timeout = true\n{_CMD}",
            "suicide_timeout",
            "value of type 'bool' is not of type 'float'",
            id="suicide-bool",
        ),
        pytest.param(
            f'suicide_timeout = "bad"\n{_CMD}',
            "suicide_timeout",
            "value of type 'str' is not of type 'float'",
            id="suicide-str",
        ),
        pytest.param(
            f'interrupt_timeout = "bad"\n{_CMD}',
            "interrupt_timeout",
            "value of type 'str' is not of type 'float'",
            id="interrupt-str",
        ),
        pytest.param(
            f'terminate_timeout = "bad"\n{_CMD}',
            "terminate_timeout",
            "value of type 'str' is not of type 'float'",
            id="terminate-str",
        ),
        pytest.param(f"env_dir = 1\n{_CMD}", "env_dir", "1 is not of type 'str'", id="env-dir-int"),
        pytest.param(f"env_tmp_dir = 1\n{_CMD}", "env_tmp_dir", "1 is not of type 'str'", id="env-tmp-dir-int"),
        pytest.param(f"env_log_dir = 1\n{_CMD}", "env_log_dir", "1 is not of type 'str'", id="env-log-dir-int"),
        pytest.param(f"change_dir = 1\n{_CMD}", "change_dir", "1 is not of type 'str'", id="change-dir-int"),
        pytest.param(f"pass_env = 42\n{_CMD}", "pass_env", "42 is not list", id="pass-env-not-list"),
        pytest.param(f"pass_env = [1]\n{_CMD}", "pass_env", "1 is not of type 'str'", id="pass-env-int-item"),
        pytest.param(
            f"disallow_pass_env = 42\n{_CMD}", "disallow_pass_env", "42 is not list", id="disallow-pass-env-not-list"
        ),
        pytest.param(
            f"allowlist_externals = [true]\n{_CMD}",
            "allowlist_externals",
            "True is not of type 'str'",
            id="allowlist-bool-item",
        ),
        pytest.param(
            f"base_python = 42\n{_CMD}",
            "base_python",
            "42 cannot cast to list[str] | str",
            id="base-python-not-list",
        ),
        pytest.param(f"labels = 42\n{_CMD}", "labels", "42 is not list", id="labels-not-list"),
        pytest.param(f"labels = [1]\n{_CMD}", "labels", "1 is not of type 'str'", id="labels-int-item"),
        pytest.param(f"extras = 42\n{_CMD}", "extras", "42 is not list", id="extras-not-list"),
        pytest.param(
            f"dependency_groups = 42\n{_CMD}", "dependency_groups", "42 is not list", id="dep-groups-not-list"
        ),
        pytest.param("commands = 42", "commands", "42 is not list", id="commands-not-list"),
        pytest.param("commands = [[1]]", "commands", "1 is not of type 'str'", id="commands-int-arg"),
        pytest.param("commands_pre = 42", "commands_pre", "42 is not list", id="commands-pre-not-list"),
        pytest.param("commands_post = 42", "commands_post", "42 is not list", id="commands-post-not-list"),
        pytest.param(
            "recreate_commands = [[1]]", "recreate_commands", "1 is not of type 'str'", id="recreate-cmds-int-arg"
        ),
        pytest.param(
            "extra_setup_commands = 42", "extra_setup_commands", "42 is not list", id="extra-setup-cmds-not-list"
        ),
        pytest.param(f"depends = 42\n{_CMD}", "depends", "env_list must be a list, got int", id="depends-not-list"),
        pytest.param(
            f"depends = [1]\n{_CMD}",
            "depends",
            "env_list items must be strings, product dicts, range dicts, or labeled dicts, got int",
            id="depends-int-item",
        ),
        pytest.param("deps = [1]", "deps", "deps expected str, list[str], or list[Requirement]", id="deps-int-item"),
        pytest.param("deps = true", "deps", "deps expected str, list[str], or list[Requirement]", id="deps-bool"),
        pytest.param(
            f"constraints = 42\n{_CMD}",
            "constraints",
            "constraints expected str, list[str], or list[Requirement]",
            id="constraints-int",
        ),
    ],
)
def test_config_in_toml_type_error_message(
    tox_project: ToxProjectCreator,
    toml_body: str,
    key: str,
    expected_msg: str,
) -> None:
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env_run_base]
        {toml_body}
        """),
    })
    outcome = project.run("c", "-e", "py", "-k", key)
    outcome.assert_failed()
    assert f"failed to load py.{key}" in outcome.out
    assert expected_msg in outcome.out


def test_config_in_toml_handled_error_on_run(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env_run_base]
        deps = [1]
        commands = [["python", "--version"]]
        """),
    })
    outcome = project.run("r", "-e", "py")
    outcome.assert_failed()
    assert "internal error" not in outcome.out
    assert "failed to load py.deps" in outcome.out
    assert "deps expected str, list[str], or list[Requirement]" in outcome.out


def test_config_in_toml_replace_ref_command(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.a]
        package = "skip"
        commands = [[{ replace = "ref", env = "a", key = "list_dependencies_command", extend = true }]]
        """),
    })
    outcome = project.run("c", "-e", "a", "-k", "commands")
    outcome.assert_success()
    assert "python" in outcome.out
    assert "pip" in outcome.out
    assert "freeze" in outcome.out


@pytest.mark.parametrize(
    ("setting", "key", "expected"),
    [
        pytest.param(
            'deps = [{ replace = "ref", env = "a", key = "deps", extend = true }, "attrs"]',
            "deps",
            "  requests\n  pytest>=8\n  attrs\n",
            id="deps-extend",
        ),
        pytest.param(
            'commands = { replace = "ref", env = "a", key = "commands" }',
            "commands",
            "  python -V\n  python -c pass\n",
            id="commands",
        ),
        pytest.param(
            'commands = [{ replace = "ref", env = "a", key = "commands", extend = true }, ["python", "-W"]]',
            "commands",
            "  python -V\n  python -c pass\n  python -W\n",
            id="commands-extend",
        ),
    ],
)
def test_config_in_toml_replace_ref_typed_value(
    tox_project: ToxProjectCreator, setting: str, key: str, expected: str
) -> None:
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.a]
        package = "skip"
        deps = ["requests", "pytest>=8"]
        commands = [["python", "-V"], ["python", "-c", "pass"]]
        [tool.tox.env.b]
        package = "skip"
        """)
        + setting,
    })
    outcome = project.run("c", "-e", "b", "-k", key)
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:b]\n{key} =\n{expected}", "")


@pytest.mark.parametrize(
    ("setting", "key", "expected"),
    [
        pytest.param(
            'commands = { replace = "ref", env = "a", key = "commands" }',
            "commands",
            [Command(["-", "python", "-V"]), Command(["!", "python", "-c", "pass"])],
            id="commands",
        ),
        pytest.param(
            'commands = [{ replace = "ref", env = "a", key = "commands", extend = true }, ["python", "-W"]]',
            "commands",
            [Command(["-", "python", "-V"]), Command(["!", "python", "-c", "pass"]), Command(["python", "-W"])],
            id="commands-extend",
        ),
        pytest.param(
            'install_command = { replace = "ref", env = "a", key = "install_command" }',
            "install_command",
            Command(["-", "python", "-m", "pip", "install"]),
            id="install-command",
        ),
    ],
)
def test_config_in_toml_replace_ref_command_prefixes(
    tox_project: ToxProjectCreator, setting: str, key: str, expected: Command | list[Command]
) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.a]
        package = "skip"
        commands = [["-", "python", "-V"], ["!", "python", "-c", "pass"]]
        install_command = ["-", "python", "-m", "pip", "install"]

        [tool.tox.env.b]
        package = "skip"
        """)
        + setting,
    }).run("c", "-e", "b", "-k", key)
    outcome.assert_success()
    assert outcome.env_conf("b")[key] == expected


def test_config_in_toml_replace_ref_path(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.a]
        package = "skip"
        change_dir = "sub"

        [tool.tox.env.b]
        package = "skip"
        change_dir = { replace = "ref", env = "a", key = "change_dir" }
        """),
    })
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "b", "-k", "change_dir")
    outcome.assert_success()
    assert outcome.env_conf("b")["change_dir"] == project.path / "sub"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        pytest.param("extras", {"x", "y"}, id="extras"),
        pytest.param("labels", {"lint"}, id="labels"),
        pytest.param("depends", EnvList(["c"]), id="depends"),
        pytest.param("description", "demo", id="description"),
    ],
)
def test_config_in_toml_replace_ref_value(
    tox_project: ToxProjectCreator, key: str, expected: set[str] | EnvList | str
) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env.a]
        package = "skip"
        extras = ["y", "x"]
        labels = ["lint"]
        depends = ["c"]
        description = "demo"

        [tool.tox.env.b]
        package = "skip"
        {key} = {{ replace = "ref", env = "a", key = "{key}" }}

        [tool.tox.env.c]
        package = "skip"
        """),
    }).run("c", "-e", "b", "-k", key)
    outcome.assert_success()
    assert outcome.env_conf("b")[key] == expected


def test_config_in_toml_replace_ref_constraints(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "pyproject.toml": dedent("""
        [tool.tox.env.a]
        package = "skip"
        constraints = ["c.txt"]
        [tool.tox.env.b]
        package = "skip"
        constraints = [{ replace = "ref", env = "a", key = "constraints", extend = true }]
        """),
        "c.txt": "urllib3<3",
    })
    outcome = project.run("c", "-e", "b", "-k", "constraints")
    outcome.assert_success()
    outcome.assert_out_err("[testenv:b]\nconstraints = c.txt\n", "")


@pytest.fixture
def extras_replace_ref_project(tox_project: ToxProjectCreator) -> ToxProject:
    return tox_project({
        "pyproject.toml": dedent("""
            [tool.tox.env_run_base]
            extras = ["RED"]

            [tool.tox.env.test]
            extras = [
              {replace = "ref", of = ["tool", "tox", "env_run_base", "extras"], extend = true},
              "GREEN"
            ]
            """)
    })


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        pytest.param(
            "tool.tox.env_run_base.extras=BLUE", "[testenv:test]\nextras =\n  blue\n  green\n", id="base-replace"
        ),
        pytest.param(
            "tool.tox.env_run_base.extras+=BLUE",
            "[testenv:test]\nextras =\n  blue\n  green\n  red\n",
            id="base-append",
        ),
        pytest.param("tool.tox.env.test.extras=BLUE", "[testenv:test]\nextras = blue\n", id="direct"),
    ],
)
def test_override_propagates_through_replace_ref_of(
    extras_replace_ref_project: ToxProject, monkeypatch: pytest.MonkeyPatch, override: str, expected: str
) -> None:
    # TOX_OVERRIDE on a referenced base value propagates through a ``{replace = "ref", of = [...]}`` ref (#3950).
    monkeypatch.setenv("TOX_OVERRIDE", override)

    outcome = extras_replace_ref_project.run("c", "-e", "test", "-k", "extras")
    outcome.assert_success()
    outcome.assert_out_err(expected, "")


_EXTEND_BASE_COMMANDS: Final[str] = """[
  { replace = "ref", of = ["tool", "tox", "env_run_base", "commands"], extend = true },
  ["python", "-c", "3"],
]"""


@pytest.mark.parametrize(
    ("base", "commands", "overrides", "expected"),
    [
        pytest.param(
            '[["python", "-c", "1"]]',
            _EXTEND_BASE_COMMANDS,
            ["tool.tox.env_run_base.commands=python -c 2"],
            "python -c 2\n  python -c 3",
            id="base-replace",
        ),
        pytest.param(
            '[["python", "-c", "1"]]',
            _EXTEND_BASE_COMMANDS,
            ["tool.tox.env_run_base.commands+=- python -c 2"],
            "python -c 1\n  - python -c 2\n  python -c 3",
            id="base-append",
        ),
        pytest.param(
            "[]",
            _EXTEND_BASE_COMMANDS,
            ["tool.tox.env_run_base.commands+=python -c 2"],
            "python -c 2\n  python -c 3",
            id="empty-base-append",
        ),
        pytest.param(
            '[["python", "-c", "1"]]',
            _EXTEND_BASE_COMMANDS,
            ["tool.tox.env_run_base.commands=python -c 2 {posargs:a b}"],
            "python -c 2 a b\n  python -c 3",
            id="posargs-split",
        ),
        pytest.param(
            '[["python", "-c", "1"]]',
            '{ replace = "ref", of = ["tool", "tox", "env_run_base", "commands"] }',
            ["tool.tox.env_run_base.commands+=python -c 2"],
            "python -c 1\n  python -c 2",
            id="whole-value-append",
        ),
        pytest.param(
            '[["python", "-c", "1"]]',
            _EXTEND_BASE_COMMANDS,
            [
                "tool.tox.env_run_base.commands=python -c 2",
                "tool.tox.env_run_base.commands+=python -c 4",
            ],
            "python -c 2\n  python -c 4\n  python -c 3",
            id="replace-then-append",
        ),
        pytest.param(
            '[["python", "-c", "1"]]',
            _EXTEND_BASE_COMMANDS,
            [
                "tool.tox.env_run_base.commands+=python -c 4",
                "tool.tox.env_run_base.commands=python -c 2",
            ],
            "python -c 2\n  python -c 3",
            id="append-then-replace",
        ),
        pytest.param(
            '[["python", "-c", "1"]]',
            _EXTEND_BASE_COMMANDS,
            [
                "tool.tox.env_run_base.commands=python -c 2",
                "tool.tox.env_run_base.commands=python -c 5",
                "tool.tox.env_run_base.commands+=python -c 4",
            ],
            "python -c 5\n  python -c 4\n  python -c 3",
            id="last-replace-wins",
        ),
    ],
)
def test_override_of_commands_propagates_through_replace_ref_of(
    tox_project: ToxProjectCreator, base: str, commands: str, overrides: list[str], expected: str
) -> None:
    project = tox_project({
        "pyproject.toml": f"""
[tool.tox.env_run_base]
package = "skip"
commands = {base}

[tool.tox.env.test]
commands = {commands}
""",
    })

    flags = [flag for override in overrides for flag in ("-x", override)]
    outcome = project.run("c", "-e", "test", "-k", "commands", *flags)
    outcome.assert_success()
    outcome.assert_out_err(f"[testenv:test]\ncommands =\n  {expected}\n", "")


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
def test_toml_machine_isa_does_not_override_explicit_env_factor(tox_project: ToxProjectCreator, other_isa: str) -> None:
    # Regression test for #3903: explicit ISA in env name takes precedence over machine ISA in TOML.
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env_run_base]
        package = "skip"
        description = {{ replace = "if", condition = "factor.{_MACHINE_ISA}", then = "{_MACHINE_ISA}_val", \
else = {{ replace = "if", condition = "factor.{other_isa}", then = "{other_isa}_val", else = "unknown" }} }}

        [tool.tox.env.py39-{other_isa}]
        """),
    })
    # Env name contains other_isa, so only other_isa condition should match, not machine ISA.
    outcome = project.run("c", "-e", f"py39-{other_isa}", "-k", "description")
    outcome.assert_success()
    assert f"{other_isa}_val" in outcome.out
    assert f"{_MACHINE_ISA}_val" not in outcome.out


def test_toml_machine_isa_implicit_when_no_env_isa(tox_project: ToxProjectCreator) -> None:
    # Machine ISA is added implicitly to TOML factors when no ISA factor is in the env name.
    project = tox_project({
        "pyproject.toml": dedent(f"""
        [tool.tox.env_run_base]
        package = "skip"
        description = {{ replace = "if", condition = "factor.{_MACHINE_ISA}", then = "matched", else = "no-match" }}

        [tool.tox.env.py39]
        """),
    })
    # No ISA in env name, so machine ISA should be added implicitly.
    outcome = project.run("c", "-e", "py39", "-k", "description")
    outcome.assert_success()
    assert "matched" in outcome.out


def test_empty_tool_tox_table_defers_to_tox_toml(tox_project: ToxProjectCreator) -> None:
    # A leftover empty [tool.tox] stub has no usable configuration and must not shadow tox.toml.
    project = tox_project({
        "pyproject.toml": "[project]\nname='demo'\nversion='1.0'\n[tool.tox]\n",
        "tox.toml": 'env_list = ["special"]\n',
    })

    outcome = project.run("l", "--no-desc", "-q")

    outcome.assert_success()
    outcome.assert_out_err("special\n", "")


@pytest.mark.parametrize(
    ("key", "toml_value", "expected_error"),
    [
        pytest.param(
            "commands",
            '["python deploy.py --token={env:DEPLOY_TOKEN}"]',
            "value of type 'str' is not list",
            id="commands",
        ),
        pytest.param("commands_retry", '"{env:DEPLOY_TOKEN}"', "value of type 'str' is not of type 'int'", id="retry"),
        pytest.param(
            "suicide_timeout", '"{env:DEPLOY_TOKEN}"', "value of type 'str' is not of type 'float'", id="suicide"
        ),
        pytest.param(
            "interrupt_timeout", '"{env:DEPLOY_TOKEN}"', "value of type 'str' is not of type 'float'", id="interrupt"
        ),
        pytest.param(
            "terminate_timeout", '"{env:DEPLOY_TOKEN}"', "value of type 'str' is not of type 'float'", id="terminate"
        ),
    ],
)
def test_config_in_toml_type_error_hides_substituted_value(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, key: str, toml_value: str, expected_error: str
) -> None:
    expanded_value: Final[str] = "s3cr3t-t0ken"
    monkeypatch.setenv("DEPLOY_TOKEN", expanded_value)
    outcome: Final[ToxRunOutcome] = tox_project({
        "pyproject.toml": f"""
        [tool.tox.env.A]
        {key} = {toml_value}
        """
    }).run("c", "-e", "A", "-k", key)
    assert f"failed to load A.{key}: {expected_error}" in outcome.out
    assert all(expanded_value not in output for output in (outcome.out, outcome.err))


@pytest.mark.parametrize(
    ("key", "numeric_value"),
    [
        pytest.param("commands_retry", "2", id="retry"),
        pytest.param("suicide_timeout", "1.5", id="suicide"),
        pytest.param("interrupt_timeout", "1.5", id="interrupt"),
        pytest.param("terminate_timeout", "1.5", id="terminate"),
    ],
)
def test_config_in_toml_numeric_substitution_still_converts(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, key: str, numeric_value: str
) -> None:
    monkeypatch.setenv("NUMERIC_VALUE", numeric_value)
    outcome: Final[ToxRunOutcome] = tox_project({
        "pyproject.toml": f"""
        [tool.tox.env.A]
        {key} = "{{env:NUMERIC_VALUE}}"
        """
    }).run("c", "-e", "A", "-k", key)
    outcome.assert_success()
    assert f"{key} = {numeric_value}" in outcome.out


def test_config_in_toml_replace_glob_root_with_glob_characters(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project: Final[ToxProject] = tox_project(
        {
            "pyproject.toml": dedent("""
            [tool.tox.env.A]
            commands = [["echo", { replace = "glob", pattern = "dist/*.whl", default = ["none"], extend = true }]]
            """),
            "dist": {"a.whl": ""},
        },
        prj_path=tmp_path / "proj[1]",
    )
    outcome: Final[ToxRunOutcome] = project.run("c", "-e", "A", "-k", "commands")
    outcome.assert_success()
    assert outcome.env_conf("A")["commands"] == [Command(args=["echo", str(project.path / "dist" / "a.whl")])]
