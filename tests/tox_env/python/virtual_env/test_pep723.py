from __future__ import annotations

import json
import sys
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Final

import pytest
from packaging.requirements import Requirement

from tox.tox_env.python.api import PythonInfo, VersionInfo
from tox.tox_env.python.virtual_env.api import VirtualEnv

if TYPE_CHECKING:
    from pytest_mock import MockerFixture, MockType

    from tox.pytest import ToxProjectCreator, ToxRunOutcome


def test_deps_installed(tox_project: ToxProjectCreator) -> None:
    script = "# /// script\n# dependencies = [\"setuptools\"]\n# ///\nprint('ok')\n"
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_success()
    install_cmds = [i[0][3].cmd for i in execute_calls.call_args_list if "install" in i[0][3].run_id]
    assert any("setuptools" in arg for cmd in install_cmds for arg in cmd)


def _run(project: ToxProjectCreator, files: dict[str, str], *extra_args: str) -> tuple[ToxRunOutcome, MockType]:
    proj = project(files)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    return proj.run("r", "-e", "check", "--discover", sys.executable, *extra_args), execute_calls


def _tox_ini(extra: str = "") -> str:
    lines = ["[testenv:check]", "runner = virtualenv-pep-723", "script = check.py"]
    if extra:
        lines.append(extra)
    return "\n".join([*lines, ""])


def test_pep723_recreates_after_removing_last_dependency(tox_project: ToxProjectCreator) -> None:
    script = '# /// script\n# dependencies = ["example-package"]\n# ///\nprint("ok")\n'
    project = tox_project({"tox.ini": _tox_ini(), "check.py": script})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r", "-e", "check", "--discover", sys.executable).assert_success()

    (project.path / "check.py").write_text(script.replace('["example-package"]', "[]"), encoding="utf-8")
    result = project.run("r", "-e", "check", "--discover", sys.executable)
    result.assert_success()
    assert "recreate env because requirements removed: example-package" in result.out


def test_no_deps_when_only_requires_python(tox_project: ToxProjectCreator) -> None:
    script = f'# /// script\n# requires-python = ">={_py_ver()}"\n# ///\nprint("ok")\n'
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_success()
    assert not [i for i in execute_calls.call_args_list if "install" in i[0][3].run_id]


def _py_ver() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def test_no_deps_when_no_metadata(tox_project: ToxProjectCreator) -> None:
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": 'print("ok")\n'})
    result.assert_success()
    assert not [i for i in execute_calls.call_args_list if "install" in i[0][3].run_id]


def test_custom_commands_override(tox_project: ToxProjectCreator) -> None:
    script = "# /// script\n# dependencies = [\"setuptools\"]\n# ///\nprint('ok')\n"
    result, execute_calls = _run(
        tox_project,
        {"tox.ini": _tox_ini("commands = python -c \"print('custom')\""), "check.py": script},
    )
    result.assert_success()
    cmd_calls = [i[0][3].cmd for i in execute_calls.call_args_list if i[0][3].run_id == "commands[0]"]
    assert any("custom" in str(cmd) for cmd in cmd_calls)


def test_default_commands_forward_posargs(tox_project: ToxProjectCreator) -> None:
    result, execute_calls = _run(
        tox_project, {"tox.ini": _tox_ini(), "check.py": 'print("ok")\n'}, "--", "arg1", "arg2"
    )
    result.assert_success()
    cmd = next(i[0][3].cmd for i in execute_calls.call_args_list if i[0][3].run_id == "commands[0]")
    assert "arg1" in cmd
    assert "arg2" in cmd


def test_requires_python_not_satisfied(tox_project: ToxProjectCreator) -> None:
    script = '# /// script\n# requires-python = ">=99.0"\n# ///\nprint("ok")\n'
    result, _ = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_failed()
    assert "does not satisfy requires-python" in result.out


@pytest.mark.parametrize(
    ("releaselevel", "requires_python", "expected_code", "expected_output"),
    [
        pytest.param("alpha", ">=3.16", 1, "python 3.16.0a2 does not satisfy requires-python", id="alpha-before-final"),
        pytest.param("alpha", "==3.16.0a2", 0, "check: OK", id="exact-alpha"),
        pytest.param("beta", "==3.16.0b2", 0, "check: OK", id="exact-beta"),
        pytest.param("candidate", "==3.16.0rc2", 0, "check: OK", id="exact-rc"),
    ],
)
def test_requires_python_prerelease(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    releaselevel: str,
    requires_python: str,
    expected_code: int,
    expected_output: str,
) -> None:
    mocker.patch.object(
        VirtualEnv,
        "_get_python",
        autospec=True,
        return_value=PythonInfo(
            implementation=sys.implementation.name,
            version_info=VersionInfo(3, 16, 0, releaselevel, 2),
            version="",
            is_64=sys.maxsize > 2**32,
            platform=sys.platform,
            extra={"executable": Path(sys.executable)},
        ),
    )
    script = f'# /// script\n# requires-python = "{requires_python}"\n# ///\nprint("ok")\n'
    result, _ = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    assert result.code == expected_code, result.out
    assert expected_output in result.out


