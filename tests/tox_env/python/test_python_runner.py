from __future__ import annotations

import json
import re
import sys
import sysconfig
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from packaging.requirements import Requirement

from tox.config.sets import EnvConfigSet
from tox.journal import EnvJournal
from tox.tox_env.errors import Fail
from tox.tox_env.package import PathPackage
from tox.tox_env.python.dependency_groups import resolve
from tox.tox_env.python.extras import resolve_extras_static
from tox.tox_env.python.runner import PythonRun
from tox.tox_env.python.virtual_env.package.cmd_builder import VenvCmdBuilder
from tox.tox_env.python.virtual_env.package.pyproject import Pep517VirtualEnvPackager

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from pytest_mock import MockerFixture

    from tox.pytest import ToxProject, ToxProjectCreator


def test_deps_config_path_req(tox_project: ToxProjectCreator) -> None:
    project = tox_project(
        {
            "tox.ini": "[testenv:py]\ndeps =-rpath.txt\n -r {toxinidir}{/}path2.txt\n pytest",
            "path.txt": "alpha",
            "path2.txt": "beta",
        },
    )
    result = project.run("c", "-e", "py")
    result.assert_success()
    deps = result.state.conf.get_env("py")["deps"]
    assert deps.unroll() == ([], ["alpha", "beta", "pytest"])
    assert deps.as_root_args == ["pytest", "-r", "path.txt", "-r", str(project.path / "path2.txt")]
    assert str(deps) == f"-r {project.path / 'tox.ini'}"


def test_journal_package_empty() -> None:
    journal = EnvJournal(enabled=True, name="a")

    PythonRun._handle_journal_package(journal, [])  # ruff:ignore[private-member-access]  # internal state

    content = journal.content
    assert content == {}


def test_journal_one_wheel_file(tmp_path: Path) -> None:
    wheel = tmp_path / "a.whl"
    wheel.write_bytes(b"magical")
    journal = EnvJournal(enabled=True, name="a")

    PythonRun._handle_journal_package(  # ruff:ignore[private-member-access]  # internal state
        journal, [PathPackage(wheel)]
    )

    content = journal.content
    assert content == {
        "installpkg": {
            "basename": "a.whl",
            "sha256": "0ce2d4c7087733c06b1087b28db95e114d7caeb515b841c6cdec8960cf884654",
            "type": "file",
        },
    }


def test_journal_multiple_wheel_file(tmp_path: Path) -> None:
    wheel_1 = tmp_path / "a.whl"
    wheel_1.write_bytes(b"magical")
    wheel_2 = tmp_path / "b.whl"
    wheel_2.write_bytes(b"magic")
    journal = EnvJournal(enabled=True, name="a")

    PythonRun._handle_journal_package(  # ruff:ignore[private-member-access]  # internal state
        journal, [PathPackage(wheel_1), PathPackage(wheel_2)]
    )

    content = journal.content
    assert content == {
        "installpkg": [
            {
                "basename": "a.whl",
                "sha256": "0ce2d4c7087733c06b1087b28db95e114d7caeb515b841c6cdec8960cf884654",
                "type": "file",
            },
            {
                "basename": "b.whl",
                "sha256": "3be7a505483c0050243c5cbad4700da13925aa4137a55e9e33efd8bc4d05850f",
                "type": "file",
            },
        ],
    }


def test_journal_package_dir(tmp_path: Path) -> None:
    journal = EnvJournal(enabled=True, name="a")

    PythonRun._handle_journal_package(  # ruff:ignore[private-member-access]  # internal state
        journal, [PathPackage(tmp_path)]
    )

    content = journal.content
    assert content == {
        "installpkg": {
            "basename": tmp_path.name,
            "type": "dir",
        },
    }


