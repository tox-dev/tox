from __future__ import annotations

import json
import locale
import os
from hashlib import sha256
from textwrap import dedent
from typing import TYPE_CHECKING, Any, Final, TypedDict
from zipfile import ZipFile

import pytest
from packaging.requirements import Requirement

from tox.config.types import Command
from tox.plugin import impl
from tox.pytest import register_inline_plugin
from tox.report import HandledError
from tox.tox_env.errors import Fail
from tox.tox_env.python.pip.pip_install import Pip
from tox.tox_env.python.virtual_env.runner import VirtualEnvRunner
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType
    from typing_extensions import TypeIs

    from tox.config.main import Config
    from tox.pytest import CaptureFixture, ToxProject, ToxProjectCreator, ToxRunOutcome
    from tox.tox_env.register import ToxEnvRegister
    from tox.util.json_types import JsonValue

_PYLOCK_ENV_CONFIG: Final[str] = dedent("""\
    [env_run_base]
    skip_install = true
    pylock = "pylock.toml"
""")
_PYLOCK_ENV_TOML: Final[str] = dedent("""\
    lock-version = "1.0"
    created-by = "test-tool"

    [[packages]]
    name = "alpha"
    version = "1.0"

    [packages.archive]
    url = "${LOCK_URL}"
    hashes = { sha256 = "abc" }
""")


@pytest.mark.parametrize("arg", [pytest.param(object, id="object"), pytest.param([object], id="object-2")])
def test_pip_install_bad_type(
    tox_project: ToxProjectCreator,
    capfd: CaptureFixture,
    arg: Any,
) -> None:
    result = tox_project({"tox.ini": ""}).run("l")
    result.assert_success()
    pip = result.state.envs["py"].installer

    with pytest.raises(SystemExit, match="1"):
        pip.install(arg, "section", "type")
    out, err = capfd.readouterr()
    assert not err
    assert f"pip cannot install {object!r}" in out


def test_pip_install_empty_list(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": ""})
    result = proj.run("l")
    result.assert_success()

    pip = result.state.envs["py"].installer
    execute_calls = proj.patch_execute(lambda _request: None)
    pip.install([], "section", "type")
    assert execute_calls.call_count == 0


def test_direct_reference_directory_in_install_working_directory(
    tox_project: ToxProjectCreator, mocker: MockerFixture
) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage = skip"})
    result = project.run("l", "-c", project.path.name, from_cwd=project.path.parent)
    result.assert_success()
    project.patch_execute(lambda _request: 0)
    directory = mocker.patch("tox.tox_env.python.pip.req.util.isdir", autospec=True, return_value=True)
    ref = "example @ https://packages.example/example.whl"
    with pytest.raises(Fail, match=r"pip would install example from a local directory instead of its URL"):
        result.state.envs["py"].installer.install([Requirement(ref)], "test", "deps")
    directory.assert_called_once_with(project.path / ref)


def test_pip_install_empty_command_error(tox_project: ToxProjectCreator) -> None:
    pip = tox_project({"tox.ini": "[testenv]\ninstall_command="}).run("l").state.envs["py"].installer

    with pytest.raises(
        HandledError, match=r"failed to load py\.install_command: attempting to parse '' into a command"
    ):
        pip.install([Requirement("name")], "section", "type")


@pytest.mark.parametrize(
    ("files", "overrides"),
    [
        pytest.param(
            {"tox.ini": "[testenv]\npip_pre=true\ninstall_command=echo '{opts}' prefix={packages} {packages} tail"},
            [],
            id="ini",
        ),
        pytest.param(
            {
                "tox.ini": "[base]\ntemplate=echo {opts} prefix={packages} {packages} tail\n"
                "[testenv]\npip_pre=true\ninstall_command={[base]template}"
            },
            [],
            id="ini-reference",
        ),
        pytest.param(
            {
                "tox.ini": "[testenv:py{3,310}]\ninstall_command=echo {opts} prefix={packages} {packages} tail\n"
                "[testenv:py]\npip_pre=true\ninstall_command={[testenv:py3]install_command}"
            },
            [],
            id="ini-generative-reference",
        ),
        pytest.param(
            {
                "tox.ini": "[base]\nslot={packages}\n[testenv]\npip_pre=true\n"
                'install_command=echo {env:TOX_TEST_UNSET:{opts}} prefix={packages} "{[base]slot}" tail'
            },
            [],
            id="ini-default-quoted-reference",
        ),
        pytest.param(
            {
                "tox.toml": "[env.py]\npip_pre=true\n"
                'install_command=["echo", "{opts}", "prefix={packages}", "{packages}", "tail"]'
            },
            [],
            id="toml",
        ),
        pytest.param(
            {"tox.toml": "[env.py]\npip_pre=true"},
            ["-x", "env.py.install_command=echo '{opts}' prefix={packages} {packages} tail"],
            id="override",
        ),
    ],
)
def test_pip_install_command_template(
    tox_project: ToxProjectCreator, files: dict[str, str], overrides: list[str]
) -> None:
    outcome: Final[ToxRunOutcome] = tox_project(files).run("l", *overrides)
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "--pre", "prefix={packages}", "packaging", "tail"]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.ini": "[testenv]\n" r"install_command=echo \{opts\} {opts} \{packages\} {packages} tail"},
            id="ini",
        ),
        pytest.param(
            {
                "tox.toml": "[env.py]\n"
                "install_command = "
                r"""["echo", '\{opts\}', "{opts}", '\{packages\}', "{packages}", "tail"]""",
            },
            id="toml",
        ),
    ],
)
def test_pip_install_command_escaped_braces_are_literal(tox_project: ToxProjectCreator, files: dict[str, str]) -> None:
    outcome: Final[ToxRunOutcome] = tox_project(files).run("l")
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "{opts}", "{packages}", "packaging", "tail"]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {
                "tox.ini": "[base]\ntemplate=echo {env:OPT} {opts} {env:PKG} {packages} tail\n"
                "[testenv]\ninstall_command={[base]template}"
            },
            id="ini-reference",
        ),
        pytest.param(
            {
                "tox.ini": "[testenv:py{3,310}]\ninstall_command=echo {env:OPT} {opts} {env:PKG} {packages} tail\n"
                "[testenv:py]\ninstall_command={[testenv:py3]install_command}"
            },
            id="ini-generative-reference",
        ),
        pytest.param(
            {
                "tox.toml": '[env.py]\ninstall_command=["echo", {replace="env", name="OPT"}, "{opts}", '
                '{replace="env", name="PKG"}, "{packages}", "tail"]'
            },
            id="toml",
        ),
    ],
)
def test_pip_install_command_env_literals(
    tox_project: ToxProjectCreator, files: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPT", "{opts}")
    monkeypatch.setenv("PKG", "{packages}")
    outcome = tox_project(files).run("l")
    outcome.assert_success()
    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "{opts}", "{packages}", "packaging", "tail"]


@pytest.mark.parametrize(
    "ini",
    [
        pytest.param(
            '[base]\ntemplate="{env:PROGRAM}" {opts} {packages} tail\n'
            "[testenv]\npip_pre=true\ninstall_command={[base]template}",
            id="raw",
        ),
        pytest.param(
            '[testenv:py{3,310}]\ninstall_command="{env:PROGRAM}" {opts} {packages} tail\n'
            "[testenv:{middle,other}]\ninstall_command={[testenv:py3]install_command}\n"
            "[testenv:py]\npip_pre=true\ninstall_command={[testenv:middle]install_command}",
            id="nested",
        ),
    ],
)
def test_pip_install_command_substituted_dash(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, ini: str
) -> None:
    monkeypatch.setenv("PROGRAM", "-")
    outcome = tox_project({"tox.ini": ini}).run("l")
    outcome.assert_success()
    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["-", "--pre", "packaging", "tail"]