@pytest.mark.parametrize(
    "dependency",
    [
        pytest.param("setuptools", id="valid"),
        pytest.param("-i https://example.com/simple", id="invalid"),
    ],
)
def test_skip_env_install(tox_project: ToxProjectCreator, dependency: str) -> None:
    script: Final[str] = f"# /// script\n# dependencies = {json.dumps([dependency])}\n# ///\nprint('ok')\n"
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script}, "--skip-env-install")
    result.assert_success()
    assert not [i for i in execute_calls.call_args_list if "install" in i[0][3].run_id]


@pytest.mark.parametrize(
    "script",
    [
        pytest.param(
            dedent("""\
                # /// script
                # requires-python = ">=3.12"
                # ///

                # /// script
                # dependencies = []
                # ///
            """),
            id="multiple-script-blocks",
        ),
        pytest.param(
            dedent("""\
                # /// script
                # requires-python = not valid toml
                # ///
            """),
            id="malformed-toml",
        ),
        pytest.param(
            dedent("""\
                # /// script
                # dependencies = [broken
                # ///
                print('ok')
            """),
            id="unclosed-list",
        ),
    ],
)
def test_invalid_script_metadata(tox_project: ToxProjectCreator, script: str) -> None:
    result, _ = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_failed()
    assert "invalid inline script metadata" in result.out, result.out
    assert "internal error" not in result.out


@pytest.mark.parametrize(
    "dependency",
    [
        pytest.param("-i http://127.0.0.1:18931/simple", id="index-url"),
        pytest.param("--extra-index-url http://127.0.0.1:18931/simple", id="long-option"),
        pytest.param("--find-links http://127.0.0.1:18931/stolen/${DEPLOY_TOKEN}/", id="option-with-env-var"),
        pytest.param("-e .", id="editable"),
        pytest.param("demo-pkg\n--index-url http://127.0.0.1:18931/simple", id="line-break"),
        pytest.param(42, id="non-string"),
        pytest.param("sample @ file:///wheelhouse/sample.whl\\", id="trailing-backslash"),
    ],
)
def test_invalid_dependency_fails_before_install(tox_project: ToxProjectCreator, dependency: str | int) -> None:
    script: Final[str] = f"# /// script\n# dependencies = {json.dumps(['demo-pkg', dependency])}\n# ///\nprint('ok')\n"
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_failed(1)
    assert f"invalid dependency {dependency!r}" in result.out, result.out
    assert "internal error" not in result.out
    assert not any("install" in call[0][3].run_id for call in execute_calls.call_args_list)


@pytest.mark.parametrize(
    "dependencies",
    [
        pytest.param(["demo @ https://user:secret@example.com/demo.whl ; python_version <"], id="invalid-marker"),
        pytest.param(["demo @ https://user:secret@example.com/demo.whl\\"], id="line-continuation"),
        pytest.param("demo @ https://user:secret@example.com/demo.whl", id="missing-list"),
    ],
)
def test_invalid_dependency_masks_url_credentials(
    tox_project: ToxProjectCreator, dependencies: list[str] | str
) -> None:
    script = f"# /// script\n# dependencies = {json.dumps(dependencies)}\n# ///\n"
    result, _ = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_failed(1)
    assert "https://***********@example.com/demo.whl" in result.out, result.out
    assert "secret" not in result.out, result.out


@pytest.mark.parametrize(
    "dependencies",
    [
        pytest.param(42, id="integer"),
        pytest.param("", id="empty-string"),
    ],
)
def test_invalid_dependencies_type_fails_before_install(
    tox_project: ToxProjectCreator, dependencies: str | int
) -> None:
    script: Final[str] = f"# /// script\n# dependencies = {json.dumps(dependencies)}\n# ///\nprint('ok')\n"
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_failed(1)
    assert f"invalid dependencies {dependencies!r}" in result.out
    assert not any("install" in call[0][3].run_id for call in execute_calls.call_args_list)


@pytest.mark.parametrize(
    "dependency",
    [
        pytest.param("demo-pkg>=1.0", id="version"),
        pytest.param("demo-pkg @ https://example.com/demo_pkg-1.0-py3-none-any.whl", id="direct-url"),
        pytest.param("tomli; python_version >= '3.11'", id="marker"),
    ],
)
def test_pep508_dependency_forms(tox_project: ToxProjectCreator, dependency: str) -> None:
    script: Final[str] = f"# /// script\n# dependencies = {json.dumps([dependency])}\n# ///\nprint('ok')\n"
    result, execute_calls = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_success()
    assert str(Requirement(dependency)) in [
        argument
        for call in execute_calls.call_args_list
        if "install" in call[0][3].run_id
        for argument in call[0][3].cmd
    ]