def test_package_temp_dir_view(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=wheel"})
    result = project.run(
        "r",
        "-vv",
        "-e",
        "py",
        "--root",
        str(demo_pkg_inline),
        "--workdir",
        str(project.path / ".tox"),
    )
    result.assert_success()
    wheel_name = "demo_pkg_inline-1.0.0-py3-none-any.whl"
    session_path = Path(".tmp") / "package" / "1" / wheel_name
    msg = f" D package {session_path} copied to {Path('.pkg') / 'dist' / wheel_name} ({project.path / '.tox'}) "
    assert msg in result.out
    assert f" D delete package {project.path / '.tox' / session_path}" in result.out


@pytest.mark.parametrize(
    ("extra", "used_extra"),
    [
        pytest.param("d_oc", "d-oc", id="d-underscore-oc-d-dash-oc"),
        pytest.param("d-oc", "d-oc", id="d-dash-oc-d-dash-oc"),
        pytest.param("d.oc", "d-oc", id="d-dot-oc-d-dash-oc"),
    ],
)
def test_extras_are_normalized(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    extra: str,
    used_extra: str,
) -> None:
    project = tox_project({"tox.ini": f"[testenv]\nextras={extra}"})
    result = project.run(
        "c",
        "-e",
        "py",
        "--root",
        str(demo_pkg_inline),
        "--workdir",
        str(project.path / ".tox"),
        "-k",
        "extras",
    )
    result.assert_success()
    assert result.out == f"[testenv:py]\nextras = {used_extra}\n"


@pytest.mark.parametrize(
    ("config", "cli", "expected"),
    [
        pytest.param("false", "true", True, id="false-true-true"),
        pytest.param("true", "false", False, id="true-false-false"),
        pytest.param("false", "config", False, id="false-config-false"),
        pytest.param("true", "config", True, id="true-config-true"),
    ],
)
def test_config_skip_missing_interpreters(
    tox_project: ToxProjectCreator,
    config: str,
    cli: str,
    expected: bool,
) -> None:
    py_ver = ".".join(str(i) for i in sys.version_info[0:2])
    project = tox_project({"tox.ini": f"[tox]\nenvlist=py4,py{py_ver}\nskip_missing_interpreters={config}"})
    result = project.run(f"--skip-missing-interpreters={cli}")
    assert (result.code == 0) is expected


def test_missing_interpreter_skips_again_on_next_run(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nenvlist=py4,py\nskip_missing_interpreters=true\n[testenv]\npackage=skip"})
    project.run("r", "--notest").assert_success()

    result = project.run("r", "--notest")

    result.assert_success()
    assert "py4: skipped because could not find python interpreter" in result.out


def test_skip_missing_interpreters_default_is_false(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.toml": 'env_list = ["py4"]'}).run()
    assert result.code == 1


_SYS_PY_VER: Final[str] = "".join(str(i) for i in sys.version_info[0:2]) + (
    "t" if sysconfig.get_config_var("Py_GIL_DISABLED") == 1 else ""
)


@pytest.mark.parametrize(
    ("skip", "env_args", "retcode"),
    [
        pytest.param(
            "true",
            ["-e", f"py{_SYS_PY_VER}"],
            0,
            id="true-f-quote-py-open-underscore-sys-underscore-py-underscore-ver-close-quote-0",
        ),
        pytest.param(
            "false",
            ["-e", f"py{_SYS_PY_VER}"],
            0,
            id="false-f-quote-py-open-underscore-sys-underscore-py-underscore-ver-close-quote-0",
        ),
        pytest.param("true", ["-e", "py31"], 1, id="true-py31-1"),
        pytest.param("false", ["-e", "py31"], 1, id="false-py31-1"),
        pytest.param("true", [], 0, id="true-none-0"),
        pytest.param("false", [], 1, id="false-none-1"),
    ],
)
def test_skip_missing_interpreters_specified_env(
    tox_project: ToxProjectCreator,
    skip: str,
    env_args: list[str],
    retcode: int,
) -> None:
    project = tox_project({"tox.ini": f"[tox]\nenvlist=py31,py{_SYS_PY_VER}\n[testenv]\nusedevelop=true"})
    result = project.run(f"--skip-missing-interpreters={skip}", *env_args)
    assert result.code == retcode


@pytest.mark.parametrize(
    ("files", "args", "expected_code"),
    [
        pytest.param(
            {
                "tox.ini": (
                    "[tox]\nenvlist=py31,py{py_ver}\nskip_missing_interpreters=false\n"
                    "[testenv:py31]\nskip_missing_interpreters=true\n"
                ),
            },
            [],
            0,
            id="env-true-overrides-global-false",
        ),
        pytest.param(
            {
                "tox.ini": (
                    "[tox]\nenvlist=py31\nskip_missing_interpreters=true\n"
                    "[testenv:py31]\nskip_missing_interpreters=false\n"
                ),
            },
            [],
            1,
            id="env-false-overrides-global-true",
        ),
        pytest.param(
            {
                "tox.ini": (
                    "[tox]\nenvlist=py31\nskip_missing_interpreters=false\n"
                    "[testenv:py31]\nskip_missing_interpreters=false\n"
                ),
            },
            ["--skip-missing-interpreters=true"],
            1,
            id="cli-does-not-override-env",
        ),
        pytest.param(
            {"tox.ini": "[tox]\nenvlist=py31,py{py_ver}\nskip_missing_interpreters=true\n"},
            [],
            0,
            id="unset-falls-back-to-global",
        ),
        pytest.param(
            {
                "tox.toml": """
                    env_list = ["py31"]
                    skip_missing_interpreters = true
                    [env.py31]
                    skip_missing_interpreters = false
                """,
            },
            [],
            1,
            id="toml-env-false-overrides-global-true",
        ),
    ],
)
def test_per_env_skip_missing_interpreters(
    tox_project: ToxProjectCreator, py_ver: str, files: dict[str, str], args: list[str], expected_code: int
) -> None:
    rendered = {name: content.format(py_ver=py_ver) for name, content in files.items()}
    assert tox_project(rendered).run(*args).code == expected_code


@pytest.fixture
def py_ver() -> str:
    return ".".join(str(i) for i in sys.version_info[0:2])


@pytest.fixture
def pip_install() -> list[str]:
    return ["python", "-I", "-m", "pip", "install"]


@pytest.fixture
def install_calls(tox_project: ToxProjectCreator) -> Callable[[dict[str, str]], list[tuple[str, str, list[str]]]]:
    def _run(files: dict[str, str]) -> list[tuple[str, str, list[str]]]:
        project = tox_project(files)
        execute_calls = project.patch_execute()
        project.run("r", "-e", "py").assert_success()
        return [(i[0][0].conf.name, i[0][3].run_id, i[0][3].cmd) for i in execute_calls.call_args_list]

    return _run


@pytest.fixture
def failed_output(tox_project: ToxProjectCreator) -> Callable[[dict[str, str]], str]:
    def _run(files: dict[str, str]) -> str:
        result = tox_project(files).run("r", "-e", "py")
        result.assert_failed()
        return result.out

    return _run


@pytest.mark.parametrize(
    ("dependency_groups", "pyproject", "requirements"),
    [
        pytest.param(
            ["test"],
            """
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
            ]
            """,
            ["furo>=2024.8.6", "sphinx>=8.0.2"],
            id="single",
        ),
        pytest.param(
            ["test"],
            """
            [project]
            name = "demo_pkg"

            [project.optional-dependencies]
            extra1 = ["extra_pkg>=1.0"]
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
              "demo_pkg[extra1]",
            ]
            """,
            ["extra_pkg>=1.0", "furo>=2024.8.6", "sphinx>=8.0.2"],
            id="extras",
        ),
        pytest.param(
            ["test"],
            """
            [project]
            name = "demo_pkg"

            [project.optional-dependencies]
            extra1 = ["extra_pkg>=1.0"]
            extra2 = ["demo_pkg[extra1]"]
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
              "demo_pkg[extra2]",
            ]
            """,
            ["extra_pkg>=1.0", "furo>=2024.8.6", "sphinx>=8.0.2"],
            id="nested-extras",
        ),
        pytest.param(
            ["test"],
            """
            [project]
            name = "demo_pkg"

            [project.optional-dependencies]
            extra1 = ["extra_pkg>=1.0"]
            extra2 = ["extra_pkg2>=1.0"]
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
              "demo_pkg[extra1,extra2]",
            ]
            """,
            ["extra_pkg2>=1.0", "extra_pkg>=1.0", "furo>=2024.8.6", "sphinx>=8.0.2"],
            id="double-extras",
        ),
        pytest.param(
            ["test"],
            """
            [project]
            name = "demo_pkg"

            [project.optional-dependencies]
            extra1 = ["extra_pkg>=1.0"]
            extra2 = ["extra_pkg2>=1.0", "demo_pkg[extra1]"]
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
              "demo_pkg[extra1,extra2]",
            ]
            """,
            ["extra_pkg2>=1.0", "extra_pkg>=1.0", "furo>=2024.8.6", "sphinx>=8.0.2"],
            id="duplicate-extras",
        ),
        pytest.param(
            ["test", "type"],
            """
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
            ]
            type = [
              "furo>=2024.8.6",
              "mypy>=1",
            ]
            """,
            ["furo>=2024.8.6", "mypy>=1", "sphinx>=8.0.2"],
            id="multiple-groups",
        ),
        pytest.param(
            ["test", "type"],
            """
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
              "sphinx>=8.0.2",
            ]
            "friendly.Bard" = [
                "bard-song",
            ]
            type = [
              {include-group = "test"},
              {include-group = "FrIeNdLy-._.-bArD"},
              "mypy>=1",
            ]
            """,
            ["bard-song", "furo>=2024.8.6", "mypy>=1", "sphinx>=8.0.2"],
            id="include-group",
        ),
    ],
)
def test_dependency_groups_install(
    install_calls: Callable[[dict[str, str]], list[tuple[str, str, list[str]]]],
    pip_install: list[str],
    dependency_groups: list[str],
    pyproject: str,
    requirements: list[str],
) -> None:
    files = {
        "tox.toml": f"[env_run_base]\nskip_install = true\ndependency_groups = {json.dumps(dependency_groups)}\n",
        "pyproject.toml": pyproject,
    }
    assert install_calls(files) == [("py", "install_dependency-groups", [*pip_install, *requirements])]


def test_recreate_after_removing_last_dependency_group(tox_project: ToxProjectCreator) -> None:
    config = '[env_run_base]\npackage = "skip"\ndependency_groups = ["test"]\n'
    project = tox_project({
        "tox.toml": config,
        "pyproject.toml": '[dependency-groups]\ntest = ["example-package"]\n',
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r", "-e", "py").assert_success()

    (project.path / "tox.toml").write_text(config.replace('["test"]', "[]"), encoding="utf-8")
    result = project.run("r", "-e", "py")
    result.assert_success()
    assert "recreate env because dependencies removed: example-package" in result.out


@pytest.mark.parametrize(
    ("project_name", "requirement_name", "extra_name", "requested_extra"),
    [
        pytest.param("demo-pkg", "demo-pkg", "extra_1", "extra-1", id="extra-key"),
        pytest.param("demo-pkg", "demo_pkg", "extra-1", "extra-1", id="requirement-name"),
        pytest.param("Demo_Pkg", "demo-pkg", "extra-1", "extra-1", id="project-name"),
        pytest.param("demo-pkg", "demo-pkg", "extra-1", "EXTRA_1", id="requested-extra"),
        pytest.param("Demo._Pkg", "DEMO--PKG", "Extra._1", "EXTRA--1", id="mixed-separators"),
    ],
)
def test_dependency_groups_extra_names(
    tox_project: ToxProjectCreator,
    project_name: str,
    requirement_name: str,
    extra_name: str,
    requested_extra: str,
) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
            [project]
            name = "{project_name}"
            [project.optional-dependencies]
            "{extra_name}" = ["extra-pkg>=1.0"]
            [dependency-groups]
            test = ["{requirement_name}[{requested_extra}]", "other-pkg[EXTRA_1]>=2"]
        """,
    })
    assert resolve(project.path, {"test"}) == {Requirement("extra-pkg>=1.0"), Requirement("other-pkg[EXTRA_1]>=2")}


def test_dependency_groups_nested_extra_names(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": """
            [project]
            name = "Demo_Pkg"
            [project.optional-dependencies]
            Extra_1 = ["first>=1", "DEMO.PKG[Extra_2]"]
            Extra_2 = ["second>=2", "demo--pkg[EXTRA.1]"]
            [dependency-groups]
            test = ["demo-pkg[extra-1,EXTRA_2]"]
        """,
    })
    assert resolve(project.path, {"test"}) == {Requirement("first>=1"), Requirement("second>=2")}


@pytest.mark.parametrize(
    "group",
    [
        pytest.param('["demo[a]", "demo[c]"]', id="separate-requirements"),
        pytest.param('["demo[a,c]"]', id="multiple-extras"),
    ],
)
def test_dependency_groups_stable_cycle_requirements(tox_project: ToxProjectCreator, group: str) -> None:
    project = tox_project({
        "pyproject.toml": f"""
            [project]
            name = "demo"
            [project.optional-dependencies]
            a = ["leaf", "demo[b]; os_name == 'nt'"]
            b = ["demo[a]; python_version >= '3.10'"]
            c = ["demo[b]; os_name == 'nt'"]
            [dependency-groups]
            test = {group}
        """,
    })
    assert resolve(project.path, {"test"}) == {Requirement("leaf")}


@pytest.mark.parametrize(
    ("extras", "group", "expected"),
    [
        pytest.param(
            """
            dev = ["first>=1", "second>=2; sys_platform == 'win32'", "demo-pkg[extra]; python_version >= '3.10'"]
            extra = ["third>=3"]
            """,
            """["demo-pkg[dev]; python_version < '3.0'", "fourth>=4; os_name == 'nt'"]""",
            {
                "first>=1; python_version < '3.0'",
                "second>=2; python_version < '3.0' and sys_platform == 'win32'",
                "third>=3; python_version < '3.0' and python_version >= '3.10'",
                "fourth>=4; os_name == 'nt'",
            },
            id="nested",
        ),
        pytest.param(
            'dev = ["first>=1"]',
            """["demo-pkg[dev]; sys_platform == 'win32'", "demo-pkg[dev]; sys_platform == 'linux'"]""",
            {"first>=1; sys_platform == 'win32'", "first>=1; sys_platform == 'linux'"},
            id="same-extra-two-markers",
        ),
        pytest.param(
            """
            one = ["first>=1", "demo-pkg[two]; python_version >= '3.10'"]
            two = ["second>=2", "demo-pkg[one]; python_version >= '3.10'"]
            """,
            """["demo-pkg[one]; sys_platform == 'win32'"]""",
            {
                "first>=1; sys_platform == 'win32'",
                "second>=2; python_version >= '3.10' and sys_platform == 'win32'",
            },
            id="cycle",
        ),
    ],
)
def test_dependency_groups_extra_keeps_self_reference_marker(
    tox_project: ToxProjectCreator, extras: str, group: str, expected: set[str]
) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
            [project]
            name = "demo-pkg"
            [project.optional-dependencies]
            {extras}
            [dependency-groups]
            test = {group}
        """,
    })
    assert resolve(project.path, {"test"}) == {Requirement(requirement) for requirement in expected}


@pytest.mark.parametrize(
    ("group", "expected"),
    [
        pytest.param('["demo-pkg==1.0", "second>=2"]', {"demo-pkg==1.0", "second>=2"}, id="version"),
        pytest.param('["demo-pkg>=0"]', {"demo-pkg>=0"}, id="version-checkout-satisfies"),
        pytest.param(
            '["Demo_Pkg @ https://example.com/demo_pkg-1.0-py3-none-any.whl#sha256=abc"]',
            {"Demo_Pkg @ https://example.com/demo_pkg-1.0-py3-none-any.whl#sha256=abc"},
            id="url",
        ),
        pytest.param('["demo-pkg[dev]==1.0"]', {"demo-pkg[dev]==1.0"}, id="version-with-extra"),
        pytest.param(
            """["demo-pkg[pinned]; sys_platform == 'win32'"]""",
            {"demo-pkg==1.0; sys_platform == 'win32' and python_version >= '3.10'"},
            id="through-extra",
        ),
        pytest.param('["demo-pkg", "demo-pkg[dev]"]', {"first>=1"}, id="self-reference"),
    ],
)
def test_dependency_groups_keeps_release_of_project(
    tox_project: ToxProjectCreator, group: str, expected: set[str]
) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
            [project]
            name = "demo-pkg"
            [project.optional-dependencies]
            dev = ["first>=1"]
            pinned = ["demo-pkg==1.0; python_version >= '3.10'"]
            [dependency-groups]
            test = {group}
        """,
    })
    assert resolve(project.path, {"test"}) == {Requirement(requirement) for requirement in expected}


def test_dependency_groups_pyproject_with_utf8_bom(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({"pyproject.toml": '\ufeff[dependency-groups]\ntest = ["first>=1"]\n'})
    assert resolve(project.path, {"test"}) == {Requirement("first>=1")}


@pytest.mark.parametrize(
    ("requirements", "message"),
    [
        pytest.param(
            '["demo_pkg[missing]"]',
            r"extra 'missing' not found in \[project\.optional-dependencies\] of .*pyproject\.toml",
            id="missing-extra",
        ),
        pytest.param('["not a requirement"]', "'not a requirement' is not valid requirement", id="invalid-requirement"),
    ],
)
def test_dependency_groups_extra_errors(tox_project: ToxProjectCreator, requirements: str, message: str) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
            [project]
            name = "demo-pkg"
            [project.optional-dependencies]
            Extra_1 = {requirements}
            [dependency-groups]
            test = ["DEMO_PKG[extra-1]"]
        """,
    })
    with pytest.raises(Fail, match=message):
        resolve(project.path, {"test"})


@pytest.mark.parametrize(
    ("item", "prefix"),
    [
        pytest.param(
            '"demo @ https://user:secret@example.com/demo.whl ; python_version <"', "https:", id="invalid-marker"
        ),
        pytest.param('{ url = "https://user:secret@example.com/demo.whl" }', "https:", id="invalid-table"),
        pytest.param('"-i//user:secret@example.com/demo.whl"', "-i", id="attached-index-url"),
        pytest.param('"-f//user:secret@example.com/demo.whl"', "-f", id="attached-find-links"),
        pytest.param('"-qf//user:secret@example.com/demo.whl"', "-qf", id="grouped-find-links"),
        pytest.param('"-r//user:secret@example.com/demo.whl"', "-r", id="attached-requirement"),
        pytest.param('"-c//user:secret@example.com/demo.whl"', "-c", id="attached-constraint"),
        pytest.param(r'{ url = "a\n//user:secret@example.com/demo.whl" }', "", id="relative-url-after-line-feed"),
    ],
)
def test_dependency_group_error_masks_url_credentials(tmp_path: Path, item: str, prefix: str) -> None:
    (tmp_path / "pyproject.toml").write_text(f"[dependency-groups]\ntest = [{item}]\n", encoding="utf-8")
    with pytest.raises(Fail) as context:
        resolve(tmp_path, {"test"})
    message = str(context.value)
    assert f"{prefix}//***********@example.com/demo.whl" in message
    assert "secret" not in message


@pytest.mark.parametrize(
    ("dynamic", "message"),
    [
        pytest.param(
            '["optional-dependencies"]',
            "cannot expand extra 'testing' in a dependency group: {path} declares optional-dependencies as dynamic."
            " Dependency groups can only expand extras listed in [project.optional-dependencies].",
            id="dynamic-extras",
        ),
        pytest.param(
            '"optional-dependencies"',
            "project.dynamic in {path} does not have the shape the pyproject.toml specification gives it",
            id="mistyped-dynamic",
        ),
    ],
)
def test_dependency_groups_dynamic_extra(tox_project: ToxProjectCreator, dynamic: str, message: str) -> None:
    project: Final[ToxProject] = tox_project({
        "pyproject.toml": f"""
            [project]
            name = "demo-pkg"
            dynamic = {dynamic}
            [dependency-groups]
            test = ["demo-pkg[testing]"]
        """,
    })
    with pytest.raises(Fail, match=re.escape(message.format(path=project.path / "pyproject.toml"))):
        resolve(project.path, {"test"})


@pytest.mark.parametrize(
    ("dependency_groups", "pyproject", "message"),
    [
        pytest.param(
            ["test"],
            "dependency-groups = 1",
            "py: failed with dependency-groups is int instead of table\n",
            id="not-table",
        ),
        pytest.param(
            ["type"],
            """
            [dependency-groups]
            test = [
              "furo>=2024.8.6",
            ]
            """,
            "py: failed with dependency group 'type' not found\n",
            id="missing-group",
        ),
        pytest.param(
            ["test"],
            """
            [project]
            name = "demo_pkg"
            """,
            "py: failed with no dependency groups defined in",
            id="no-table",
        ),
        pytest.param(
            ["tEst"],
            """
            [dependency-groups]
            teSt = 1
            """,
            "py: failed with dependency group 'teSt' is not a list\n",
            id="not-list",
        ),
        pytest.param(
            ["test"],
            """
            [dependency-groups]
            test = [ "whatever --" ]
            """,
            "py: failed with 'whatever --' is not valid requirement due to "
            "Expected semicolon (after name with no version specifier) or end\n    whatever --\n             ^\n",
            id="bad-requirement",
        ),
        pytest.param(
            ["test"],
            """
            [dependency-groups]
            test = [ { magic = "ok" } ]
            """,
            "py: failed with invalid dependency group item: {'magic': 'ok'}\n",
            id="bad-entry",
        ),
        pytest.param(
            ["test"],
            """
            [dependency-groups]
            teSt = [ { include-group = "type" } ]
            tyPe = [ { include-group = "test" } ]
            """,
            "py: failed with Cyclic dependency group include: 'teSt' -> ('teSt', 'tyPe')\n",
            id="cyclic-include",
        ),
        pytest.param(
            ["dev-tools"],
            """
            [dependency-groups]
            dev_tools = ["six"]
            dev-tools = ["seven"]
            """,
            "py: failed with Duplicate dependency group names: dev-tools (dev_tools, dev-tools)\n",
            id="duplicate-group-names",
        ),
        pytest.param(
            ["test"],
            """
            [dependency-groups]
            test = [ { include-group = 123 } ]
            123 = ["six"]
            """,
            "py: failed with invalid dependency group item: {'include-group': 123}\n",
            id="non-str-include-group",
        ),
    ],
)
def test_dependency_groups_errors(
    failed_output: Callable[[dict[str, str]], str], dependency_groups: list[str], pyproject: str, message: str
) -> None:
    files = {
        "tox.toml": f"[env_run_base]\nskip_install = true\ndependency_groups = {json.dumps(dependency_groups)}\n",
        "pyproject.toml": pyproject,
    }
    assert message in failed_output(files)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"[dependency-groups\n", id="invalid-toml"),
        pytest.param(b"\xff\xfe[dependency-groups]\ntest = ['six']\n", id="invalid-utf8"),
    ],
)
def test_dependency_groups_invalid_pyproject(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "pyproject.toml").write_bytes(content)
    with pytest.raises(Fail, match=r"invalid pyproject\.toml at"):
        resolve(tmp_path, {"test"})