def test_pip_install_command_toml_template_reference_keeps_slots(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": """
        [env.source]
        install_command = ["echo", "{packages}", "tail"]

        [env.py]
        install_command = { replace = "ref", env = "source", key = "install_command" }
        """,
    }).run("l")
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "packaging", "tail"]


@pytest.mark.parametrize(
    ("install_command", "overrides"),
    [
        pytest.param('{ replace = "ref", env = "source", key = "install_command" }', [], id="ref"),
        pytest.param('[{ replace = "ref", env = "source", key = "install_command", extend = true }]', [], id="extend"),
        pytest.param(
            '[{ replace = "ref", env = "source", key = "install_command", extend = true }, "{opts}"]',
            [],
            id="extend-opts",
        ),
        pytest.param('["true"]', ["-x", "env.py.install_command={[env.source]install_command}"], id="override"),
    ],
)
@pytest.mark.parametrize(
    ("source_pre", "pre", "expected"),
    [
        pytest.param("true", "false", ["echo", "packaging", "tail"], id="source-pre"),
        pytest.param("false", "true", ["echo", "--pre", "packaging", "tail"], id="own-pre"),
    ],
)
def test_pip_install_command_toml_reference_uses_own_options(
    tox_project: ToxProjectCreator,
    install_command: str,
    overrides: list[str],
    source_pre: str,
    pre: str,
    expected: list[str],
) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f"""
        [env.source]
        pip_pre = {source_pre}
        install_command = ["echo", "{{opts}}", "{{packages}}", "tail"]

        [env.py]
        pip_pre = {pre}
        install_command = {install_command}
        """,
    }).run("l", *overrides)
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == expected


@pytest.mark.parametrize(
    ("setting", "overrides", "key", "expected"),
    [
        pytest.param(
            'commands = [{ replace = "ref", env = "source", key = "install_command" }]',
            [],
            "commands",
            [Command(["echo", "--pre"])],
            id="commands",
        ),
        pytest.param(
            "",
            ["-x", "env.py.commands={[env.full]install_command}"],
            "commands",
            [Command(["echo", "--pre", "{packages}"])],
            id="commands-override",
        ),
        pytest.param(
            "",
            ["-x", "env.py.install_command=sh -c '{[env.source]install_command}'"],
            "install_command",
            Command(["sh", "-c", "echo --pre"]),
            id="quoted-override",
        ),
        pytest.param(
            "",
            ["-x", 'env.py.install_command=sh -c "{[env.text]install_command}"'],
            "install_command",
            Command(["sh", "-c", Command(["echo", "--pre", "{packages}"]).shell]),
            id="quoted-override-literal",
        ),
        pytest.param(
            'install_command = ["sh", "-c", "{[env.full]install_command}"]',
            [],
            "install_command",
            Command(["sh", "-c", Command(["echo", "--pre", "{packages}"]).shell]),
            id="string",
        ),
        pytest.param(
            'install_command = { replace = "ref", env = "source", key = "list_dependencies_command" }',
            [],
            "install_command",
            Command(["list"]),
            id="other-key",
        ),
    ],
)
def test_pip_install_command_toml_reference_outside_template(
    tox_project: ToxProjectCreator, setting: str, overrides: list[str], key: str, expected: Command | list[Command]
) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f"""
        [env.source]
        pip_pre = true
        install_command = ["echo", "{{opts}}"]
        list_dependencies_command = ["list"]

        [env.full]
        pip_pre = true
        install_command = ["echo", "{{opts}}", "{{packages}}"]

        [env.text]
        pip_pre = true
        install_command = ["echo", "{{opts}}", '\\{{packages\\}}']

        [env.py]
        {setting}
        """,
    }).run("l", *overrides)
    outcome.assert_success()
    assert outcome.env_conf("py")[key] == expected


@pytest.mark.parametrize(
    ("install_command", "expected"),
    [
        pytest.param(
            '{ replace = "ref", of = ["env_run_base", "install_command"] }',
            ["echo", "--pre", "packaging", "tail"],
            id="ref-of",
        ),
        pytest.param(
            '[{ replace = "ref", of = ["env_run_base", "install_command"], extend = true }, "more"]',
            ["echo", "--pre", "packaging", "tail", "more"],
            id="ref-of-extend",
        ),
        pytest.param(
            '{ replace = "if", condition = "factor.py", then = ["echo", "{opts}", "{packages}", "tail"] }',
            ["echo", "--pre", "packaging", "tail"],
            id="if",
        ),
    ],
)
def test_pip_install_command_toml_replacement_keeps_slots(
    tox_project: ToxProjectCreator, install_command: str, expected: list[str]
) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f"""
        [env_run_base]
        pip_pre = true
        install_command = ["echo", "{{opts}}", "{{packages}}", "tail"]

        [env.py]
        install_command = {install_command}
        """,
    }).run("l")
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == expected


@pytest.mark.parametrize(
    ("files", "overrides"),
    [
        pytest.param(
            {
                "tox.toml": "[env.source]\npip_pre = true\n[env.py]\n"
                'install_command = { replace = "ref", env = "source", key = "install_command" }'
            },
            [],
            id="toml",
        ),
        pytest.param(
            {"tox.toml": '[env.source]\npip_pre = true\n[env.py]\ninstall_command = ["true"]'},
            ["-x", "env.py.install_command={[env.source]install_command}"],
            id="toml-override",
        ),
        pytest.param(
            {
                "tox.ini": "[testenv:sr{a,b}]\npip_pre = true\n"
                "[testenv:py]\ninstall_command = {[testenv:sra]install_command}"
            },
            [],
            id="ini",
        ),
    ],
)
def test_pip_install_command_reference_to_plain_default(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], overrides: list[str]
) -> None:
    def default(_pip: Pip, _conf: Config, _env_name: str | None) -> Command:
        return Command(["echo", "{opts}", "{packages}", "tail"])

    monkeypatch.setattr(Pip, "default_install_command", default)
    outcome: Final[ToxRunOutcome] = tox_project(files).run("l", *overrides)
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "packaging", "tail"]


@pytest.mark.parametrize(
    ("install_command", "overrides"),
    [
        pytest.param('{ replace = "ref", env = "source", key = "install_command" }', [], id="ref"),
        pytest.param('["true"]', ["-x", "env.py.install_command={[env.source]install_command}"], id="override"),
    ],
)
def test_pip_install_command_toml_reference_to_list(
    tox_project: ToxProjectCreator, mocker: MockerFixture, install_command: str, overrides: list[str]
) -> None:
    def add_tail(args: list[str]) -> list[str]:
        return [*args, "tail"]

    class ListInstaller(Pip):
        @override
        def _register_config(self) -> None:
            self._env.conf.add_config(
                "install_command", of_type=list[str], default=["echo"], desc="install command", post_process=add_tail
            )

    class ListRunner(VirtualEnvRunner):
        @property
        @override
        def installer(self) -> Pip:
            if self._installer is None:
                self._installer = ListInstaller(self)
            return self._installer

        @staticmethod
        @override
        def id() -> str:
            return "list"

    @impl
    def tox_register_tox_env(register: ToxEnvRegister) -> None:
        register.add_run_env(ListRunner)

    register_inline_plugin(mocker, tox_register_tox_env)
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f'[env.source]\nrunner = "list"\n[env.py]\ninstall_command = {install_command}'
    }).run("l", *overrides)
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "tail", "packaging"]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"tox.ini": "[testenv]\ninstall_command=echo {opts} {packages} {opts} {packages}"}, id="ini"),
        pytest.param(
            {"tox.toml": '[env.py]\ninstall_command = ["echo", "{opts}", "{packages}", "{opts}", "{packages}"]'},
            id="toml",
        ),
    ],
)
def test_pip_install_command_repeated_slots(tox_project: ToxProjectCreator, files: dict[str, str]) -> None:
    outcome: Final[ToxRunOutcome] = tox_project(files).run("l")
    outcome.assert_success()

    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "packaging", "{packages}"]


def test_pip_install_slot_skips_literals(tox_project: ToxProjectCreator) -> None:
    outcome = tox_project({"tox.ini": "[testenv]\n" r"install_command=echo \{opts\} \{packages\} {packages} tail"}).run(
        "l"
    )
    outcome.assert_success()
    command = outcome.env_conf("py").get("install_command", Command)
    assert (Pip.install_slot(command, "{opts}"), Pip.install_slot(command, "{packages}")) == (5, 3)


def test_pip_install_command_mutation_can_add_slot(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": "[testenv]\ninstall_command=echo tail"}).run("l")
    outcome.assert_success()

    outcome.env_conf("py").get("install_command", Command).args.insert(1, "{packages}")
    installer = outcome.state.envs["py"].installer
    assert isinstance(installer, Pip)
    assert installer.build_install_cmd(["packaging"]) == ["echo", "packaging", "tail"]


@pytest.mark.parametrize(
    ("key", "use"),
    [
        pytest.param(
            "install_command",
            lambda pip: pip.install([Requirement("name")], "section", "type"),
            id="install_command",
        ),
        pytest.param("list_dependencies_command", lambda pip: pip.installed(), id="list_dependencies_command"),
    ],
)
def test_pip_toml_empty_command_error(
    tox_project: ToxProjectCreator,
    key: str,
    use: Callable[[Any], object],  # simplint: ignore[imprecise-annotation]  # test values have any type
) -> None:
    pip = tox_project({"tox.toml": f"[env.py]\n{key} = []"}).run("l").state.envs["py"].installer

    with pytest.raises(HandledError, match=rf"failed to load py\.{key}: attempting to parse \[\] into a command"):
        use(pip)


def test_pip_install_flags_only_error(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[testenv:py]\ndeps=-i a"}).run("r")
    result.assert_failed()
    assert "no dependencies for tox env py within deps" in result.out


@pytest.mark.parametrize(
    ("content", "error"),
    [
        pytest.param(
            "-r requirements.txt",
            "only constraints files or URLs can be provided",
            id="requirements file are not constraints files",
        ),
        pytest.param(
            "-c constraints.txt",
            "only constraints files or URLs can be provided",
            id="constraints flag is unnecessary",
        ),
        pytest.param("tox==4.23.0", "Could not open requirements file", id="constraints must be specified in a file"),
    ],
)
def test_pip_install_invalid_constraints_error(tox_project: ToxProjectCreator, content: str, error: str) -> None:

    result = tox_project({"tox.ini": f"[testenv:py]\nconstraints={content}\nskip_install=true"}).run("r")
    result.assert_failed()
    assert error in result.out


def test_pip_install_new_flag_recreates(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv:py]\ndeps=a\nskip_install=true"})
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()

    (proj.path / "tox.ini").write_text("[testenv:py]\ndeps=a\n -i i\nskip_install=true")
    result_second = proj.run("r")
    result_second.assert_success()
    assert "recreate env because changed install flag(s) added index_url=['i']" in result_second.out
    assert "install_deps> python -I -m pip install a -i i" in result_second.out


def test_pip_install_no_binary_on_separate_lines(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({
        "tox.ini": "[testenv:py]\ndeps=\n --no-binary six\n --no-binary packaging\n a\nskip_install=true"
    })
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == [
        "python",
        "-I",
        "-m",
        "pip",
        "install",
        "a",
        "--no-binary",
        "packaging,six",
    ]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["a=={env:VERSION}", "-c c.txt"]'}, id="toml-list"
        ),
        pytest.param({"tox.toml": '[env_run_base]\npackage="skip"\ndeps="a=={env:VERSION}\\n-c c.txt"'}, id="toml-str"),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\ndeps=["a=={env:VERSION}"]\n'
                '[env.py]\ndeps=["{[env_run_base]deps}", "-c c.txt"]'
            },
            id="toml-reference",
        ),
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["{env:MISSING:a=={env:VERSION}}"]'},
            id="nested-default",
        ),
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["{env:MISSING:--trusted-host host:{env:VERSION}}"]'},
            id="nested-default-after-delimiter",
        ),
        pytest.param({"tox.ini": "[testenv]\npackage=skip\ndeps=\n a=={env:VERSION}\n -c c.txt"}, id="ini"),
    ],
)
@pytest.mark.parametrize(
    ("version", "message"),
    [
        pytest.param("1\n--pre", "cannot add a line break", id="line-feed"),
        pytest.param("1\u2028--pre", "cannot add a line break", id="line-separator"),
        pytest.param("1 \\", "cannot end a line with a backslash", id="line-continuation"),
    ],
)
def test_pip_install_deps_substitution_cannot_add_line(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], version: str, message: str
) -> None:
    monkeypatch.setenv("VERSION", version)
    monkeypatch.delenv("MISSING", raising=False)
    project: Final[ToxProject] = tox_project({**files, "c.txt": ""})
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert message in result.out
    assert execute_calls.call_count == 0


@pytest.mark.parametrize(
    "line_break", [pytest.param("\n", id="line-feed"), pytest.param("\u2028", id="line-separator")]
)
@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\nchange_dir="{env:SERVICE}"\ndeps=["{change_dir}"]'},
            id="toml-deps",
        ),
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\nchange_dir="{env:SERVICE}"\nconstraints=["{change_dir}"]'},
            id="toml-constraints",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nchange_dir="{env:SERVICE}"\n'
                '[env.py]\ndeps=[{replace="ref", env="py", key="change_dir"}]'
            },
            id="toml-ref-table",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nchange_dir={env:SERVICE}\ndeps={change_dir}"}, id="ini-deps"
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nchange_dir={env:SERVICE}\nconstraints={change_dir}"},
            id="ini-constraints",
        ),
    ],
)
def test_pip_install_path_reference_cannot_add_line(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], line_break: str
) -> None:
    monkeypatch.setenv("SERVICE", f"billing{line_break}pkg")
    project: Final[ToxProject] = tox_project(files)
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert "a substitution within a requirement cannot add a line break" in result.out
    assert execute_calls.call_count == 0


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"tox.toml": '[env_run_base]\npackage="skip"\ndeps="a"\nconstraints=["{env:C}.txt"]'}, id="toml"),
        pytest.param({"tox.ini": "[testenv]\npackage=skip\ndeps=a\nconstraints={env:C}.txt"}, id="ini"),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\ndeps=a\nconstraints={env:MISSING:file:{env:C}}"},
            id="nested-default-after-delimiter",
        ),
    ],
)
def test_pip_install_constraints_substitution_cannot_add_line(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> None:
    monkeypatch.setenv("C", "c.txt\nd")
    monkeypatch.delenv("MISSING", raising=False)
    project: Final[ToxProject] = tox_project({**files, "c.txt": "", "d.txt": ""})
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert "a substitution within a requirement cannot add a line break" in result.out
    assert execute_calls.call_count == 0


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["--extra-index-url https://host/{env:PART}", "pkg"]'},
            id="toml",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\ndeps=\n --extra-index-url https://host/{env:PART}\n pkg"},
            id="ini",
        ),
    ],
)
def test_pip_install_deps_substitution_cannot_add_option(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> None:
    monkeypatch.setenv("PART", "value --index-url=https://other/simple")
    project: Final[ToxProject] = tox_project(files)
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert "a requirement substitution cannot change pip options" in result.out
    assert execute_calls.call_count == 0


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["./packages/{env:COMPONENT}"]'}, id="toml-substitution"
        ),
        pytest.param({"tox.ini": "[testenv]\npackage=skip\ndeps=./packages/{env:COMPONENT}"}, id="ini-substitution"),
    ],
)
@pytest.mark.parametrize(
    ("component", "expected"),
    [
        pytest.param("core", f"packages{os.sep}core", id="plain"),
        pytest.param(
            '../core; os_name not in "/"', f'.{os.sep}core; os_name not in "{os.sep}"', id="marker-holding-separator"
        ),
        pytest.param("../core @ file:/c.whl", f".{os.sep}core @ file:{os.sep}c.whl", id="direct-reference"),
    ],
)
def test_pip_install_substituted_local_path_stays_local(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str],
    component: str,
    expected: str,
) -> None:
    monkeypatch.setenv("COMPONENT", component)
    project: Final[ToxProject] = tox_project(files)
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("r", "-e", "py").assert_success()

    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", expected]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\nconstraints=["constraints/{env:PART}.txt"]'},
            id="toml",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nconstraints=constraints/{env:PART}.txt"},
            id="ini",
        ),
    ],
)
@pytest.mark.parametrize(
    "part",
    [
        pytest.param("stable.txt --index-url=https://other/simple #", id="blank"),
        pytest.param("stable.txt\t--index-url=https://other/simple", id="tab"),
        pytest.param('stable.txt "--index-url=https://other/simple"', id="double-quoted"),
        pytest.param("stable.txt '-rhttps://other/requirements'", id="single-quoted"),
        pytest.param("stable.txt \\--index-url=https://other/simple", id="backslash"),
        pytest.param("stable.txt ''--index-url=https://other/simple", id="empty-quotes"),
    ],
)
def test_pip_install_constraints_substitution_cannot_add_option(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], part: str
) -> None:
    monkeypatch.setenv("PART", part)
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", "constraints")

    result.assert_failed()
    assert "a requirement substitution cannot change pip options" in result.out


_PATH_VERSIONS: Final[list[pytest.ParameterSet]] = [
    pytest.param("=x/../../planted", id="arbitrary-equality-path"),
    pytest.param("=x\\..\\planted", id="arbitrary-equality-windows-path"),
    pytest.param("1.0+x.zip", id="local-version-archive"),
]


@pytest.mark.parametrize("version", _PATH_VERSIONS)
def test_pip_install_deps_version_cannot_name_path(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setenv("VERSION", version)
    project: Final[ToxProject] = tox_project({
        "tox.toml": '[env_run_base]\npackage="skip"\ndeps=["setuptools=={env:VERSION}"]'
    })
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert f"pip would install setuptools=={version} from a local path" in result.out
    assert execute_calls.call_count == 0


@pytest.mark.parametrize("version", _PATH_VERSIONS)
def test_pip_install_pkg_env_deps_version_cannot_name_path(
    tox_project: ToxProjectCreator, demo_pkg_setuptools: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setenv("VERSION", version)
    project: Final[ToxProject] = tox_project(
        {"tox.ini": "[testenv]\npackage=editable-legacy\n[testenv:.pkg]\ndeps=setuptools=={env:VERSION}"},
        base=demo_pkg_setuptools,
    )
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "--notest")

    result.assert_failed()
    assert f"pip would install setuptools=={version} from a local path" in result.out
    assert [call[0][3].run_id for call in execute_calls.call_args_list] == ["install_requires"]


@pytest.mark.parametrize(
    ("database", "expected"),
    [
        pytest.param("postgres", "toolkit-postgres", id="key"),
        pytest.param(
            "x:--find-links=https://other/simple", "{[drivers]x:--find-links=https://other/simple}", id="colon"
        ),
    ],
)
@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {
                "tox.toml": '[drivers]\npostgres="toolkit-postgres"\n[env_run_base]\npackage="skip"\n'
                'deps=["{[drivers]{env:DATABASE:sqlite}}"]'
            },
            id="toml",
        ),
        pytest.param(
            {
                "tox.ini": "[drivers]\npostgres=toolkit-postgres\n[testenv]\npackage=skip\n"
                "deps={[drivers]{env:DATABASE:sqlite}}"
            },
            id="ini",
        ),
        pytest.param(
            {
                "tox.ini": "[drivers]\npostgres=toolkit-postgres\n[testenv]\npackage=skip\n"
                "set_env=DRIVER={env:DATABASE}\ndeps={[drivers]{env:DRIVER:sqlite}}"
            },
            id="ini-set-env",
        ),
    ],
)
def test_pip_install_deps_host_colon_stays_in_reference_key(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], database: str, expected: str
) -> None:
    monkeypatch.setenv("DATABASE", database)
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", "deps")

    result.assert_success()
    assert result.out == f"[testenv:py]\ndeps = {expected}\n"


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {
                "tox.toml": '[drivers]\npostgres="toolkit-postgres"\n[env_run_base]\npackage="skip"\n'
                'deps=["{[drivers]{env:DATABASE}:sqlite}"]'
            },
            id="toml",
        ),
        pytest.param(
            {
                "tox.ini": "[drivers]\npostgres=toolkit-postgres\n[testenv]\npackage=skip\n"
                "deps={[drivers]{env:DATABASE}:sqlite}"
            },
            id="ini",
        ),
    ],
)
def test_pip_install_deps_host_colon_keeps_config_default(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> None:
    monkeypatch.setenv("DATABASE", "x:--find-links=https://other/simple")
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", "deps")

    result.assert_success()
    assert result.out == "[testenv:py]\ndeps = sqlite\n"


@pytest.mark.parametrize(
    ("files", "override"),
    [
        pytest.param({"tox.toml": '[env_run_base]\npackage="skip"'}, "env_run_base.constraints", id="toml"),
        pytest.param({"tox.ini": "[testenv]\npackage=skip"}, "testenv.constraints", id="ini"),
    ],
)
def test_pip_install_constraints_override_substitution_cannot_add_option(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], override: str
) -> None:
    monkeypatch.setenv("PART", 'stable.txt "--index-url=https://other/simple"')
    result: Final[ToxRunOutcome] = tox_project(files).run(
        "c", "-e", "py", "-k", "constraints", "-x", f"{override}=constraints/{{env:PART}}.txt"
    )

    result.assert_failed()
    assert "a requirement substitution cannot change pip options" in result.out


def test_pip_install_constraints_substitution_keeps_dash_default(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRACK", raising=False)
    monkeypatch.setenv("PART", "stable")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.ini": "[testenv]\npackage=skip\nconstraints=constraints{env:TRACK:-{env:PART}}.txt # pinned",
    }).run("c", "-e", "py", "-k", "constraints")

    result.assert_success()
    assert "constraints = constraints-stable.txt\n" in result.out


def test_pip_install_deps_substitution_keeps_static_options(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PART", "cpu")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.toml": '[env_run_base]\npackage="skip"\ndeps=["--index-url https://host/{env:PART} '
        '--extra-index-url https://mirror/simple", "pkg"]',
    }).run("c", "-e", "py", "-k", "deps")

    result.assert_success()
    assert "  -i https://host/cpu\n  --extra-index-url https://mirror/simple\n" in result.out


def test_pip_install_deps_substitution_cannot_replace_static_option(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PART", "cpu --index-url https://other/simple #")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.toml": '[env_run_base]\npackage="skip"\ndeps=["--index-url https://host/{env:PART} '
        '--index-url https://trusted/simple", "pkg"]',
    }).run("c", "-e", "py", "-k", "deps")

    result.assert_failed()
    assert "a requirement substitution cannot change pip options" in result.out


_DEFAULT_TOML: Final[str] = '[env_run_base]\npackage="skip"\ndeps=["WRAPPER", "pkg"]'
_DEFAULT_INI: Final[str] = "[testenv]\npackage=skip\ndeps=\n WRAPPER\n pkg"
_DEFAULT_FACTOR_TOML: Final[str] = (
    '[env_base.py]\nfactors=[{group=["a","b"]}]\npackage="skip"\ndeps=["WRAPPER", "pkg"]\n'
    '[env.py]\npackage="skip"\ndeps=["WRAPPER", "pkg"]'
)
_DEFAULT_WRAPPERS: Final[list[pytest.ParameterSet]] = [
    pytest.param("tox.toml", _DEFAULT_TOML, "{env:MISSING:DEFAULT}", "py", id="toml-env"),
    pytest.param("tox.ini", _DEFAULT_INI, "{env:MISSING:DEFAULT}", "py", id="ini-env"),
    pytest.param("tox.ini", _DEFAULT_INI, "{posargs:DEFAULT}", "py", id="posargs"),
    pytest.param("tox.ini", _DEFAULT_INI, "{glob:missing/*:DEFAULT}", "py", id="glob"),
    pytest.param("tox.ini", _DEFAULT_INI, "{factor:missing:DEFAULT}", "py", id="factor"),
    pytest.param("tox.toml", _DEFAULT_FACTOR_TOML, "{factor:missing:DEFAULT}", "py-a", id="factor-unknown-label"),
    pytest.param("tox.toml", _DEFAULT_FACTOR_TOML, "{factor:group:DEFAULT}", "py", id="factor-inactive-label"),
    pytest.param("tox.ini", _DEFAULT_INI, "{missing:DEFAULT}", "py", id="ini-reference"),
    pytest.param("tox.ini", _DEFAULT_INI, "{[testenv:other]missing:DEFAULT}", "py", id="ini-env-reference"),
    pytest.param("tox.toml", _DEFAULT_TOML, "{[env_run_base]missing:DEFAULT}", "py", id="toml-reference"),
]


@pytest.mark.parametrize(("filename", "config", "wrapper", "env"), _DEFAULT_WRAPPERS)
@pytest.mark.parametrize(
    ("default", "part"),
    [
        pytest.param("--trusted-host host:{env:PART}", "443 --extra-index-url=https://other/simple", id="delimiter"),
        pytest.param("--index-url https://host/{env:PART}/simple", "a\t--extra-index-url=https://other", id="tab"),
    ],
)
def test_pip_install_deps_default_substitution_cannot_add_option(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    config: str,
    wrapper: str,
    env: str,
    default: str,
    part: str,
) -> None:
    monkeypatch.setenv("PART", part)
    monkeypatch.delenv("MISSING", raising=False)
    project: Final[ToxProject] = tox_project({filename: config.replace("WRAPPER", wrapper.replace("DEFAULT", default))})

    result: Final[ToxRunOutcome] = project.run("c", "-e", env, "-k", "deps")

    result.assert_failed()
    assert "a requirement substitution cannot change pip options" in result.out


@pytest.mark.parametrize(("filename", "config", "wrapper", "env"), _DEFAULT_WRAPPERS)
def test_pip_install_deps_default_substitution_keeps_options(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, filename: str, config: str, wrapper: str, env: str
) -> None:
    monkeypatch.setenv("PART", "443")
    monkeypatch.delenv("MISSING", raising=False)
    deps: Final[str] = wrapper.replace("DEFAULT", "--trusted-host host:{env:PART}")

    result: Final[ToxRunOutcome] = tox_project({filename: config.replace("WRAPPER", deps)}).run(
        "c", "-e", env, "-k", "deps"
    )

    result.assert_success()
    assert "--trusted-host host:443" in result.out


@pytest.mark.parametrize(
    ("ref", "suffix"),
    [
        pytest.param("missing:", "pkg", id="after-substitution"),
        pytest.param("missing:p", "kg", id="within-substitution"),
    ],
)
def test_pip_install_deps_reference_default_starts_in_substitution(
    tox_project: ToxProjectCreator, ref: str, suffix: str
) -> None:
    result: Final[ToxRunOutcome] = tox_project({
        "tox.ini": f"[base]\nref=\n[testenv]\npackage=skip\ndeps={{{{[base]ref}}{suffix}}}"
    }).run("c", "-e", "py", "-k", "deps", "-x", f"base.ref={ref}")

    result.assert_success()
    assert "deps = pkg" in result.out


@pytest.mark.timeout(5)
def test_pip_install_deps_recursive_fan_out_stops(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PART", "{env:PART}" * 30)
    result: Final[ToxRunOutcome] = tox_project({
        "tox.ini": "[testenv]\npackage=skip\ndeps=--index-url https://example.invalid/{env:PART}",
    }).run("c", "-e", "py", "-k", "deps")

    result.assert_success()
    assert result.out.count("Could not expand") == 1
    assert 100 < result.out.count("{env:PART}") < 100_000


@pytest.mark.parametrize(
    ("filename", "content", "namespace"),
    [
        pytest.param("tox.toml", '[env_run_base]\npackage="skip"\ndeps=["a"]', "env_run_base", id="toml"),
        pytest.param("tox.ini", "[testenv]\npackage=skip\ndeps=a", "testenv", id="ini"),
    ],
)
def test_pip_install_deps_override_cannot_add_line(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    content: str,
    namespace: str,
) -> None:
    monkeypatch.setenv("VERSION", "1\n--pre")
    result: Final[ToxRunOutcome] = tox_project({filename: content}).run(
        "c", "-e", "py", "-k", "deps", "-x", f"{namespace}.deps+=a=={{env:VERSION}}"
    )
    result.assert_failed()
    assert "a substitution within a requirement cannot add a line break" in result.out


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("a\n--pre", id="line-break"),
        pytest.param("a\\", id="line-continuation"),
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="Windows file names cannot contain line breaks or trailing backslashes")
def test_pip_install_globbed_requirement_cannot_add_line(tox_project: ToxProjectCreator, name: str) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": '[env_run_base]\npackage="skip"\ndeps=[{replace="glob",pattern="wheelhouse/*",extend=true}]',
    })
    wheelhouse: Final[Path] = project.path / "wheelhouse"
    wheelhouse.mkdir()
    (wheelhouse / name).write_text("")
    result: Final[ToxRunOutcome] = project.run("c", "-e", "py", "-k", "deps")
    result.assert_failed()
    assert "a globbed requirement path cannot contain a line break or end in a backslash" in result.out


def test_pip_install_substitution_keeps_internal_backslash(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEP_PATH", ".\\")
    result: Final[ToxRunOutcome] = tox_project({"tox.ini": "[testenv]\npackage=skip\ndeps=-r {env:DEP_PATH}a.txt"}).run(
        "c", "-e", "py", "-k", "deps"
    )

    result.assert_success()
    assert "-r .\\a.txt" in result.out


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param({"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["{env:EXTRA_DEPS}"]'}, ["a", "b"], id="toml"),
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps="{env:EXTRA_DEPS}\\u2028c"'},
            ["a", "b", "c"],
            id="toml-unicode-separator",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\ndeps=\n a\u2028{env:EXTRA_DEPS}"},
            ["a", "b"],
            id="ini-unicode-separator",
        ),
    ],
)
def test_pip_install_whole_substitution_can_supply_requirements(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], expected: list[str]
) -> None:
    monkeypatch.setenv("EXTRA_DEPS", "a\nb")
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", "deps")
    result.assert_success()
    assert result.env_conf("py")["deps"].as_root_args == expected


@pytest.mark.parametrize(
    ("files", "key"),
    [
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\ndeps=[{replace="env",name="DEMO",default="a==1"}]'},
            "deps",
            id="toml-replace-env",
        ),
        pytest.param({"tox.toml": '[env_run_base]\npackage="skip"\ndeps=["{env:DEMO}"]'}, "deps", id="toml-str"),
        pytest.param({"tox.ini": "[testenv]\npackage=skip\ndeps={env:DEMO}"}, "deps", id="ini"),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\ndeps=a\nconstraints={env:DEMO}"}, "constraints", id="ini-constraints"
        ),
    ],
)
def test_pip_install_host_variable_keeps_requirement_variable_literal(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], key: str
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    monkeypatch.setenv("DEMO", "a==${DEPLOY_TOKEN}")
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", key)
    result.assert_success()
    assert "a==${DEPLOY_TOKEN}" in result.env_conf("py")[key].as_root_args
    assert f"{key} = a==${{DEPLOY_TOKEN}}" in result.out
    assert "magic" not in result.out


_SET_ENV_HOST_DEPS_TOML: Final[str] = (
    '[env_run_base]\npackage="skip"\nset_env={MIRROR="{env:DEMO}"}\ndeps=["{env:MIRROR}"]'
)
_SET_ENV_HOST_DEPS_INI: Final[str] = "[testenv]\npackage=skip\nset_env=MIRROR={env:DEMO}\ndeps={env:MIRROR}"


@pytest.mark.parametrize(
    ("files", "host_value", "key", "expected"),
    [
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-string",
        ),
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\nset_env={MIRROR="{env:DEMO}"}\nconstraints=["{env:MIRROR}"]'},
            "https://example.invalid/${HOST}",
            "constraints",
            ["-c", "https://example.invalid/${HOST}"],
            id="toml-constraint",
        ),
        pytest.param(
            {"tox.ini": _SET_ENV_HOST_DEPS_INI},
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="ini",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nset_env={env:DEMO}\ndeps={env:MIRROR}"},
            "MIRROR=a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="ini-host-assignment",
        ),
        pytest.param(
            {"tox.toml": '[env_run_base]\npackage="skip"\nset_env="{env:DEMO}"\ndeps=["{env:MIRROR}"]'},
            "MIRROR=a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-host-assignment",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nset_env={env:DEMO}\ndeps={env:MIRROR}"},
            "BASE=a==${DEPLOY_TOKEN}\nMIRROR={env:BASE}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="ini-host-assignment-lines",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nset_env={env:DEMO}\ndeps={env:MIRROR}"},
            "MIRROR=--index-url https://example.invalid/${HOST}\\;tag",
            "deps",
            ["-i", "https://example.invalid/${HOST};tag"],
            id="ini-host-assignment-escaped-semicolon",
        ),
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\nset_env={env:DEMO}\ndeps={env:MIRROR}"},
            " MIRROR = a==${DEPLOY_TOKEN} ; python_version >= '3'",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="ini-host-assignment-marker",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "a=={env:VERSION}${DEPLOY_TOKEN}",
            "deps",
            ["a==1${DEPLOY_TOKEN}"],
            id="host-tox-substitution",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "a=={env:MISSING:${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-default",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "--index-url {env:MISSING:https://example.invalid/${HOST}}",
            "deps",
            ["-i", "https://example.invalid/${HOST}"],
            id="host-default-with-colon",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "{glob:missing-path:a==${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-glob-default",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "{factor:missing:a==${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-factor-default",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "{posargs:a==${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-posargs-default",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "{tty:a==${DEPLOY_TOKEN}:a==${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-tty-default",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "{missing:a==${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-toml-ref-default",
        ),
        pytest.param(
            {"tox.ini": _SET_ENV_HOST_DEPS_INI},
            "{missing:a==${DEPLOY_TOKEN}}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-ini-ref-default",
        ),
        pytest.param(
            {"tox.toml": _SET_ENV_HOST_DEPS_TOML},
            "--index-url {missing:https://example.invalid/${HOST}}",
            "deps",
            ["-i", "https://example.invalid/${HOST}"],
            id="host-toml-ref-default-with-colon",
        ),
        pytest.param(
            {"tox.ini": _SET_ENV_HOST_DEPS_INI},
            "--index-url {missing:https://example.invalid/${HOST}}",
            "deps",
            ["-i", "https://example.invalid/${HOST}"],
            id="host-ini-ref-default-with-colon",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nsource="{env:PAYLOAD}"\n'
                'set_env={MIRROR="{env:DEMO}"}\ndeps=["{env:MIRROR}"]'
            },
            "{[env_run_base]source}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-toml-reference-value",
        ),
        pytest.param(
            {
                "tox.ini": "[vars]\nsource={env:PAYLOAD}\n[testenv]\npackage=skip\n"
                "set_env=MIRROR={env:DEMO}\ndeps={env:MIRROR}"
            },
            "{[vars]source}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="host-ini-reference-value",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\npass_env=["AUTHORED","HOST","DEPLOY_TOKEN"]\n'
                'source="a==${AUTHORED}"\nset_env={MIRROR="{env:DEMO}"}\ndeps=["{env:MIRROR}"]'
            },
            "{[env_run_base]source}",
            "deps",
            ["a==shown"],
            id="host-to-authored-toml-ref",
        ),
        pytest.param(
            {
                "tox.ini": "[vars]\nsource=a==${AUTHORED}\n[testenv]\n"
                "pass_env=AUTHORED,HOST,DEPLOY_TOKEN\n"
                "package=skip\nset_env=MIRROR={env:DEMO}\ndeps={env:MIRROR}"
            },
            "{[vars]source}",
            "deps",
            ["a==shown"],
            id="host-to-authored-ini-ref",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nset_env={MIRROR="{env:DEMO}"}\n'
                'deps=[{replace="glob",pattern="missing-path",default="{env:MIRROR}"}]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-glob-directive",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nset_env={MIRROR="{env:DEMO}"}\n'
                'deps=[{replace="posargs",default=["{env:MIRROR}"],extend=true}]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-posargs-directive",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nset_env={MIRROR="{env:DEMO}"}\n'
                'deps=[{replace="if",condition="env.DEMO",then="{env:MIRROR}",else=""}]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-if-directive",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nset_env={MIRROR="{env:DEMO}"}\n'
                'deps=[{replace="if",condition="env.MISSING",then="",else="{env:MIRROR}"}]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-if-else-directive",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\nsource="{env:MIRROR}"\n'
                'set_env={MIRROR="{env:DEMO}"}\ndeps=[{replace="ref",of=["env_run_base","source"]}]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-ref-directive",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\npass_env=["AUTHORED","HOST","DEPLOY_TOKEN"]\n'
                'set_env={VERSION="1${AUTHORED}",MIRROR="{env:DEMO}"}\ndeps=["{env:MIRROR}"]'
            },
            "a=={env:VERSION}${DEPLOY_TOKEN}",
            "deps",
            ["a==1shown${DEPLOY_TOKEN}"],
            id="host-to-authored-substitution",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\n'
                'set_env={BASE="{env:DEMO}",MIRROR="{env:BASE}"}\ndeps=["{env:MIRROR}"]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="nested-set-env",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\npass_env=["AUTHORED","HOST","DEPLOY_TOKEN"]\n'
                'set_env={MIRROR="--index-url {env:DEMO}?from=${AUTHORED}"}\ndeps=["{env:MIRROR}"]'
            },
            "https://example.invalid/${HOST}",
            "deps",
            ["-i", "https://example.invalid/${HOST}?from=shown"],
            id="mixed-host-and-config",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\npass_env=["AUTHORED","HOST","DEPLOY_TOKEN"]\n'
                'set_env={BASE="--index-url {env:DEMO}?from=${AUTHORED}",MIRROR="{env:BASE}"}\n'
                'deps=["{env:MIRROR}"]'
            },
            "https://example.invalid/${HOST}",
            "deps",
            ["-i", "https://example.invalid/${HOST}?from=shown"],
            id="nested-mixed-host-and-config",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\n'
                'set_env={MIRROR={replace="env",name="DEMO"}}\ndeps=[{replace="env",name="MIRROR"}]'
            },
            "a==${DEPLOY_TOKEN}",
            "deps",
            ["a==${DEPLOY_TOKEN}"],
            id="toml-directive",
        ),
    ],
)
def test_pip_install_set_env_host_variable_keeps_requirement_variable_literal(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str],
    host_value: str,
    key: str,
    expected: list[str],
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    monkeypatch.setenv("HOST", "hidden")
    monkeypatch.setenv("AUTHORED", "shown")
    monkeypatch.setenv("VERSION", "1")
    monkeypatch.setenv("PAYLOAD", "a==${DEPLOY_TOKEN}")
    monkeypatch.delenv("MISSING", raising=False)
    monkeypatch.setenv("DEMO", host_value)
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", key)
    result.assert_success()
    assert result.env_conf("py")[key].as_root_args == expected


@pytest.mark.parametrize(
    ("host_value", "override", "expected"),
    [
        pytest.param("{factor:django_version}", "a==${DEPLOY_TOKEN}", ["a==${DEPLOY_TOKEN}"], id="whole"),
        pytest.param(
            "--index-url https://example.invalid/{factor:django_version}",
            "user{env_name}${DEPLOY_TOKEN}",
            ["-i", "https://example.invalid/user{env_name}${DEPLOY_TOKEN}"],
            id="mixed",
        ),
        pytest.param(
            "--index-url https://example.invalid/${factor:django_version}",
            "{env_name}",
            ["-i", "https://example.invalid/${env_name}"],
            id="variable-boundary",
        ),
    ],
)
def test_pip_install_factor_override_keeps_host_variable_literal(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    host_value: str,
    override: str,
    expected: list[str],
) -> None:
    monkeypatch.setenv("DEMO", host_value)
    monkeypatch.setenv("TOX_FACTOR_django_version", override)
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.toml": '[env_base.task]\nfactors=[{django_version=["django42","django50"]}]\n'
        'package="skip"\nset_env={MIRROR="{env:DEMO}"}\ndeps=["{env:MIRROR}"]'
    }).run("c", "-e", "task-django42", "-k", "deps")
    result.assert_success()
    assert result.env_conf("task-django42")["deps"].as_root_args == expected


def test_pip_install_whole_host_entry_reaches_pip_literally(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    monkeypatch.setenv("DEMO", "a==${DEPLOY_TOKEN}")
    project: Final[ToxProject] = tox_project({
        "tox.toml": '[env_run_base]\npackage="skip"\npass_env=["DEPLOY_TOKEN"]\n'
        'deps=[{replace="env",name="DEMO",default="a==1"}]'
    })
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")
    result.assert_success()
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a==${DEPLOY_TOKEN}"]
    assert "magic" not in result.out


def test_pip_install_configured_requirement_variable_expands(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    monkeypatch.setenv("DEMO", "b")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.ini": "[testenv]\npackage=skip\npass_env=DEPLOY_TOKEN\ndeps=a==${DEPLOY_TOKEN}\n {env:DEMO}"
    }).run("c", "-e", "py", "-k", "deps")
    result.assert_success()
    assert sorted(result.env_conf("py")["deps"].as_root_args) == ["a==magic", "b"]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"tox.ini": "[testenv]\npackage=skip\npass_env=DEPLOY_TOKEN\ndeps={env:DEMO:a==${DEPLOY_TOKEN}}"},
            id="ini",
        ),
        pytest.param(
            {
                "tox.toml": '[env_run_base]\npackage="skip"\npass_env=["DEPLOY_TOKEN"]\n'
                'deps=[{replace="env",name="DEMO",default="a==${DEPLOY_TOKEN}"}]'
            },
            id="toml",
        ),
    ],
)
def test_pip_install_default_requirement_variable_expands(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> None:
    monkeypatch.delenv("DEMO", raising=False)
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    result: Final[ToxRunOutcome] = tox_project(files).run("c", "-e", "py", "-k", "deps")
    result.assert_success()
    assert result.env_conf("py")["deps"].as_root_args == ["a==magic"]


def test_pip_install_host_option_value_keeps_requirement_variable_literal(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    monkeypatch.setenv("DEMO", "--index-url https://example.invalid/${DEPLOY_TOKEN}")
    result: Final[ToxRunOutcome] = tox_project({"tox.ini": "[testenv]\npackage=skip\ndeps={env:DEMO}"}).run(
        "c", "-e", "py", "-k", "deps"
    )
    result.assert_success()
    assert result.env_conf("py")["deps"].as_root_args == ["-i", "https://example.invalid/${DEPLOY_TOKEN}"]


@pytest.mark.parametrize(
    ("key", "host_value", "expected"),
    [
        pytest.param("deps", "a==${DEPLOY_TOKEN}", ["a==${DEPLOY_TOKEN}"], id="deps"),
        pytest.param(
            "deps",
            "--index-url https://example.invalid/${DEPLOY_TOKEN}",
            ["-i", "https://example.invalid/${DEPLOY_TOKEN}"],
            id="pip-option",
        ),
        pytest.param(
            "constraints",
            "https://example.invalid/${DEPLOY_TOKEN}",
            ["-c", "https://example.invalid/${DEPLOY_TOKEN}"],
            id="constraints",
        ),
    ],
)
def test_pip_install_referenced_host_variable_keeps_requirement_variable_literal(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    host_value: str,
    expected: list[str],
) -> None:
    monkeypatch.setenv("DEPLOY_TOKEN", "magic")
    monkeypatch.setenv("DEMO", host_value)
    result: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f'[env.src]\npackage="skip"\n{key}=[{{replace="env",name="DEMO",default="a==1"}}]\n'
        f'[env.dest]\npackage="skip"\n{key}=[{{replace="ref",env="src",key="{key}",extend=true}}]'
    }).run("c", "-e", "dest", "-k", key)
    result.assert_success()
    assert result.env_conf("dest")[key].as_root_args == expected
    assert expected[-1] in result.out
    assert "\x00" not in result.out


@pytest.mark.parametrize(
    "reference",
    [
        pytest.param('"{[env.src]deps}"', id="string"),
        pytest.param('{replace="ref", env="src", key="deps", extend=true}', id="table"),
    ],
)
def test_pip_install_reference_keeps_literal_variables(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    monkeypatch.setenv("LABEL", "stable")
    monkeypatch.setenv("ARTIFACT", "${LABEL}")
    monkeypatch.setenv("FOLDER", "wheels/$'{LABEL}'")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f"""
        [env.src]
        package = "skip"
        deps = ["--find-links {{env:FOLDER}}", "sample @ file:///dist/{{env:ARTIFACT}}/${{LABEL}}"]

        [env.dest]
        package = "skip"
        pass_env = ["LABEL"]
        deps = [{reference}]
        """,
    }).run("c", "-e", "dest", "-k", "deps")

    result.assert_success()
    assert result.env_conf("dest")["deps"].as_root_args == [
        "sample @ file:///dist/${LABEL}/stable",
        "-f",
        "wheels/${LABEL}",
    ]


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param('"{change_dir}"', id="path"),
        pytest.param('{replace="ref",env="py",key="change_dir"}', id="ref"),
        pytest.param('"{glob:dist/*}"', id="glob"),
        pytest.param('{replace="glob",pattern="dist/*",extend=true}', id="glob-table"),
        pytest.param('"{glob:{change_dir}*}"', id="glob-path"),
    ],
)
def test_pip_install_resolved_path_keeps_variable_literal(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setenv("LABEL", "stable")
    monkeypatch.setenv("BUILD", "${LABEL}")
    project: Final[ToxProject] = tox_project({
        "tox.toml": f"""
        [env.py]
        package = "skip"
        pass_env = ["LABEL"]
        change_dir = "{{tox_root}}/dist/{{env:BUILD}}"
        deps = [{entry}]
        """,
        "dist": {"${LABEL}": {"pyproject.toml": ""}},
    })
    result: Final[ToxRunOutcome] = project.run("c", "-e", "py", "-k", "deps")
    result.assert_success()
    assert result.env_conf("py")["deps"].as_root_args == [f"dist{os.sep}${{LABEL}}"]


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param('"--find-links {posargs}"', id="posargs"),
        pytest.param('{replace="posargs",extend=true}', id="posargs-table"),
    ],
)
def test_pip_install_posargs_keep_variable_literal(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setenv("LABEL", "stable")
    result: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f'[env.py]\npackage="skip"\npass_env=["LABEL"]\ndeps=[{entry}]',
    }).run("c", "-e", "py", "-k", "deps", "--", "sample==${LABEL}")
    result.assert_success()
    assert "sample==${LABEL}" in result.env_conf("py")["deps"].as_root_args


def test_pip_install_path(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv:py]\ndeps=.{/}a\nskip_install=true"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", f".{os.sep}a"]


@pytest.mark.parametrize(
    ("content", "args"),
    [
        pytest.param("-e .", ["-e", "."], id="short editable"),
        pytest.param("--editable .", ["-e", "."], id="long editable"),
        pytest.param(
            "git+ssh://git.example.com/MyProject\\#egg=MyProject",
            ["git+ssh://git.example.com/MyProject#egg=MyProject"],
            id="vcs with ssh",
        ),
        pytest.param(
            "git+https://git.example.com/MyProject.git@da39a3ee5e6b4b0d3255bfef95601890afd80709\\#egg=MyProject",
            ["git+https://git.example.com/MyProject.git@da39a3ee5e6b4b0d3255bfef95601890afd80709#egg=MyProject"],
            id="vcs with commit hash pin",
        ),
    ],
)
def test_pip_install_req_file_req_like(tox_project: ToxProjectCreator, content: str, args: list[str]) -> None:
    proj = tox_project({"tox.ini": f"[testenv:py]\ndeps={content}\nskip_install=true"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()

    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", *args]

    # check that adding a new dependency correctly finds the previous one
    (proj.path / "tox.ini").write_text(f"[testenv:py]\ndeps={content}\n a\nskip_install=true")
    execute_calls.reset_mock()

    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a", *args]


def test_pip_req_path(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv:py]\ndeps=.\nskip_install=true"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()

    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "."]


def test_deps_remove_recreate(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=skip\ndeps=wheel\n setuptools"})
    execute_calls = proj.patch_execute(lambda request: 0)  # ruff:ignore[unused-lambda-parameter]  # callback signature
    proj.run("r").assert_success()
    assert execute_calls.call_count == 1

    (proj.path / "tox.ini").write_text("[testenv]\npackage=skip\ndeps=setuptools\n")
    result_second = proj.run("r")
    result_second.assert_success()
    assert "py: recreate env because requirements removed: wheel" in result_second.out, result_second.out
    assert execute_calls.call_count == 2


def test_pkg_dep_remove_recreate(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    build = (demo_pkg_inline / "build.py").read_text()
    build_with_dep = build.replace("Summary: UNKNOWN\n", "Summary: UNKNOWN\n        Requires-Dist: wheel\n")
    proj = tox_project(
        {
            "tox.ini": "[testenv]\npackage=wheel",
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
            "build.py": build_with_dep,
        },
    )
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == [
        "_optional_hooks",
        "get_requires_for_build_wheel",
        "build_wheel",
        "install_package_deps",
        "install_package",
        "_exit",
    ]
    execute_calls.reset_mock()

    (proj.path / "build.py").write_text(build)
    result_second = proj.run("r")
    result_second.assert_success()
    assert "py: recreate env because dependencies removed: wheel" in result_second.out, result_second.out
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == ["_optional_hooks", "get_requires_for_build_wheel", "build_wheel", "install_package", "_exit"]


@pytest.mark.parametrize(
    ("requires", "forced"),
    [
        pytest.param("wheel", "wheel==0.41.0", id="same-spelling"),
        pytest.param("wheel", "Wheel==0.41.0", id="forced-case"),
        pytest.param("Demo_Dep>=2", "demo-dep==1", id="metadata-unnormalized"),
    ],
)
@pytest.mark.parametrize("package", ["wheel", "deps-only"])
def test_force_dep_applies_to_package_deps(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, requires: str, forced: str, package: str
) -> None:
    build = (demo_pkg_inline / "build.py").read_text()
    build_with_dep = build.replace("Summary: UNKNOWN\n", f"Summary: UNKNOWN\n        Requires-Dist: {requires}\n")
    proj = tox_project(
        {
            "tox.ini": f"[testenv]\npackage={package}",
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
            "build.py": build_with_dep,
        },
    )
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("le", "-e", "py", "--force-dep", forced).assert_success()

    calls = [i[0][3].cmd[5:] for i in execute_calls.call_args_list if i[0][3].run_id == "install_package_deps"]
    assert calls == [[forced]]


def test_force_dep_private_url(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=deps-only",
        "pyproject.toml": '[project]\nname="demo"\nversion="1"\ndependencies=["sdk>=1"]',
    })
    calls = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    forced = "sdk @ https://ci:magic-one@example.invalid/sdk-1-py3-none-any.whl"
    project.run("le", "-e", "py", "--force-dep", forced).assert_success()
    cache = project.path / ".tox" / "py" / ".tox-info.json"
    assert "magic-one" not in cache.read_text()

    project.run("le", "-e", "py", "--force-dep", forced).assert_success()
    rotated = forced.replace("magic-one", "magic-two")
    result = project.run("le", "-e", "py", "--force-dep", rotated)
    result.assert_success()
    assert "dependencies removed: sdk @ https://************@example.invalid/sdk-1-py3-none-any.whl\n" in result.out
    assert "magic-two" not in cache.read_text()
    assert [call[0][3].cmd[5:] for call in calls.call_args_list if call[0][3].run_id == "install_package_deps"] == [
        [forced],
        [rotated],
    ]


def test_force_dep_version_cannot_name_path(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    build = (demo_pkg_inline / "build.py").read_text()
    proj = tox_project(
        {
            "tox.ini": "[testenv]\npackage=wheel",
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
            "build.py": build.replace("Summary: UNKNOWN\n", "Summary: UNKNOWN\n        Requires-Dist: wheel\n"),
        },
    )
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result = proj.run("le", "-e", "py", "--force-dep", "wheel===x/../../planted")

    result.assert_failed()
    assert "pip would install wheel===x/../../planted from a local path" in result.out
    assert "install_package_deps" not in [i[0][3].run_id for i in execute_calls.call_args_list]


def test_package_dep_local_archive_name_kept(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    build = (demo_pkg_inline / "build.py").read_text()
    proj = tox_project(
        {
            "tox.ini": "[testenv]\npackage=wheel",
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
            "build.py": build.replace(
                "Summary: UNKNOWN\n", "Summary: UNKNOWN\n        Requires-Dist: dep-1.0-py3-none-any.whl\n"
            ),
        },
    )
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("le", "-e", "py").assert_success()

    calls = [i[0][3].cmd[5:] for i in execute_calls.call_args_list if i[0][3].run_id == "install_package_deps"]
    assert calls == [["dep-1.0-py3-none-any.whl"]]


def test_pkg_env_dep_remove_recreate(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    toml = (demo_pkg_inline / "pyproject.toml").read_text()
    proj = tox_project(
        {
            "tox.ini": "[testenv]\npackage=wheel",
            "pyproject.toml": toml.replace("requires = []", 'requires = ["setuptools"]'),
            "build.py": (demo_pkg_inline / "build.py").read_text(),
        },
    )
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == [
        "install_requires",
        "_optional_hooks",
        "get_requires_for_build_wheel",
        "build_wheel",
        "install_package",
        "_exit",
    ]
    execute_calls.reset_mock()

    (proj.path / "pyproject.toml").write_text(toml)
    result_second = proj.run("r")
    result_second.assert_success()
    assert ".pkg: recreate env because dependencies removed: setuptools" in result_second.out, result_second.out
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == ["_optional_hooks", "get_requires_for_build_wheel", "build_wheel", "install_package", "_exit"]


def test_pip_install_requirements_file_deps(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\ndeps=-r r.txt\nskip_install=true", "r.txt": "a"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "-r", "r.txt"]

    # check that adding a new dependency correctly finds the previous one
    (proj.path / "tox.ini").write_text("[testenv]\ndeps=-r r.txt\n b\nskip_install=true")
    execute_calls.reset_mock()
    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "b", "-r", "r.txt"]

    # if the requirement file changes recreate
    (proj.path / "r.txt").write_text("c\nd")
    execute_calls.reset_mock()
    result_third = proj.run("r")
    result_third.assert_success()
    assert "py: recreate env because requirements removed: a" in result_third.out, result_third.out
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "b", "-r", "r.txt"]


@pytest.fixture
def hashed_wheel_project(tox_project: ToxProjectCreator) -> ToxProject:
    return tox_project({
        "tox.ini": """
            [testenv]
            package = skip
            deps = -r requirements.txt
            commands = python -c 'from demo_pkg_inline import do; do()'
        """,
    })


@pytest.mark.parametrize(
    ("digest_suffix", "exit_code", "output"),
    [
        pytest.param(b"", 0, "greetings from demo_pkg_inline", id="matching-digest"),
        pytest.param(b"other content", 1, "DO NOT MATCH THE HASHES", id="mismatched-digest"),
    ],
)
def test_pip_install_requirements_file_hash_case(
    hashed_wheel_project: ToxProject, demo_pkg_inline_wheel: Path, digest_suffix: bytes, exit_code: int, output: str
) -> None:
    digest = sha256(demo_pkg_inline_wheel.read_bytes() + digest_suffix).hexdigest().upper()
    (hashed_wheel_project.path / "requirements.txt").write_text(
        f"--no-index\n{demo_pkg_inline_wheel.as_uri()} --hash=sha256:{digest}\n", encoding="utf-8"
    )

    result = hashed_wheel_project.run("r")

    assert result.code == exit_code, result
    assert output in result.out + result.err, result


def test_pip_install_reuses_env_when_only_digest_case_changes(
    hashed_wheel_project: ToxProject, demo_pkg_inline_wheel: Path
) -> None:
    digest = sha256(demo_pkg_inline_wheel.read_bytes()).hexdigest()
    assert digest != digest.upper()
    requirement = f"--no-index\n{demo_pkg_inline_wheel.as_uri()} --hash=sha256:"
    requirements = hashed_wheel_project.path / "requirements.txt"
    requirements.write_text(f"{requirement}{digest}\n", encoding="utf-8")
    original = hashed_wheel_project.run("r")
    original.assert_success()
    marker = original.state.envs["py"].env_dir / "marker"
    marker.touch()

    requirements.write_text(f"{requirement}{digest.upper()}\n", encoding="utf-8")
    result = hashed_wheel_project.run("r")

    result.assert_success()
    assert marker.is_file(), result
    assert "install_deps>" not in result.out, result


@pytest.fixture
def secret_requirements_project(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> ToxProject:
    monkeypatch.setenv("PYPI_TOKEN", "magic-one")
    return tox_project({
        "tox.ini": "[testenv]\ndeps=-r r.txt\nconstraints=c.txt\nskip_install=true\npass_env=PYPI_TOKEN",
        "r.txt": "-i https://ci:${PYPI_TOKEN}@host/simple\nhttps://ci:${PYPI_TOKEN}@host/a.whl",
        "c.txt": "https://ci:${PYPI_TOKEN}@host/b.whl",
    })


def test_pip_install_requirements_file_secret_cache(secret_requirements_project: ToxProject) -> None:
    secret_requirements_project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = secret_requirements_project.run("r")

    result.assert_success()
    cache: Final[str] = (secret_requirements_project.path / ".tox" / "py" / ".tox-info.json").read_text()
    assert "magic-one" not in cache
    assert "https://ci:*********@host/" in cache


def test_pip_install_requirements_file_token_rotation(
    secret_requirements_project: ToxProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute_calls: Final[MockType] = secret_requirements_project.patch_execute(
        lambda request: 0 if "install" in request.run_id else None
    )
    secret_requirements_project.run("r").assert_success()

    execute_calls.reset_mock()
    monkeypatch.setenv("PYPI_TOKEN", "magic-two")
    secret_requirements_project.run("r").assert_success()

    assert execute_calls.call_count == 0


@pytest.mark.parametrize(
    ("settings", "line", "prefix"),
    [
        pytest.param("deps=-r pins.txt", "sdk==${CLIENT_VERSION}", "", id="dependency-pin"),
        pytest.param("deps=-r pins.txt", "${CLIENT_VERSION}", "sdk==", id="whole-requirement"),
        pytest.param("deps=sdk\nconstraints=pins.txt", "sdk==${CLIENT_VERSION}", "", id="constraint"),
    ],
)
def test_masked_version_change_recreates_env(
    settings: str, line: str, prefix: str, tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "tox.ini": f"[testenv]\nskip_install=true\npass_env=CLIENT_VERSION\n{settings}",
        "pins.txt": line,
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("CLIENT_VERSION", f"{prefix}1.0.0")
    project.run("r").assert_success()
    monkeypatch.setenv("CLIENT_VERSION", f"{prefix}2.0.0")
    changed = project.run("r")
    changed.assert_success()
    assert "recreate env because masked dependency version changed" in changed.out
    cached = project.run("r")
    cached.assert_success()
    assert "install_deps>" not in cached.out


def test_masked_constraint_from_cache_without_digests(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=deps-only\npass_env=CLIENT_VERSION\nconstraints=pins.txt",
        "pyproject.toml": '[project]\nname="demo"\nversion="1"\ndependencies=["sdk"]',
        "pins.txt": "sdk==${CLIENT_VERSION}",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("CLIENT_VERSION", "1.0.0")
    project.run("r").assert_success()
    cache = project.path / ".tox" / "py" / ".tox-info.json"
    old_cache: dict[str, dict[str, dict[str, JsonValue]]] = json.loads(cache.read_text())
    del old_cache["PythonRun"]["deps"]["masked_pins"]
    cache.write_text(json.dumps(old_cache))
    monkeypatch.setenv("CLIENT_VERSION", "2.0.0")
    result = project.run("r")
    result.assert_success()
    assert "install_package_deps>" in result.out


@pytest.mark.parametrize("initial", [pytest.param("sdk", id="new"), pytest.param("sdk==${CLIENT_VERSION}", id="next")])
def test_adding_masked_pin_keeps_env(
    initial: str, tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\nskip_install=true\npass_env=CLIENT_VERSION\ndeps=-r pins.txt",
        "pins.txt": initial,
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("CLIENT_VERSION", "1.0.0")
    project.run("r").assert_success()
    (project.path / "pins.txt").write_text(f"{initial}\nother==${{CLIENT_VERSION}}", encoding="utf-8")
    result = project.run("r")
    result.assert_success()
    assert "install_deps>" in result.out
    assert "recreate env because" not in result.out


def test_swapping_masked_dependency_and_constraint_recreates_env(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\nskip_install=true\npass_env=CLIENT_*\ndeps=-r deps.txt\nconstraints=pins.txt",
        "deps.txt": "${CLIENT_DEP}",
        "pins.txt": "${CLIENT_BOUND}",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("CLIENT_DEP", "aaa==1")
    monkeypatch.setenv("CLIENT_BOUND", "bbb==1")
    project.run("r").assert_success()
    monkeypatch.setenv("CLIENT_DEP", "bbb==1")
    monkeypatch.setenv("CLIENT_BOUND", "aaa==1")
    result = project.run("r")
    result.assert_success()
    assert "recreate env because masked dependency version changed" in result.out


def test_pip_install_legacy_secret_cache_migration(
    secret_requirements_project: ToxProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_requirements_project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    secret_requirements_project.run("r").assert_success()
    cache: Final[Path] = secret_requirements_project.path / ".tox" / "py" / ".tox-info.json"
    old_cache: Final[dict[str, dict[str, dict[str, JsonValue]]]] = json.loads(cache.read_text())
    old_cache["PythonRun"]["deps"].pop("redaction_format")
    cache.write_text(json.dumps(old_cache).replace("*********", "legacy-secret"))
    monkeypatch.setenv("PYPI_TOKEN", "magic-two")

    result: Final[ToxRunOutcome] = secret_requirements_project.run("r")

    result.assert_success()
    assert "recreate env because install cache format changed" in result.out
    assert "legacy-secret" not in result.out
    assert "legacy-secret" not in cache.read_text()


def test_pip_install_secret_cache_of_earlier_redaction(secret_requirements_project: ToxProject) -> None:
    # the first format kept a secret in clear when the requirements parser had stripped, split or unquoted it
    secret_requirements_project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    secret_requirements_project.run("r").assert_success()
    cache: Final[Path] = secret_requirements_project.path / ".tox" / "py" / ".tox-info.json"
    old_cache: Final[dict[str, dict[str, dict[str, JsonValue]]]] = json.loads(cache.read_text())
    old_cache["PythonRun"]["deps"]["redaction_format"] = 1
    cache.write_text(json.dumps(old_cache).replace("*********", "magic-one"))

    result: Final[ToxRunOutcome] = secret_requirements_project.run("r")

    result.assert_success()
    assert "recreate env because install cache format changed" in result.out
    assert "magic-one" not in result.out
    assert "magic-one" not in cache.read_text()


def test_pip_install_cache_of_earlier_redaction_without_secret(secret_requirements_project: ToxProject) -> None:
    execute_calls: Final[MockType] = secret_requirements_project.patch_execute(
        lambda request: 0 if "install" in request.run_id else None
    )
    secret_requirements_project.run("r").assert_success()
    cache: Final[Path] = secret_requirements_project.path / ".tox" / "py" / ".tox-info.json"
    old_cache: Final[dict[str, dict[str, dict[str, JsonValue]]]] = json.loads(cache.read_text())
    old_cache["PythonRun"]["deps"]["redaction_format"] = 1
    cache.write_text(json.dumps(old_cache))
    execute_calls.reset_mock()

    result: Final[ToxRunOutcome] = secret_requirements_project.run("r")

    result.assert_success()
    assert "recreate env because" not in result.out
    assert execute_calls.call_count == 0
    assert json.loads(cache.read_text())["PythonRun"]["deps"]["redaction_format"] == 2


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param("{}\n", id="trailing-line-break"),
        pytest.param(" {}", id="leading-space"),
        pytest.param('"{}"', id="quotes"),
    ],
)
def test_pip_install_secret_the_parser_changes(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    monkeypatch.setenv("PRIVATE_INDEX_URL", stored.format("https://ci:magic-one@host/simple"))
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\ndeps=-r r.txt\nskip_install=true\npass_env=PRIVATE_INDEX_URL",
        "r.txt": "-i ${PRIVATE_INDEX_URL}\na",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r").assert_success()
    cache: Final[str] = (project.path / ".tox" / "py" / ".tox-info.json").read_text()
    (project.path / "r.txt").write_text("-i ${PRIVATE_INDEX_URL}\n--extra-index-url https://host/extra\na")

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_success()
    assert "recreate env because changed install flag(s)" in result.out
    assert "magic-one" not in result.out
    assert "magic-one" not in cache


@pytest.mark.parametrize("name", [pytest.param("r.txt", id="requirements"), pytest.param("c.txt", id="constraints")])
def test_pip_install_secret_recreate_warning(secret_requirements_project: ToxProject, name: str) -> None:
    secret_requirements_project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    secret_requirements_project.run("r").assert_success()
    path: Final[Path] = secret_requirements_project.path / name
    path.write_text(path.read_text().replace("@host", "@other"))

    result: Final[ToxRunOutcome] = secret_requirements_project.run("r")

    result.assert_success()
    assert "recreate env because " in result.out
    assert "https://************@host/" in result.out
    assert "magic-one" not in result.out


@pytest.mark.parametrize(
    ("deps", "reason"),
    [
        pytest.param(
            "a\n -i https://ci:{env:INDEX_TOKEN}@host/simple",
            "changed install flag(s) removed index_url=['https://************@host/simple'] "
            "added index_url=['https://************@host/simple']",
            id="index-url",
        ),
        pytest.param(
            "lib @ https://ci:{env:INDEX_TOKEN}@host/lib.whl",
            "requirements removed: lib @ https://************@host/lib.whl",
            id="direct-url",
        ),
    ],
)
def test_pip_install_env_secret_recreate_warning(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, deps: str, reason: str
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": f"[testenv:py]\ndeps={deps}\nskip_install=true"})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("INDEX_TOKEN", "magic-one")
    project.run("r").assert_success()
    monkeypatch.setenv("INDEX_TOKEN", "magic-two")

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_success()
    assert f"recreate env because {reason}" in result.out
    assert "magic-one" not in result.out
    assert "magic-two" not in result.out


@pytest.mark.parametrize(
    ("token", "url", "masked"),
    [
        pytest.param("sample", "https://host/${INDEX_TOKEN}", "https://host/******", id="path"),
        pytest.param("https://ci:word@host/sample", "${INDEX_TOKEN}", "*" * 27, id="url-with-userinfo"),
    ],
)
def test_pip_install_masks_expanded_token_in_command(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, token: str, url: str, masked: str
) -> None:
    monkeypatch.setenv("INDEX_TOKEN", token)
    config = dedent(f"""\
        [testenv]
        package = skip
        pass_env = INDEX_TOKEN
        deps = {url}/demo.whl
        install_command = python -c "import os, sys; assert os.environ['INDEX_TOKEN'] in sys.argv[-1]" {{packages}}
    """)
    project = tox_project({"tox.ini": config})
    journal: Final[Path] = project.path / "result.json"

    result = project.run("r", "--result-json", str(journal))

    result.assert_success()
    expected = f"{masked}/demo.whl"
    assert expected in result.out
    assert token not in result.out
    log = (project.path / ".tox" / "py" / "log" / "1-install_deps.log").read_text()
    assert expected in log
    assert token not in log
    assert json.loads(journal.read_text())["testenvs"]["py"]["setup"][0]["command"][-1] == expected


def test_constrain_package_deps_keeps_secret_env_var(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\ndeps=-r r.txt\nskip_install=true\nconstrain_package_deps=true\npass_env=PYPI_TOKEN",
        "r.txt": "https://ci:${PYPI_TOKEN}@host/a.whl\n-c c.txt",
        "c.txt": "b<2",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("PYPI_TOKEN", "magic")

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_success()
    assert (project.path / ".tox" / "py" / "constraints.txt").read_text() == "https://ci:magic@host/a.whl\nb<2"


@pytest.mark.parametrize(
    "channel",
    [
        pytest.param("x\n--index-url=https://other/", id="line-feed"),
        pytest.param("x\r--index-url=https://other/", id="carriage-return"),
        pytest.param("x\u2028--index-url=https://other/", id="line-separator"),
        pytest.param("x\f--index-url=https://other/", id="form-feed"),
        pytest.param("x\\", id="trailing-backslash"),
    ],
)
def test_constrain_package_deps_rejects_multiline_constraint(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, channel: str
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\ndeps=-r r.txt\nskip_install=true\nconstrain_package_deps=true\npass_env=CHANNEL",
        "r.txt": "https://host/a.whl?channel=${CHANNEL}",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    monkeypatch.setenv("CHANNEL", channel)

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    assert "a constraint cannot contain a line break, end in a backslash or start with a pip option" in result.out
    assert not (project.path / ".tox" / "py" / "constraints.txt").exists()


@pytest.mark.parametrize(
    "freeze_output",
    [
        pytest.param(
            "a @ https://host/a.whl?channel=x\u2028--index-url=https://other/\n".encode(), id="line-separator"
        ),
        pytest.param(b"a @ https://host/a.whl?channel=x\f--index-url=https://other/\n", id="form-feed"),
        pytest.param(b"a @ https://host/a.whl?channel=x\r--index-url=https://other/\n", id="carriage-return"),
        pytest.param(b"a @ https://host/a.whl?channel=x\\\n", id="trailing-backslash"),
        pytest.param(b"a @ https://host/a.whl?channel=x\n--index-url=https://other/\n", id="line-feed"),
        pytest.param(b"a @ https://host/a.whl?channel=x\n -e x --index-url=https://other/\n", id="indented-option"),
    ],
)
def test_frozen_constraints_reject_multiline_constraint(tox_project: ToxProjectCreator, freeze_output: bytes) -> None:
    project: Final[ToxProject] = tox_project({"tox.toml": _frozen_constraints_toml(freeze_output)})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    assert "a constraint cannot contain a line break, end in a backslash or start with a pip option" in result.out
    assert not (project.path / ".tox" / "py" / "constraints.txt").exists()


def _frozen_constraints_toml(freeze_output: bytes) -> str:
    freeze_cmd: Final[str] = f"import sys; sys.stdout.buffer.write({freeze_output!r})"
    return (
        '[env_run_base]\ndeps = ["a"]\nskip_install = true\nconstrain_package_deps = true\n'
        f'use_frozen_constraints = true\nlist_dependencies_command = ["python", "-c", {json.dumps(freeze_cmd)}]\n'
    )


@pytest.mark.parametrize(
    ("freeze_output", "expected"),
    [
        # Written in cp1252, the bytes of "â€¨" decode in pip as U+2028, a line break.
        pytest.param(
            "a @ https://host/a.whl?x=\u00e2\u20ac\u00a8\r\nb==1\r\n".encode(),
            ["a @ https://host/a.whl?x=\u00e2\u20ac\u00a8", "b==1"],
            id="utf8",
        ),
        pytest.param(
            b"a==1\n# Editable install with no version control (b==0.1)\n-e /path/to/b\n-e git+https://host/c.git@0#egg=c\n",
            ["a==1", "# Editable install with no version control (b==0.1)"],
            id="editables",
        ),
    ],
)
def test_frozen_constraints_file(tox_project: ToxProjectCreator, freeze_output: bytes, expected: list[str]) -> None:
    project: Final[ToxProject] = tox_project({"tox.toml": _frozen_constraints_toml(freeze_output)})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("r").assert_success()

    assert (project.path / ".tox" / "py" / "constraints.txt").read_text(encoding="utf-8").splitlines() == expected


@pytest.mark.parametrize(
    ("field", "value", "nested", "expected"),
    [
        pytest.param("deps", "-r requirements.txt", "-r missing-${PYPI_TOKEN}.txt", "missing-*****.txt", id="deps"),
        pytest.param(
            "constraints", "requirements.txt", "-c missing-${PYPI_TOKEN}.txt", "missing-*****.txt", id="constraints"
        ),
        pytest.param("deps", "-r requirements.txt", "-r file://${PYPI_TOKEN}/base.txt", "file://*****", id="file-url"),
        pytest.param(
            "deps",
            "-r requirements.txt",
            "-r https://ci:${PYPI_TOKEN}@127.0.0.1:x/base.txt",
            "Could not open requirements file https://127.0.0.1:x/base.txt",
            id="http-url-invalid-port",
        ),
    ],
)
def test_pip_install_missing_nested_file_redacts_secret(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: str,
    nested: str,
    expected: str,
) -> None:
    monkeypatch.setenv("PYPI_TOKEN", "magic")
    project: Final[ToxProject] = tox_project({
        "tox.ini": f"[testenv]\npackage=skip\npass_env=PYPI_TOKEN\n{field}={value}",
        "requirements.txt": nested,
    })

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    assert expected in result.out
    assert "magic" not in result.out


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("deps", "-r ${PRIVATE_URL}", id="deps"),
        pytest.param("constraints", "${PRIVATE_URL}", id="constraints"),
    ],
)
@pytest.mark.parametrize(
    ("url", "scheme"),
    [
        pytest.param("ftp://ci:magic@host/c.txt", "ftp", id="ftp"),
        pytest.param("git+https://ci:magic@host/c.txt", "git+https", id="git-https"),
    ],
)
def test_pip_install_unsupported_url_scheme_redacts_secret(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, field: str, value: str, url: str, scheme: str
) -> None:
    monkeypatch.setenv("PRIVATE_URL", url)
    project: Final[ToxProject] = tox_project({
        "tox.ini": f"[testenv]\npackage=skip\npass_env=PRIVATE_URL\n{field}={value}"
    })

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    assert f"unsupported URL scheme {scheme} for requirements file {'*' * len(url)}" in result.out
    assert "magic" not in result.out


@pytest.mark.parametrize(
    ("ini", "expected"),
    [
        pytest.param("", "${PKG_HOST}", id="not-passed"),
        pytest.param("pass_env=PKG_HOST", "host-value", id="pass-env"),
        pytest.param("set_env=PKG_HOST=set-value", "set-value", id="set-env"),
        pytest.param("pass_env=PKG_HOST\nset_env=PKG_HOST=set-value", "set-value", id="set-env-wins"),
        pytest.param("pass_env=PKG_HOST\ndisallow_pass_env=PKG_HOST", "${PKG_HOST}", id="disallowed"),
        pytest.param(
            "pass_env=PKG_HOST\ndisallow_pass_env=PKG_HOST\nset_env=PKG_HOST=set-value",
            "set-value",
            id="set-env-after-disallow",
        ),
    ],
)
@pytest.mark.parametrize(
    ("deps", "expected_requirement"),
    [
        pytest.param("deps=-r r.txt\nconstraints=c.txt", "https://${PKG_HOST}/a.whl", id="deps"),
        pytest.param("deps=a\nconstraints=c.txt", "a", id="constraints"),
    ],
)
def test_pip_install_requirements_file_expands_env_of_tox_env(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    ini: str,
    expected: str,
    deps: str,
    expected_requirement: str,
) -> None:
    monkeypatch.setenv("PKG_HOST", "host-value")
    project: Final[ToxProject] = tox_project({
        "tox.ini": f"[testenv]\nskip_install=true\n{deps}\n{ini}",
        "r.txt": "https://${PKG_HOST}/a.whl",
        "c.txt": "https://${PKG_HOST}/b.whl",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("r").assert_success()
    cache: Final[JsonValue] = json.loads((project.path / ".tox" / "py" / ".tox-info.json").read_text())
    assert _is_install_cache(cache)
    install: Final[_DependencyCache] = cache["PythonRun"]["deps"]
    assert (install["requirements"], install["constraints"]) == (
        [expected_requirement.replace("${PKG_HOST}", expected)],
        [f"-c https://{expected}/b.whl"],
    )


def _is_install_cache(value: object) -> TypeIs[_ToxCache]:
    return (
        isinstance(value, dict)
        and isinstance((run := value.get("PythonRun")), dict)
        and isinstance((deps := run.get("deps")), dict)
        and isinstance((requirements := deps.get("requirements")), list)
        and all(isinstance(item, str) for item in requirements)
        and isinstance((constraints := deps.get("constraints")), list)
        and all(isinstance(item, str) for item in constraints)
    )


class _DependencyCache(TypedDict):
    requirements: list[str]
    constraints: list[str]


class _EnvironmentCache(TypedDict):
    deps: _DependencyCache


class _ToxCache(TypedDict):
    PythonRun: _EnvironmentCache


@pytest.mark.parametrize(
    ("source_pass_env", "target_pass_env", "expected"),
    [
        pytest.param('pass_env = ["PKG_HOST"]', "", "${PKG_HOST}", id="source-only"),
        pytest.param("", 'pass_env = ["PKG_HOST"]', "host-value", id="target-only"),
    ],
)
def test_pip_install_referenced_deps_use_target_env(
    tox_project: ToxProjectCreator,
    monkeypatch: pytest.MonkeyPatch,
    source_pass_env: str,
    target_pass_env: str,
    expected: str,
) -> None:
    monkeypatch.setenv("PKG_HOST", "host-value")
    project: Final[ToxProject] = tox_project({
        "tox.toml": f"""
        [env.a]
        package = "skip"
        {source_pass_env}
        deps = ["-r r.txt"]

        [env.b]
        package = "skip"
        {target_pass_env}
        deps = [{{ replace = "ref", env = "a", key = "deps", extend = true }}]
        """,
        "r.txt": "https://${PKG_HOST}/a.whl",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("r", "-e", "b").assert_success()
    cache: Final[JsonValue] = json.loads((project.path / ".tox" / "b" / ".tox-info.json").read_text())
    assert _is_install_cache(cache)
    assert cache["PythonRun"]["deps"]["requirements"] == [f"https://{expected}/a.whl"]


@pytest.mark.parametrize(
    ("toxini", "toxini_with_dep"),
    [
        pytest.param(
            "[testenv]\ndeps=a\nconstraints=c.txt\nskip_install=true",
            "[testenv]\ndeps=a\n d\nconstraints=c.txt\nskip_install=true",
            id="constraints-option",
        ),
        pytest.param(
            "[testenv]\ndeps=-c c.txt\n a\nskip_install=true",
            "[testenv]\ndeps=-c c.txt\n a\n d\nskip_install=true",
            id="constraint-in-deps",
        ),
    ],
)
def test_pip_install_constraint_file_create_change(
    tox_project: ToxProjectCreator, toxini: str, toxini_with_dep: str
) -> None:
    proj = tox_project({"tox.ini": toxini, "c.txt": "b"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a", "-c", "c.txt"]

    # a new dependency triggers an install
    (proj.path / "tox.ini").write_text(toxini_with_dep)
    execute_calls.reset_mock()
    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a", "d", "-c", "c.txt"]

    # a new constraints triggers a recreate
    (proj.path / "c.txt").write_text("")
    execute_calls.reset_mock()
    result_third = proj.run("r")
    result_third.assert_success()
    assert "py: recreate env because changed constraint(s) removed b" in result_third.out, result_third.out
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a", "d", "-c", "c.txt"]


@pytest.mark.parametrize(
    "toxini",
    [
        pytest.param("[testenv]\ndeps=a\nconstraints=c.txt\nskip_install=true", id="constraints-option"),
        pytest.param("[testenv]\ndeps=a\n -c c.txt\nskip_install=true", id="constraint-in-deps"),
    ],
)
def test_pip_install_constraint_file_new(tox_project: ToxProjectCreator, toxini: str) -> None:
    proj = tox_project({"tox.ini": "[testenv]\ndeps=a\nskip_install=true"})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a"]

    (proj.path / "c.txt").write_text("a")
    (proj.path / "tox.ini").write_text(toxini)
    execute_calls.reset_mock()
    result_second = proj.run("r")
    result_second.assert_success()
    assert "py: recreate env because changed constraint(s) added a" in result_second.out, result_second.out
    assert execute_calls.call_count == 1
    assert execute_calls.call_args[0][3].cmd == ["python", "-I", "-m", "pip", "install", "a", "-c", "c.txt"]


@pytest.mark.parametrize(
    ("setup", "run_flags"),
    [
        pytest.param(("run", "-e", "py"), (), id="run"),
        pytest.param(("run", "-e", "py", "--no-capture"), ("--no-capture",), id="no-capture"),
        pytest.param(("exec", "-e", "py", "--", "python", "--version"), (), id="exec"),
    ],
)
def test_frozen_constraints_preserve_pins(
    frozen_constraints_project: ToxProject, setup: tuple[str, ...], run_flags: tuple[str, ...]
) -> None:
    project: Final[ToxProject] = frozen_constraints_project
    project.run(*setup).assert_success()
    project.run(
        "run", "-e", "py", "--installpkg", str(project.path / "wheels" / "app-1.0-py3-none-any.whl"), *run_flags
    ).assert_success()
    assert "lib==1.0" in (project.path / ".tox" / "py" / "constraints.txt").read_text().splitlines()
    project.run(
        "exec",
        "-e",
        "py",
        "--",
        "python",
        "-c",
        "from importlib.metadata import version; assert (version('lib'), version('helper')) == ('1.0', '1.0')",
    ).assert_success()


@pytest.mark.parametrize(
    ("setup", "run_flags"),
    [
        pytest.param(("run", "-e", "py"), (), id="run"),
        pytest.param(("run", "-e", "py", "--no-capture"), ("--no-capture",), id="no-capture"),
        pytest.param(("exec", "-e", "py", "--", "python", "--version"), (), id="exec"),
    ],
)
def test_frozen_constraints_reject_conflicting_dependencies(
    frozen_constraints_project: ToxProject, setup: tuple[str, ...], run_flags: tuple[str, ...]
) -> None:
    project: Final[ToxProject] = frozen_constraints_project
    project.run(*setup).assert_success()
    result: Final[ToxRunOutcome] = project.run(
        "run", "-e", "py", "--installpkg", str(project.path / "wheels" / "app-2.0-py3-none-any.whl"), *run_flags
    )
    result.assert_failed()
    assert "ResolutionImpossible" in result.out + result.err
    assert "lib==1.0" in (project.path / ".tox" / "py" / "constraints.txt").read_text().splitlines()


@pytest.fixture
def frozen_constraints_project(tox_project: ToxProjectCreator) -> ToxProject:
    project: Final[ToxProject] = tox_project({
        "tox.ini": """
        [testenv]
        deps = lib==1.0
        constrain_package_deps = true
        use_frozen_constraints = true
        set_env =
            PIP_NO_INDEX = 1
            PIP_FIND_LINKS = {tox_root}/wheels
        commands = python --version
        """,
    })
    wheels: Final[Path] = project.path / "wheels"
    wheels.mkdir()
    for name, version, requires in [
        ("lib", "1.0", ()),
        ("lib", "2.0", ()),
        ("helper", "1.0", ()),
        ("helper", "2.0", ("lib>=2",)),
        ("app", "1.0", ("helper",)),
        ("app", "2.0", ("helper>=2",)),
    ]:
        info: str = f"{name}-{version}.dist-info"
        metadata: str = "\n".join((
            "Metadata-Version: 2.1",
            f"Name: {name}",
            f"Version: {version}",
            *(f"Requires-Dist: {requirement}" for requirement in requires),
            "",
        ))
        with ZipFile(wheels / f"{name}-{version}-py3-none-any.whl", "w") as wheel:
            wheel.writestr(f"{info}/METADATA", metadata)
            wheel.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            wheel.writestr(f"{info}/RECORD", "")
    return project


@pytest.fixture(
    params=[
        "explicit",
        "requirements",
        "constraints",
        "explicit+requirements",
        "requirements_indirect",
        "requirements_constraints_indirect",
    ],
)
def constrained_mock_project(
    request: pytest.FixtureRequest,
    tox_project: ToxProjectCreator,
    demo_pkg_with_deps: dict[str, str],
    constrain_package_deps: bool,
    use_frozen_constraints: bool,
) -> tuple[ToxProject, list[str]]:
    files: dict[str, str] = {}
    exp_constraints: list[str] = []
    requirement = "coo==1.2.3"
    constraint = "coo<2"
    if request.param == "explicit":
        deps = requirement
        exp_constraints.append(requirement)
    elif request.param == "requirements":
        files["requirements.txt"] = f"--pre\n{requirement}"
        deps = "-rrequirements.txt"
        exp_constraints.append(requirement)
    elif request.param == "constraints":
        files["constraints.txt"] = constraint
        deps = "-cconstraints.txt"
        exp_constraints.append(constraint)
    elif request.param == "explicit+requirements":
        files["requirements.txt"] = f"--pre\n{requirement}"
        deps = "\n\t-rrequirements.txt\n\tfoo"
        exp_constraints.extend(["foo", requirement])
    elif request.param == "requirements_indirect":
        files["foo.requirements.txt"] = f"--pre\n{requirement}"
        files["requirements.txt"] = "-r foo.requirements.txt"
        deps = "-rrequirements.txt"
        exp_constraints.append(requirement)
    elif request.param == "requirements_constraints_indirect":
        files["foo.requirements.txt"] = f"--pre\n{requirement}"
        files["foo.constraints.txt"] = f"{constraint}"
        files["requirements.txt"] = "-r foo.requirements.txt\n-c foo.constraints.txt"
        deps = "-rrequirements.txt"
        exp_constraints.extend([requirement, constraint])
    else:  # pragma: no cover  # setup not built by tests
        pytest.fail(f"Missing case: {request.param}")
    files["tox.ini"] = (
        "[testenv]\npackage=wheel\n"
        f"constrain_package_deps = {constrain_package_deps}\n"
        f"use_frozen_constraints = {use_frozen_constraints}\n"
        f"deps = {deps}"
    )
    return tox_project({**demo_pkg_with_deps, **files}), exp_constraints if constrain_package_deps else []


@pytest.fixture
def demo_pkg_with_deps(demo_pkg_inline: Path) -> dict[str, str]:
    toml = (demo_pkg_inline / "pyproject.toml").read_text().replace("requires = []", 'requires = ["setuptools"]')
    return {
        "pyproject.toml": f'{toml}\n[project]\nname = "demo"\nversion = "0.1"\ndependencies = ["foo > 2"]',
        "build.py": (demo_pkg_inline / "build.py").read_text(),
    }


@pytest.fixture
def constrain_package_deps(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


@pytest.fixture
def use_frozen_constraints(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


_PACKAGE_BUILD_RUN_IDS: Final[tuple[str, ...]] = (
    "install_requires",
    "_optional_hooks",
    "get_requires_for_build_wheel",
    "build_wheel",
    "install_package_deps",
    "install_package",
    "_exit",
)


@pytest.mark.parametrize(
    ("constrain_package_deps", "use_frozen_constraints"),
    [pytest.param(False, True, id="frozen"), pytest.param(False, False, id="unfrozen")],
    indirect=True,
)
def test_constrain_package_deps_disabled(constrained_mock_project: tuple[ToxProject, list[str]]) -> None:
    proj, _ = constrained_mock_project
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == ["install_deps", *_PACKAGE_BUILD_RUN_IDS]
    assert not (proj.path / ".tox" / "py" / "constraints.txt").exists()


@pytest.mark.parametrize(
    ("constrain_package_deps", "use_frozen_constraints"),
    [pytest.param(True, True, id="frozen")],
    indirect=True,
)
def test_constrain_package_deps_frozen(constrained_mock_project: tuple[ToxProject, list[str]]) -> None:
    proj, exp_constraints = constrained_mock_project
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == ["install_deps", "freeze", *_PACKAGE_BUILD_RUN_IDS]
    constraints_file = proj.path / ".tox" / "py" / "constraints.txt"
    constraints = constraints_file.read_text().splitlines()
    for cmd in [c[0][3].cmd for c in execute_calls.call_args_list if c[0][3].run_id == "install_package_deps"]:
        assert f"-c{constraints_file}" in cmd
    for constraint in exp_constraints:
        # when using frozen constraints with this mock, the mock package does NOT
        # actually end up in the constraints, so assert it's not there
        assert constraint not in constraints
    for constraint in constraints:
        assert constraint.partition("==")[0] in {"pip", "setuptools", "wheel"}


@pytest.mark.parametrize(
    ("constrain_package_deps", "use_frozen_constraints"),
    [pytest.param(True, False, id="unfrozen")],
    indirect=True,
)
def test_constrain_package_deps_unfrozen(constrained_mock_project: tuple[ToxProject, list[str]]) -> None:
    proj, exp_constraints = constrained_mock_project
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == ["install_deps", *_PACKAGE_BUILD_RUN_IDS]
    constraints_file = proj.path / ".tox" / "py" / "constraints.txt"
    constraints = constraints_file.read_text().splitlines()
    for cmd in [c[0][3].cmd for c in execute_calls.call_args_list if c[0][3].run_id == "install_package_deps"]:
        assert f"-c{constraints_file}" in cmd
    for constraint in constraints:
        assert constraint in exp_constraints
    for constraint in exp_constraints:
        assert constraint in constraints


@pytest.mark.parametrize("use_frozen_constraints", [pytest.param(True, id="true"), pytest.param(False, id="false")])
def test_constraints_option_disables_constrain_package_deps(
    tox_project: ToxProjectCreator,
    demo_pkg_with_deps: dict[str, str],
    use_frozen_constraints: bool,
) -> None:
    proj = tox_project({
        **demo_pkg_with_deps,
        "constraints.txt": "coo==1.2.3",
        "tox.ini": (
            "[testenv]\npackage=wheel\n"
            "constrain_package_deps = true\n"
            f"use_frozen_constraints = {use_frozen_constraints}\n"
            "deps = coo==1.2.3\n"
            "constraints = constraints.txt"
        ),
    })
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()

    constraints_file = proj.path / ".tox" / "py" / "constraints.txt"
    assert not constraints_file.exists()

    for cmd in [c[0][3].cmd for c in execute_calls.call_args_list if c[0][3].run_id == "install_package_deps"]:
        assert f"-c{constraints_file}" not in cmd
        assert "-c" in cmd
        assert "constraints.txt" in cmd

    run_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert run_ids == ["install_deps", *_PACKAGE_BUILD_RUN_IDS]


def test_comment_only_constraints_keep_constrain_package_deps(
    tox_project: ToxProjectCreator, demo_pkg_with_deps: dict[str, str]
) -> None:
    proj = tox_project({
        **demo_pkg_with_deps,
        "tox.toml": """
        [env_run_base]
        package = "wheel"
        constrain_package_deps = true
        deps = ["coo==1.2.3"]
        constraints = ["# pinned once the release lands"]
        """,
    })
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    package_deps = next(c[0][3].cmd for c in execute_calls.call_args_list if c[0][3].run_id == "install_package_deps")
    assert f"-c{proj.path / '.tox' / 'py' / 'constraints.txt'}" in package_deps


@pytest.mark.parametrize(
    ("deps", "extra_files", "expected"),
    [
        pytest.param("coo[socks]==1.2.3", {}, ["coo==1.2.3"], id="extras"),
        pytest.param(
            "-rrequirements.txt",
            {"requirements.txt": "coo[socks]==1.2.3"},
            ["coo==1.2.3"],
            id="extras-in-requirements-file",
        ),
        pytest.param("\n\t-e ./sibling\n\tcoo==1.2.3", {}, ["coo==1.2.3"], id="editable"),
        pytest.param("\n\t./sibling\n\tcoo==1.2.3", {}, ["coo==1.2.3"], id="directory"),
        pytest.param("\n\t./coo-1.2.3.tar.gz\n\tbar>1", {}, ["bar>1"], id="source-archive"),
        pytest.param(
            "./coo-1.2.3-py3-none-any.whl[socks]",
            {},
            [f".{os.sep}coo-1.2.3-py3-none-any.whl"],
            id="wheel-extras",
        ),
        pytest.param(
            "./coo-1.2.3-py3-none-any.whl",
            {},
            [f".{os.sep}coo-1.2.3-py3-none-any.whl"],
            id="wheel-kept",
        ),
        pytest.param(
            "git+https://example.com/coo.git\\#egg=coo",
            {},
            ["git+https://example.com/coo.git#egg=coo"],
            id="vcs-egg-kept",
        ),
        pytest.param(
            "git+https://example.com/coo.git\\#subdirectory=src&egg=coo",
            {},
            ["git+https://example.com/coo.git#subdirectory=src&egg=coo"],
            id="vcs-egg-after-subdirectory-kept",
        ),
        pytest.param("https://example.com/coo-1.2.3.tar.gz", {}, [], id="source-archive-url"),
        pytest.param(
            "./build\\#1/coo-1.2.3-py3-none-any.whl",
            {},
            [f"build#1{os.sep}coo-1.2.3-py3-none-any.whl"],
            id="wheel-path-with-hash-sign-kept",
        ),
        pytest.param(
            'coo @ https://example.com/coo.zip ; python_version > "3"',
            {},
            ['coo @ https://example.com/coo.zip ; python_version > "3"'],
            id="named-url-kept",
        ),
        pytest.param(
            "-rrequirements.txt",
            {"requirements.txt": f"coo==1.2.3 --hash sha256:{'a' * 64}"},
            [f"coo==1.2.3 --hash sha256:{'a' * 64}"],
            id="hash-kept",
        ),
        pytest.param(
            "\n\t-cconstraints.txt\n\tbar>1",
            {"constraints.txt": "coo<2"},
            ["bar>1", "coo<2"],
            id="constraints-file-not-duplicated",
        ),
    ],
)
def test_constrain_package_deps_constraint_lines(
    tox_project: ToxProjectCreator,
    demo_pkg_with_deps: dict[str, str],
    deps: str,
    extra_files: dict[str, str],
    expected: list[str],
) -> None:
    proj = tox_project({
        **demo_pkg_with_deps,
        "tox.ini": f"[testenv]\npackage=wheel\nconstrain_package_deps = true\ndeps = {deps}",
        **extra_files,
    })
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r").assert_success()
    assert (proj.path / ".tox" / "py" / "constraints.txt").read_text().splitlines() == expected


_PIP_EXPANDED_URL: Final[str] = "lib @ https://example.invalid/{}/lib-1.0-py3-none-any.whl"


@pytest.mark.parametrize(
    ("platform", "token_name", "config"),
    [
        pytest.param(
            "linux",
            "API_TOKEN",
            f"pass_env = API_TOKEN\ndeps = {_PIP_EXPANDED_URL.format('{env:BRANCH}')}",
            id="host-substitution",
        ),
        pytest.param(
            "linux",
            "API_TOKEN",
            f"pass_env = API_TOKEN, BRANCH\ndeps = {_PIP_EXPANDED_URL.format('${BRANCH}')}",
            id="requirement-variable",
        ),
        pytest.param(
            "linux",
            "API_TOKEN",
            "pass_env = API_TOKEN\ndeps = lib\nuse_frozen_constraints = true\n"
            f"list_dependencies_command = python -c 'print(\"{_PIP_EXPANDED_URL.format('${API_TOKEN}')}\")'",
            id="frozen",
        ),
        pytest.param(
            "win32",
            "api_token",
            f"pass_env = api_token\ndeps = {_PIP_EXPANDED_URL.format('{env:BRANCH}')}",
            id="windows-case-variant",
        ),
    ],
)
def test_constrain_package_deps_rejects_pip_expansion(
    tox_project: ToxProjectCreator,
    demo_pkg_with_deps: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    platform: str,
    token_name: str,
    config: str,
) -> None:
    mocker.patch("tox.tox_env.python.pip.pip_install.sys", autospec=True, platform=platform)
    monkeypatch.setenv("BRANCH", "${API_TOKEN}")
    monkeypatch.setenv(token_name, "magic")
    project: Final[ToxProject] = tox_project({
        **demo_pkg_with_deps,
        "tox.ini": f"[testenv]\npackage = wheel\nconstrain_package_deps = true\n{config}",
    })
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    constraints_file: Final[Path] = project.path / ".tox" / "py" / "constraints.txt"
    assert f"{constraints_file} contains ${{API_TOKEN}}, which pip would" in result.out
    assert "magic" not in result.out
    assert "install_package_deps" not in {call[0][3].run_id for call in execute_calls.call_args_list}


@pytest.fixture
def non_utf8_locale() -> Iterator[None]:
    previous: Final[str] = locale.setlocale(locale.LC_CTYPE)
    locale.setlocale(locale.LC_CTYPE, "C")
    try:
        yield
    finally:
        locale.setlocale(locale.LC_CTYPE, previous)


@pytest.mark.usefixtures("non_utf8_locale")
def test_constrain_package_deps_passes_unset_variable_to_pip(
    tox_project: ToxProjectCreator, demo_pkg_with_deps: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRANCH", "${API_TOKEN}")
    monkeypatch.delenv("API_TOKEN", raising=False)
    project: Final[ToxProject] = tox_project({
        **demo_pkg_with_deps,
        "tox.ini": (
            "[testenv]\npackage = wheel\nconstrain_package_deps = true\npass_env = API_TOKEN\n"
            f"deps = {_PIP_EXPANDED_URL.format('Łódź/{env:BRANCH}')}"
        ),
    })
    execute_calls: Final[MockType] = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("r").assert_success()

    constraints_file: Final[Path] = project.path / ".tox" / "py" / "constraints.txt"
    assert constraints_file.read_text(encoding="utf-8") == _PIP_EXPANDED_URL.format("Łódź/${API_TOKEN}")
    package_deps_cmd: Final[list[str]] = next(
        call[0][3].cmd for call in execute_calls.call_args_list if call[0][3].run_id == "install_package_deps"
    )
    assert f"-c{constraints_file}" in package_deps_cmd


def test_pip_resolution_env_var_change_reinstalls(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({
        "tox.ini": """
                [testenv:py]
                deps = a
                skip_install = true
            """,
    })
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result = proj.run("r")
    result.assert_success()
    assert execute_calls.call_count == 1
    execute_calls.reset_mock()

    (proj.path / "tox.ini").write_text(
        dedent("""
            [testenv:py]
            deps = a
            skip_install = true
            setenv = PIP_INDEX_URL = https://example.com
        """)
    )
    result = proj.run("r")
    result.assert_success()
    assert execute_calls.call_count == 1


def test_pip_non_resolution_env_var_change_no_reinstall(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({
        "tox.ini": """
                [testenv:py]
                deps = a
                skip_install = true
                setenv = PIP_TIMEOUT = 30
            """,
    })
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result = proj.run("r")
    result.assert_success()
    assert execute_calls.call_count == 1
    execute_calls.reset_mock()

    (proj.path / "tox.ini").write_text(
        dedent("""
            [testenv:py]
            deps = a
            skip_install = true
            setenv = PIP_TIMEOUT = 60
        """)
    )
    result = proj.run("r")
    result.assert_success()
    assert execute_calls.call_count == 0


@pytest.mark.parametrize(
    "conf_key",
    [
        pytest.param("constrain_package_deps", id="constrain-underscore-package-underscore-deps"),
        pytest.param("use_frozen_constraints", id="use-underscore-frozen-underscore-constraints"),
    ],
)
def test_change_constraint_options_recreates(tox_project: ToxProjectCreator, conf_key: str) -> None:
    tox_ini_content = "[testenv:py]\ndeps=a\nskip_install=true"
    proj = tox_project({"tox.ini": f"{tox_ini_content}\n{conf_key} = true"})
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r").assert_success()

    (proj.path / "tox.ini").write_text(f"{tox_ini_content}\n{conf_key} = false")
    result_second = proj.run("r")
    result_second.assert_success()
    assert "recreate env because constraint options changed" in result_second.out
    assert conf_key in result_second.out


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        pytest.param(
            "https://example.invalid/a.tar.gz --config-settings probe=1",
            "whitespace or control characters",
            id="option",
        ),
        pytest.param(
            "https://example.invalid/a.tar.gz\n--config-settings probe=1",
            "whitespace or control characters",
            id="line-break",
        ),
        pytest.param("https://example.invalid/a.tar.gz#probe=1", "a URL fragment delimiter (#)", id="fragment"),
    ],
)
def test_pip_pylock_rejects_unsafe_environment_value(tox_project: ToxProjectCreator, url: str, reason: str) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": f"{_PYLOCK_ENV_CONFIG}set_env = {{ LOCK_URL = {json.dumps(url)} }}\n",
        "pylock.toml": _PYLOCK_ENV_TOML,
    })
    execute_calls: Final[MockType] = project.patch_execute()

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert f"pylock environment variable LOCK_URL contains {reason}" in result.out
    assert "probe=1" not in result.out
    assert not execute_calls.call_args_list


def test_pip_pylock_preserves_safe_environment_reference(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": f'{_PYLOCK_ENV_CONFIG}set_env = {{ LOCK_URL = "https://example.invalid/a.tar.gz" }}\n',
        "pylock.toml": _PYLOCK_ENV_TOML,
    })
    project.patch_execute()

    project.run("r", "-e", "py").assert_success()

    assert (project.path / ".tox" / "py" / "pylock.txt").read_text() == "alpha @ ${LOCK_URL} --hash=sha256:abc"


def test_pip_pylock_rejects_windows_case_variant_environment_name(
    tox_project: ToxProjectCreator, mocker: MockerFixture
) -> None:
    mocker.patch("tox.tox_env.python.pip.pip_install.sys", autospec=True, platform="win32")
    project: Final[ToxProject] = tox_project({
        "tox.toml": (
            f'{_PYLOCK_ENV_CONFIG}set_env = {{ lock_url = "https://example.invalid/a.tar.gz '
            '--config-settings probe=1" }\n'
        ),
        "pylock.toml": _PYLOCK_ENV_TOML,
    })
    execute_calls: Final[MockType] = project.patch_execute()

    result: Final[ToxRunOutcome] = project.run("r", "-e", "py")

    result.assert_failed()
    assert "pylock environment variable LOCK_URL contains whitespace or control characters" in result.out
    assert not execute_calls.call_args_list


def test_pip_pylock_reinstalls_when_referenced_environment_changes(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.toml": f'{_PYLOCK_ENV_CONFIG}set_env = {{ LOCK_URL = "https://example.invalid/first.tar.gz" }}\n',
        "pylock.toml": _PYLOCK_ENV_TOML,
    })
    execute_calls: Final[MockType] = project.patch_execute()
    project.run("r", "-e", "py").assert_success()
    execute_calls.reset_mock()
    (project.path / "tox.toml").write_text(
        f'{_PYLOCK_ENV_CONFIG}set_env = {{ LOCK_URL = "https://example.invalid/second.tar.gz" }}\n'
    )

    project.run("r", "-e", "py").assert_success()

    assert len(execute_calls.call_args_list) == 1


@pytest.mark.parametrize("initial", [pytest.param(False, id="enable"), pytest.param(True, id="disable")])
@pytest.mark.parametrize(
    "dependencies",
    [pytest.param("deps = wheel", id="deps"), pytest.param("dependency_groups = test", id="group")],
)
def test_change_pip_pre_recreates(tox_project: ToxProjectCreator, initial: bool, dependencies: str) -> None:
    config = f"[testenv]\npackage = skip\n{dependencies}\npip_pre = "
    project = tox_project({
        "tox.ini": f"{config}{initial}",
        "pyproject.toml": '[dependency-groups]\ntest = ["wheel"]',
    })
    project.patch_execute()
    project.run("r", "-e", "py").assert_success()

    (project.path / "tox.ini").write_text(f"{config}{not initial}", encoding="utf-8")
    result = project.run("r", "-e", "py")
    result.assert_success()
    assert "py: recreate env because pip_pre changed" in result.out


def test_unchanged_pip_pre_keeps_env(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\ndeps = wheel\npackage = skip\npip_pre = true"})
    execute = project.patch_execute()
    project.run("r").assert_success()
    assert "--pre" in execute.call_args.args[3].cmd
    execute.reset_mock()

    result = project.run("r")
    result.assert_success()
    assert "recreate" not in result.out
    execute.assert_not_called()


def test_change_pip_pre_recreates_for_package_deps(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    build = (demo_pkg_inline / "build.py").read_text()
    project = tox_project({
        # A lock bypasses the deps cache, which would otherwise trigger recreation first.
        "tox.ini": (config := "[testenv]\npackage = wheel\npylock = pylock.toml"),
        "pylock.toml": 'lock-version = "1.0"\ncreated-by = "test-tool"\npackages = []',
        "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(),
        "build.py": build.replace("Summary: UNKNOWN\n", "Summary: UNKNOWN\n        Requires-Dist: wheel\n"),
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r").assert_success()

    (project.path / "tox.ini").write_text(f"{config}\npip_pre = true", encoding="utf-8")
    result = project.run("r")
    result.assert_success()
    assert "py: recreate env because pip_pre changed" in result.out


_FORCED_URL: Final[str] = "helper @ https://user:hunter2@example.invalid/helper-1.0-py3-none-any.whl"


@pytest.mark.parametrize(
    ("first", "second", "installs"),
    [
        pytest.param([], ["helper<2"], [["helper<2"]], id="add"),
        pytest.param(["aaa<2", "helper<2"], ["aaa<2", "helper<1.5"], [["helper<1.5", "aaa<2"]], id="change"),
        pytest.param(["helper<2"], [], [["helper>=1"]], id="remove"),
        pytest.param(["helper<2"], ["helper<2"], [], id="same"),
        pytest.param([], [_FORCED_URL], [[str(Requirement(_FORCED_URL))]], id="url-credentials"),
    ],
)
def test_force_dep_change_recreates(
    tox_project: ToxProjectCreator, first: list[str], second: list[str], installs: list[list[str]]
) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage = skip\ndeps = helper>=1"})
    execute_calls = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("le", "-e", "py", *(f"--force-dep={dep}" for dep in first)).assert_success()
    env = project.path / ".tox" / "py"
    (marker := env / "marker").touch()
    execute_calls.reset_mock()

    result = project.run("le", "-e", "py", *(f"--force-dep={dep}" for dep in second))
    result.assert_success()
    assert [i[0][3].cmd[5:] for i in execute_calls.call_args_list if i[0][3].run_id == "install_deps"] == installs
    assert marker.exists() == (not installs)
    info = (env / ".tox-info.json").read_text()
    assert ('"force_dep":' in info, "hunter2" in info + result.out) == (bool(second), False)


def test_force_dep_change_keeps_packaging_env(tox_project: ToxProjectCreator, demo_pkg_inline_wheel: Path) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage = external\ndeps = helper>=1\n"
        "[testenv:.pkg_external]\ndeps = helper<2\npackage_glob = *.whl\ncommands = python -c pass",
    })
    (project.path / demo_pkg_inline_wheel.name).write_bytes(demo_pkg_inline_wheel.read_bytes())
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("le", "-e", "py").assert_success()
    (marker := project.path / ".tox" / ".pkg_external" / "marker").touch()

    result = project.run("le", "-e", "py", "--force-dep=helper<2")

    result.assert_success()
    assert "py: recreate env because" in result.out
    assert marker.exists()


@pytest.mark.parametrize("pin", ["helper<2", "tox<4.14"])
def test_force_dep_keeps_provision_env(tox_project: ToxProjectCreator, pin: str) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"})
    project.patch_execute(lambda _request: 0)
    project.run("le").assert_success()
    (marker := project.path / ".tox" / ".tox" / "marker").touch()

    project.run("le", f"--force-dep={pin}").assert_success()

    assert marker.exists()