def test_missing_script_file(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": _tox_ini()}).run("r", "-e", "check", "--discover", sys.executable)
    result.assert_failed()
    assert "script file not found" in result.out


def test_base_python_rejected(tox_project: ToxProjectCreator) -> None:
    script = f'# /// script\n# requires-python = ">={_py_ver()}"\n# ///\n'
    result, _ = _run(
        tox_project,
        {"tox.ini": _tox_ini("base_python = python3"), "check.py": script},
    )
    result.assert_failed()
    assert "cannot set base_python" in result.out


def test_script_path_outside_tox_root_rejected(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": _tox_ini_with_script("../escape.py")})
    result = proj.run("r", "-e", "check", "--discover", sys.executable)
    result.assert_failed()
    assert "escapes tox_root" in result.out


def _tox_ini_with_script(script_value: str) -> str:
    return f"[testenv:check]\nrunner = virtualenv-pep-723\nscript = {script_value}\n"


def test_script_path_traversal_via_dot_dot_rejected(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": _tox_ini_with_script("subdir/../../etc/passwd")})
    result = proj.run("r", "-e", "check", "--discover", sys.executable)
    result.assert_failed()
    assert "escapes tox_root" in result.out


def test_script_file_too_large_rejected(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    proj = tox_project({"tox.ini": _tox_ini(), "check.py": "# /// script\n# dependencies = []\n# ///\nprint('ok')\n"})
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    mocker.patch("tox.tox_env.python.pep723._MAX_SCRIPT_BYTES", 1)
    result = proj.run("r", "-e", "check", "--discover", sys.executable)
    result.assert_failed()
    assert "exceeds the 1 byte limit" in result.out


@pytest.mark.parametrize(
    "line",
    [
        pytest.param('#requires-python = ">=99.0"', id="no-space-requires-python"),
        pytest.param('#dependencies = ["setuptools"]', id="no-space-dependencies"),
        pytest.param('## dependencies = ["setuptools"]', id="double-hash"),
        pytest.param('# requires-python = ">=99.0"\n#dependencies = ["setuptools"]', id="mixed-lines"),
        pytest.param('# requires-python = ">=99.0"\n', id="blank-line"),
        pytest.param('# requires-python = ">=99.0"\n  ', id="whitespace-only-line"),
    ],
)
def test_invalid_content_line_is_not_metadata(tox_project: ToxProjectCreator, line: str) -> None:
    result, execute_calls = _run(
        tox_project,
        {"tox.ini": _tox_ini(), "check.py": f"# /// script\n{line}\n# ///\nprint('ok')\n"},
    )
    result.assert_success()
    assert not any("install" in call[0][3].run_id for call in execute_calls.call_args_list)


def test_metadata_honored_with_bare_hash_line(tox_project: ToxProjectCreator) -> None:
    result, _ = _run(
        tox_project,
        {"tox.ini": _tox_ini(), "check.py": '# /// script\n#\n# requires-python = ">=99.0"\n# ///\nprint("ok")\n'},
    )
    result.assert_failed()
    assert "does not satisfy requires-python" in result.out


@pytest.mark.parametrize(
    "script",
    [
        pytest.param(
            '# /// script\n# ///\n\n# /// script\n# requires-python = ">=99.0"\n# ///\n',
            id="empty-first",
        ),
        pytest.param(
            '# /// script\n# requires-python = ">=99.0"\n# ///\n\n# /// script\n# ///\n',
            id="empty-second",
        ),
    ],
)
def test_duplicate_script_metadata_with_empty_block(tox_project: ToxProjectCreator, script: str) -> None:
    result, _ = _run(tox_project, {"tox.ini": _tox_ini(), "check.py": script})
    result.assert_failed()
    assert "multiple [script] metadata blocks" in result.out


@pytest.mark.parametrize(
    "value",
    [
        pytest.param('"not a specifier"', id="invalid-specifier"),
        pytest.param("42", id="non-string"),
    ],
)
def test_invalid_requires_python_reports_metadata_error(tox_project: ToxProjectCreator, value: str) -> None:
    result, _ = _run(
        tox_project,
        {"tox.ini": _tox_ini(), "check.py": f'# /// script\n# requires-python = {value}\n# ///\nprint("ok")\n'},
    )
    result.assert_failed()
    assert "invalid inline script metadata" in result.out
    assert "requires-python" in result.out


def test_metadata_honored_with_bom(tox_project: ToxProjectCreator) -> None:
    # A UTF-8 BOM (common Windows editor artifact) must not silently disable the metadata block.
    script = dedent("""\
        # /// script
        # requires-python = ">=99.0"
        # ///
        print("ok")
    """)
    tox_toml = dedent("""\
        [env.check]
        runner = "virtualenv-pep-723"
        script = "check.py"
    """)
    result, _ = _run(tox_project, {"tox.toml": tox_toml, "check.py": f"\ufeff{script}"})
    result.assert_failed()
    assert "does not satisfy requires-python" in result.out