def test_dependency_groups_no_pyproject_file(failed_output: Callable[[dict[str, str]], str]) -> None:
    files = {"tox.toml": '[env_run_base]\nskip_install = true\ndependency_groups = ["test"]\n'}
    assert "no pyproject.toml found at" in failed_output(files)


@pytest.mark.parametrize(
    ("env_run_base", "pyproject", "installs"),
    [
        pytest.param(
            "",
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27", "rich>=13"]
            """,
            [("install_package_deps", ["httpx>=0.27", "rich>=13"])],
            id="static",
        ),
        pytest.param(
            'extras = ["docs"]',
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            [project.optional-dependencies]
            docs = ["sphinx>=7", "furo"]
            """,
            [("install_package_deps", ["furo", "httpx>=0.27", "sphinx>=7"])],
            id="extras",
        ),
        pytest.param(
            'extras = ["all"]',
            """
            [project]
            name = "demo"
            version = "1.0"
            [project.optional-dependencies]
            all = ["demo[dev]; python_version < '3.0'"]
            dev = ["six; implementation_name == 'cpython'"]
            """,
            [("install_package_deps", ['six; python_version < "3.0" and implementation_name == "cpython"'])],
            id="self-reference-marker",
        ),
        pytest.param(
            'extras = ["docs", "testing"]',
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            [project.optional-dependencies]
            docs = ["sphinx>=7"]
            testing = ["pytest>=8"]
            """,
            [("install_package_deps", ["httpx>=0.27", "pytest>=8", "sphinx>=7"])],
            id="multiple-extras",
        ),
        pytest.param(
            'extras = ["foo-bar"]',
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            [project.optional-dependencies]
            Foo_Bar = ["sphinx>=7"]
            """,
            [("install_package_deps", ["httpx>=0.27", "sphinx>=7"])],
            id="non-canonical-extra-key",
        ),
        pytest.param(
            'deps = ["coverage[toml]"]',
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            """,
            [("install_deps", ["coverage[toml]"]), ("install_package_deps", ["httpx>=0.27"])],
            id="with-deps",
        ),
        pytest.param(
            'dependency_groups = ["test"]',
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            [dependency-groups]
            test = ["pytest>=8"]
            """,
            [("install_dependency-groups", ["pytest>=8"]), ("install_package_deps", ["httpx>=0.27"])],
            id="with-dependency-groups",
        ),
        pytest.param(
            "",
            """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            [project.optional-dependencies]
            docs = ["sphinx>=7"]
            """,
            [("install_package_deps", ["httpx>=0.27"])],
            id="no-extras-requested",
        ),
    ],
)
def test_deps_only_install(
    install_calls: Callable[[dict[str, str]], list[tuple[str, str, list[str]]]],
    pip_install: list[str],
    env_run_base: str,
    pyproject: str,
    installs: list[tuple[str, list[str]]],
) -> None:
    files = {"tox.toml": f'[env_run_base]\npackage = "deps-only"\n{env_run_base}\n', "pyproject.toml": pyproject}
    assert install_calls(files) == [("py", run_id, [*pip_install, *packages]) for run_id, packages in installs]


def test_deps_only_uses_pkg_env_package_root(tox_project: ToxProjectCreator, pip_install: list[str]) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=deps-only\n[testenv:.pkg]\npackage_root={tox_root}/service",
        "pyproject.toml": '[project]\nname = "workspace"\nversion = "9.9"\ndependencies = ["workspace-dep"]\n',
        "service": {
            "pyproject.toml": '[project]\nname = "service"\nversion = "1.0"\ndependencies = ["service-dep"]\n',
        },
    })
    execute_calls = project.patch_execute()
    project.run("r", "-e", "py").assert_success()

    calls = [(i[0][0].conf.name, i[0][3].run_id, i[0][3].cmd) for i in execute_calls.call_args_list]
    assert calls == [("py", "install_package_deps", [*pip_install, "service-dep"])]


def test_deps_only_unknown_extra(tox_project: ToxProjectCreator) -> None:
    project = tox_project(
        {
            "tox.toml": """
            [env_run_base]
            package = "deps-only"
            extras = ["nonexistent"]
            """,
            "pyproject.toml": """
            [project]
            name = "demo"
            version = "1.0"
            dependencies = ["httpx>=0.27"]
            [project.optional-dependencies]
            docs = ["sphinx>=7"]
            """,
        },
    )
    result = project.run("r", "-e", "py")

    result.assert_failed()
    assert "extras not found for package demo: nonexistent (available: docs)" in result.out


def test_deps_only_fallback_no_project_table(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "deps-only"\n'})
    execute_calls = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = project.run("r", "-e", "py", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"))

    result.assert_success()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    pkg_calls = [c for c in found_calls if c[0] == "py" and "package_deps" in c[1]]
    assert pkg_calls == []


@pytest.mark.parametrize(
    ("setting", "pkg_type"),
    [
        pytest.param("skip_install = true", "skip", id="skip_install"),
        pytest.param('package = "skip"', "skip", id="skip"),
        pytest.param('package = "deps-only"', "deps-only", id="deps-only"),
    ],
)
def test_recreate_after_dropping_package(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, setting: str, pkg_type: str
) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "wheel"\n'})
    execute_calls = project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    args = ("r", "-e", "py", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"))
    project.run(*args).assert_success()
    assert "install_package" in [call[0][3].run_id for call in execute_calls.call_args_list]

    (project.path / "tox.toml").write_text(f"[env_run_base]\n{setting}\n", encoding="utf-8")
    first, second = project.run(*args), project.run(*args)

    first.assert_success()
    assert f"py: recreate env because package changed to {pkg_type}\n" in first.out
    second.assert_success()
    assert "recreate env" not in second.out


def test_recreate_after_dropping_package_installed_by_plugin(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path
) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "wheel"\n'})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    args = ("r", "-e", "py", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"))
    project.run(*args).assert_success()
    # tox-uv records the project it installs itself under package rather than package_deps
    info = project.path / ".tox" / "py" / ".tox-info.json"
    record = json.loads(info.read_text(encoding="utf-8"))
    record["RunToxEnv"]["package"] = record["RunToxEnv"].pop("package_deps")
    info.write_text(json.dumps(record), encoding="utf-8")

    (project.path / "tox.toml").write_text('[env_run_base]\npackage = "skip"\n', encoding="utf-8")
    result = project.run(*args)

    result.assert_success()
    assert "py: recreate env because package changed to skip\n" in result.out


def test_recreate_after_dropping_deps_only(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": '[env_run_base]\npackage = "deps-only"\n',
        "pyproject.toml": '[project]\nname = "demo"\nversion = "1.0"\ndependencies = ["example-package"]\n',
    })
    execute_calls = project.patch_execute()
    project.run("r", "-e", "py").assert_success()
    assert [call[0][3].run_id for call in execute_calls.call_args_list] == ["install_package_deps"]

    (project.path / "tox.toml").write_text("[env_run_base]\nskip_install = true\n", encoding="utf-8")
    result = project.run("r", "-e", "py")

    result.assert_success()
    assert "py: recreate env because package changed to skip\n" in result.out


@pytest.mark.parametrize(
    ("setting", "flags"),
    [
        pytest.param('package = "sdist"', (), id="sdist"),
        pytest.param('package = "editable"', (), id="editable"),
        pytest.param("skip_install = true", ("--skip-env-install",), id="skip-env-install"),
        pytest.param("skip_install = true", ("--skip-pkg-install",), id="skip-pkg-install"),
        pytest.param('package = "deps-only"', ("--pkg-only",), id="pkg-only"),
    ],
)
def test_keep_env_with_package(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, setting: str, flags: tuple[str, ...]
) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "wheel"\n'})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    args = ("r", "-e", "py", "--root", str(demo_pkg_inline), "--workdir", str(project.path / ".tox"))
    project.run(*args).assert_success()

    (project.path / "tox.toml").write_text(f"[env_run_base]\n{setting}\n", encoding="utf-8")
    result = project.run(*args, *flags)

    result.assert_success()
    assert "recreate env" not in result.out


def test_resolve_extras_static_no_pyproject(tmp_path: Path) -> None:
    assert resolve_extras_static(tmp_path, set()) is None


def test_resolve_extras_static_pyproject_with_utf8_bom(tmp_path: Path) -> None:
    content = b'\xef\xbb\xbf[project]\nname = "demo"\nversion = "1.0"\ndependencies = ["first>=1"]\n'
    (tmp_path / "pyproject.toml").write_bytes(content)
    assert resolve_extras_static(tmp_path, set()) == [Requirement("first>=1")]


@pytest.mark.parametrize(
    ("pyproject", "extras"),
    [
        pytest.param('[build-system]\nrequires = ["setuptools"]', set(), id="no-project-table"),
        pytest.param('[project]\nname = "demo"\nversion = "1.0"\ndynamic = ["dependencies"]', set(), id="dynamic-deps"),
        pytest.param(
            '[project]\nname = "demo"\nversion = "1.0"\ndynamic = ["optional-dependencies"]',
            {"docs"},
            id="dynamic-optional-deps",
        ),
    ],
)
def test_resolve_extras_static_cannot_resolve(tmp_path: Path, pyproject: str, extras: set[str]) -> None:
    (tmp_path / "pyproject.toml").write_text(pyproject)
    assert resolve_extras_static(tmp_path, extras) is None


@pytest.mark.parametrize(
    "project",
    [
        pytest.param('project = "demo"', id="project-not-table"),
        pytest.param("[project]\nname = 123", id="name-not-str"),
        pytest.param('[project]\ndynamic = "dependencies"', id="dynamic-not-list"),
        pytest.param("[project]\ndynamic = [1]", id="dynamic-item-not-str"),
        pytest.param('[project]\ndependencies = "requests"', id="dependencies-not-list"),
        pytest.param("[project]\ndependencies = [123]", id="dependencies-item-not-str"),
        pytest.param('[project]\ndependencies = ["bad ==="]', id="dependencies-bad-req"),
        pytest.param("[project]\noptional-dependencies = []", id="optional-not-table"),
        pytest.param('[project]\noptional-dependencies = {docs = "sphinx"}', id="optional-not-list"),
        pytest.param('[project]\noptional-dependencies = {docs = ["bad ==="]}', id="optional-bad-req"),
    ],
)
def test_resolve_extras_static_leaves_mistyped_field_to_backend(tmp_path: Path, project: str) -> None:
    (tmp_path / "pyproject.toml").write_text(project)
    assert resolve_extras_static(tmp_path, {"docs"}) is None


@pytest.mark.parametrize(
    ("project", "field"),
    [
        pytest.param('project = "demo"', "project", id="project-not-table"),
        pytest.param("[project]\nname = 123", "project.name", id="name-not-str"),
        pytest.param(
            '[project]\nname = "demo"\noptional-dependencies = []',
            "project.optional-dependencies",
            id="optional-not-table",
        ),
        pytest.param(
            '[project]\nname = "demo"\noptional-dependencies = {Docs = "sphinx"}',
            "project.optional-dependencies.Docs",
            id="requested-extra-not-list",
        ),
    ],
)
def test_dependency_groups_mistyped_project_field(tmp_path: Path, project: str, field: str) -> None:
    (tmp_path / "pyproject.toml").write_text(f'{project}\n[dependency-groups]\ntest = ["demo[docs]"]\n')
    with pytest.raises(Fail, match=rf"^{re.escape(field)} in .* does not have the shape"):
        resolve(tmp_path, {"test"})


# tox reads the name and extras only for a group that references the project, and only the extras it asks for
@pytest.mark.parametrize(
    ("project", "groups"),
    [
        pytest.param('name = "demo"\ndependencies = "requests"', 'test = ["six"]', id="dependencies-not-list"),
        pytest.param('name = "demo"\noptional-dependencies = []', 'test = ["six"]', id="optional-not-table"),
        pytest.param('name = "demo"\noptional-dependencies = {docs = "x"}', 'test = ["six"]', id="optional-not-list"),
        pytest.param('name = "demo"\noptional-dependencies = {docs = ["bad ==="]}', 'test = ["six"]', id="bad-req"),
        pytest.param('name = "demo"\noptional-dependencies = "x"', 'test = ["demo", "six"]', id="self-ref-no-extras"),
        pytest.param("name = []", 'test = ["six"]', id="name-empty-list"),
        pytest.param("name = false", 'test = ["six"]', id="name-false"),
        pytest.param("name = 0", 'test = ["six"]', id="name-zero"),
        pytest.param(
            'name = "demo"\noptional-dependencies = {docs = ["six"], bad = "y"}',
            'base = ["demo[docs]"]\ntest = [{include-group = "base"}]',
            id="unrequested-extra-not-list",
        ),
    ],
)
def test_dependency_groups_ignores_unread_mistyped_field(tmp_path: Path, project: str, groups: str) -> None:
    (tmp_path / "pyproject.toml").write_text(f"[project]\n{project}\n[dependency-groups]\n{groups}\n")
    assert resolve(tmp_path, {"test"}) == {Requirement("six")}


def test_resolve_extras_static_dynamic_optional_deps_without_extras(tmp_path: Path) -> None:
    content = (
        '[project]\nname = "demo"\nversion = "1.0"\ndynamic = ["optional-dependencies"]\ndependencies = ["first>=1"]\n'
    )
    (tmp_path / "pyproject.toml").write_text(content)
    assert resolve_extras_static(tmp_path, set()) == [Requirement("first>=1")]


# kept after test-pruning defense (do not re-nominate): making VenvCmdBuilder.load_deps_for_env return []
# fails only this test across the whole suite, nothing end-to-end covers the sdist-metadata delegation
def test_cmd_builder_load_deps_for_env(mocker: MockerFixture) -> None:
    builder = mocker.create_autospec(VenvCmdBuilder, instance=True)
    mock_meta_env = mocker.create_autospec(Pep517VirtualEnvPackager, instance=True)
    mock_meta_env.load_deps_for_env.return_value = [Requirement("requests>=2")]
    builder._sdist_meta_tox_env = mock_meta_env  # ruff:ignore[private-member-access]  # internal state
    mock_conf = mocker.create_autospec(EnvConfigSet, instance=True)

    result = VenvCmdBuilder.load_deps_for_env(builder, mock_conf)

    assert result == [Requirement("requests>=2")]
    mock_meta_env.load_deps_for_env.assert_called_once_with(mock_conf)
