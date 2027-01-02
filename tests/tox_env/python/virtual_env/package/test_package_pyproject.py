from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

import pytest
from packaging.version import Version
from pyproject_api import BackendFailed
from pyproject_api import __version__ as pyproject_api_version

from tox.execute.local_sub_process import LocalSubprocessExecuteStatus
from tox.tox_env.python.virtual_env.package import pyproject as pyproject_pkg
from tox.tox_env.python.virtual_env.package.pyproject import Pep517VirtualEnvFrontend, ToxBackendFailed

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome


@pytest.mark.parametrize(
    "pkg_type",
    ["editable-legacy", "editable", "sdist", "sdist-wheel", "wheel"],
)
def test_tox_ini_package_type_valid(tox_project: ToxProjectCreator, pkg_type: str) -> None:
    proj = tox_project({"tox.ini": f"[testenv]\npackage={pkg_type}", "pyproject.toml": ""})
    result = proj.run("c", "-k", "package_tox_env_type")
    result.assert_success()
    res = result.env_conf("py")["package"]
    assert res == pkg_type
    got_type = result.env_conf("py")["package_tox_env_type"]
    assert got_type == "virtualenv-pep-517"


def test_tox_ini_package_type_invalid(tox_project: ToxProjectCreator) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=bad", "pyproject.toml": ""})
    result = proj.run("c", "-k", "package_tox_env_type")
    result.assert_failed()
    msg = (
        " invalid package config type bad requested,"
        " must be one of wheel, sdist, sdist-wheel, editable, editable-legacy, deps-only, skip"
    )
    assert msg in result.out


def test_get_package_deps_different_extras(pkg_with_extras_project: Path, tox_project: ToxProjectCreator) -> None:
    ini = "[testenv:a]\npackage=editable-legacy\nextras=docs\n[testenv:b]\npackage=sdist\nextras=format"
    proj = tox_project({"tox.ini": ini})
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--root", str(pkg_with_extras_project), "-e", "a,b").assert_success()
    installs = {
        i[0][0].conf.name: i[0][3].cmd[5:]
        for i in execute_calls.call_args_list
        if i[0][3].run_id.startswith("install_package_deps")
    }
    assert installs == {
        "a": [
            "colorama>=0.4.6",
            "platformdirs>=4.3.8",
            "setuptools",
            "sphinx-rtd-theme<1,>=0.4.3",
            "sphinx>=3",
        ],
        "b": ["black>=3", "colorama>=0.4.6", "flake8", "platformdirs>=4.3.8"],
    }


def test_root_setter_no_frontend_rebuild_when_unbuilt(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, mocker: MockerFixture, tmp_path: Path
) -> None:
    # Swapping root before a frontend exists must not build a throwaway one for the old root.
    ini = f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage=wheel\nwheel_build_env=.pkg"
    proj = tox_project({"tox.ini": ini, "pyproject.toml": ""})
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "--notest")
    result.assert_success()

    pkg = cast("pyproject_pkg.Pep517VenvPackager", result.state.envs[".pkg"])
    pkg._frontend_ = None  # no frontend built yet
    spy = mocker.spy(pyproject_pkg, "Pep517VirtualEnvFrontend")

    pkg.root = tmp_path

    spy.assert_not_called()
    assert pkg._root == tmp_path  # ruff:ignore[private-member-access]  # internal state


@pytest.mark.parametrize(
    ("package", "pyproject", "reason"),
    [
        pytest.param(
            package,
            "[project\nname = 'demo'\n",
            "Expected ']' at the end of a table declaration (at line 1, column 9)",
            id=f"toml-{package}",
        )
        for package in ("wheel", "sdist", "deps-only")
    ]
    + [
        pytest.param(
            "wheel", "build-system = 'x'\n", "build-system must be a table, got 'x'", id="build-system-scalar"
        ),
        pytest.param(
            "sdist",
            "[build-system]\nrequires = 'setuptools'\n",
            "build-system.requires must be a list of strings, got 'setuptools'",
            id="requires-scalar",
        ),
        pytest.param(
            "wheel",
            "[build-system]\nrequires = ['not a req!!']\n",
            "Expected semicolon (after name with no version specifier) or end",
            id="requires-invalid",
        ),
    ],
)
def test_invalid_pyproject_fails_cleanly(
    tox_project: ToxProjectCreator, package: str, pyproject: str, reason: str
) -> None:
    project = tox_project({
        "tox.ini": f"[testenv]\npackage={package}\n[testenv:.pkg]\npackage_root=pkg",
        "pkg": {"pyproject.toml": pyproject},
    })

    result = project.run("r", "-e", "py")

    result.assert_failed(code=1)
    assert "Traceback" not in result.out
    assert (
        f"py: failed with invalid pyproject.toml at {project.path / 'pkg' / 'pyproject.toml'}: {reason}" in result.out
    )


@pytest.fixture
def separated_backend_project(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> ToxProject:
    folder = f"app{os.pathsep}release"
    return tox_project({
        "tox.ini": f"[testenv]\npackage=wheel\n[testenv:.pkg]\npackage_root={{tox_root}}/{folder}",
        folder: {
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text(encoding="utf-8"),
            "build.py": (demo_pkg_inline / "build.py").read_text(encoding="utf-8"),
        },
    })


@pytest.mark.skipif(Version(pyproject_api_version) < Version("1.13"), reason="requires backend path list support")
def test_package_backend_under_path_separator(separated_backend_project: ToxProject) -> None:
    separated_backend_project.run("r", "--notest").assert_success()
    assert list(separated_backend_project.path.rglob("demo_pkg_inline-1.0.0.dist-info"))


def test_package_backend_under_path_separator_older_frontend(
    separated_backend_project: ToxProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pyproject_pkg, "pyproject_api_version", "1.12.7")

    result = separated_backend_project.run("r", "--notest")

    result.assert_failed(code=1)
    path = separated_backend_project.path / f"app{os.pathsep}release"
    assert f"backend-path {str(path)!r} contains the path separator {os.pathsep!r}" in result.out
    assert "Upgrade pyproject-api to 1.13 or later in the environment running tox." in result.out


def test_package_root_via_testenv(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    ini = f"[testenv]\npackage=wheel\nwheel_build_env=.pkg\npackage_root={demo_pkg_inline}"
    proj = tox_project({"tox.ini": ini, "pyproject.toml": ""})
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()


@pytest.mark.parametrize(
    ("key", "path"),
    [
        pytest.param("package_root", "b", id="package-root"),
        pytest.param("meta_dir", "m", id="metadata"),
        pytest.param("pkg_dir", "d", id="distribution"),
    ],
)
def test_package_dirs_are_relative_to_conf(tox_project: ToxProjectCreator, key: str, path: str) -> None:
    ini: Final[str] = (
        "[tox]\npackage_root=a\n[testenv]\npackage=wheel\n[testenv:.pkg]\npackage_root=b\nmeta_dir=m\npkg_dir=d"
    )
    proj: Final[ToxProject] = tox_project({"tox.ini": ini})
    result: Final[ToxRunOutcome] = proj.run("c", "-e", "py,.pkg", "-c", proj.path.name, from_cwd=proj.path.parent)
    result.assert_success()
    assert result.env_conf(".pkg")[key] == proj.path / path


def _symlink_to(link: Path, target: Path) -> None:
    link.symlink_to(target, target_is_directory=True)


def _junction_to(link: Path, target: Path) -> None:
    subprocess.run(
        [os.environ["COMSPEC"], "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
    )


@pytest.mark.parametrize(
    ("create_link", "is_symlink"),
    [
        pytest.param(
            _symlink_to,
            True,
            id="symlink",
            marks=pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows"),
        ),
        pytest.param(
            _junction_to,
            False,
            id="junction",
            marks=pytest.mark.skipif(os.name != "nt", reason="junctions require Windows"),
        ),
    ],
)
def test_meta_dir_link_fails_without_touching_target(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    tmp_path: Path,
    create_link: LinkCreator,
    is_symlink: bool,
) -> None:
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    project: Final[ToxProject] = tox_project({
        "tox.ini": f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage=wheel\nwheel_build_env=.pkg",
    })
    meta_dir: Final[Path] = project.path / ".tox" / ".pkg" / ".meta"
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r", "--notest").assert_success()
    meta_dir.rename(meta_dir.with_name("saved-meta"))
    create_link(meta_dir, outside)
    assert meta_dir.is_symlink() is is_symlink

    result: Final[ToxRunOutcome] = project.run("r", "--notest")

    result.assert_failed()
    assert "is a link where the package metadata should live" in result.out
    assert [(entry.name, entry.read_text()) for entry in outside.iterdir()] == [("keep", "keep")]


def test_meta_dir_creates_missing_parents(nested_meta_project: ToxProject) -> None:
    nested_meta_project.run("r", "--notest").assert_success()

    assert (nested_meta_project.path / "out" / "meta" / "demo_pkg_inline-1.0.0.dist-info" / "METADATA").is_file()


@pytest.mark.parametrize("blocked", [pytest.param("out/meta", id="metadata"), pytest.param("out", id="parent")])
def test_meta_dir_blocked_by_file(nested_meta_project: ToxProject, blocked: str) -> None:
    blocker = nested_meta_project.path / blocked
    blocker.parent.mkdir(exist_ok=True)
    blocker.write_text("in the way")

    result = nested_meta_project.run("r", "--notest")

    result.assert_failed(code=1)
    meta_dir = nested_meta_project.path / "out" / "meta"
    assert f"cannot create the metadata directory {meta_dir}: a file is in the way" in result.out
    assert blocker.read_text() == "in the way"


@pytest.fixture
def nested_meta_project(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> ToxProject:
    project = tox_project({
        "tox.ini": f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage=wheel\nwheel_build_env=.pkg\n"
        "[testenv:.pkg]\nmeta_dir={tox_root}/out/meta\n",
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    return project


@pytest.mark.parametrize(
    "create_link",
    [
        pytest.param(
            _symlink_to,
            id="symlink",
            marks=pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows"),
        ),
        pytest.param(
            _junction_to, id="junction", marks=pytest.mark.skipif(os.name != "nt", reason="junctions require Windows")
        ),
    ],
)
def test_meta_dir_link_above_fails_without_touching_target(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, tmp_path: Path, create_link: LinkCreator
) -> None:
    outside: Final[Path] = tmp_path / "outside"
    (outside / "meta").mkdir(parents=True)
    (outside / "meta" / "keep").write_text("keep")
    project: Final[ToxProject] = tox_project({
        "tox.ini": (
            f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage=wheel\nwheel_build_env=.pkg\n"
            "[testenv:.pkg]\nmeta_dir={tox_root}/out/meta"
        ),
    })
    link: Final[Path] = project.path / "out"
    create_link(link, outside)
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result: Final[ToxRunOutcome] = project.run("r", "--notest")

    result.assert_failed()
    assert f"{link} is a link where this environment should keep its files" in result.out
    assert [(entry.name, entry.read_text()) for entry in (outside / "meta").iterdir()] == [("keep", "keep")]


@pytest.mark.parametrize(
    "create_link",
    [
        pytest.param(
            _symlink_to,
            id="symlink",
            marks=pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows"),
        ),
        pytest.param(
            _junction_to, id="junction", marks=pytest.mark.skipif(os.name != "nt", reason="junctions require Windows")
        ),
    ],
)
@pytest.mark.parametrize(
    ("package", "pkg_dir", "link"),
    [
        pytest.param("sdist", "{env_dir}/dist", ".tox/.pkg/dist", id="default-sdist"),
        pytest.param("wheel", "{env_dir}/dist", ".tox/.pkg/dist", id="default-wheel"),
        pytest.param("sdist-wheel", "{env_dir}/dist", ".tox/.pkg/dist", id="default-sdist-wheel"),
        pytest.param("wheel", "{tox_root}/artifacts/dist", "artifacts/dist", id="custom"),
        pytest.param("wheel", "{tox_root}/artifacts/dist", "artifacts", id="above-custom"),
    ],
)
def test_pkg_dir_link_fails_without_touching_target(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    tmp_path: Path,
    create_link: LinkCreator,
    package: str,
    pkg_dir: str,
    link: str,
) -> None:
    outside: Final[Path] = tmp_path / "outside"
    (outside / "dist").mkdir(parents=True)
    (outside / "keep").write_text("keep")
    project: Final[ToxProject] = tox_project({
        "tox.ini": (
            f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage={package}\nwheel_build_env=.pkg\n"
            f"[testenv:.pkg]\npkg_dir={pkg_dir}"
        ),
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r", "--notest").assert_success()
    (project.path / link).rename(project.path / "previous-artifacts")
    create_link(project.path / link, outside)

    result: Final[ToxRunOutcome] = project.run("r", "--notest")

    result.assert_failed()
    assert f"{project.path / link} is a link on the path where the built package should live" in result.out
    assert sorted(path.relative_to(outside).as_posix() for path in outside.rglob("*")) == ["dist", "keep"]


@pytest.mark.parametrize(
    ("link", "pkg_dir"),
    [
        pytest.param("p/.tox", "{env_dir}/dist", id="linked-work-dir"),
        pytest.param("linked", "{tox_root}/../linked/dist", id="outside-tox-root"),
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows")
def test_pkg_dir_behind_user_link_outside_project_builds(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, tmp_path: Path, link: str, pkg_dir: str
) -> None:
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / link).parent.mkdir(exist_ok=True)
    (tmp_path / link).symlink_to(outside, target_is_directory=True)
    project: Final[ToxProject] = tox_project({
        "tox.ini": (
            f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage=wheel\nwheel_build_env=.pkg\n"
            f"[testenv:.pkg]\npkg_dir={pkg_dir}"
        ),
    })
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    project.run("r", "--notest").assert_success()

    assert [path.name for path in outside.rglob("*.whl")] == ["demo_pkg_inline-1.0.0-py3-none-any.whl"]


class LinkCreator(Protocol):
    def __call__(self, link: Path, target: Path) -> None: ...


def test_core_package_root_is_relative_to_conf(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[tox]\npackage_root=a\n[testenv]\npackage=wheel"})
    result: Final[ToxRunOutcome] = project.run("c", "-e", "py", "-c", project.path.name, from_cwd=project.path.parent)
    result.assert_success()
    assert result.state.conf.core["package_root"] == project.path / "a"


def test_static_package_deps_use_pkg_env_package_root(package_root_project: ToxProject) -> None:
    package_root_project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result: Final[ToxRunOutcome] = package_root_project.run("r", "--notest")
    result.assert_success()
    assert [line for line in result.out.splitlines() if line.startswith("py: install_package_deps>")] == [
        "py: install_package_deps> python -I -m pip install service-dep"
    ]


@pytest.fixture
def package_root_project(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> ToxProject:
    return tox_project({
        "tox.ini": "[testenv]\npackage=wheel\nwheel_build_env=.pkg\n[testenv:.pkg]\npackage_root={tox_root}/service",
        "pyproject.toml": '[project]\nname = "workspace"\nversion = "9.9"\ndependencies = ["workspace-dep"]\n',
        "service": {
            "build.py": (demo_pkg_inline / "build.py").read_text(encoding="utf-8"),
            "pyproject.toml": (
                '[build-system]\nrequires = []\nbuild-backend = "build"\nbackend-path = ["."]\n'
                '[project]\nname = "service"\nversion = "1.0"\ndependencies = ["service-dep"]\n'
            ),
        },
    })


@pytest.mark.parametrize(
    ("name", "expected"),
    [pytest.param("project", str, id="plain"), pytest.param("project[1]", Path.as_uri, id="brackets")],
)
def test_editable_legacy_installs_pkg_env_package_root(
    package_root_project: ToxProject, name: str, expected: Callable[[Path], str]
) -> None:
    root = (package_root_project.path / "service").rename(package_root_project.path / name)
    (package_root_project.path / "tox.ini").write_text(
        f"[testenv]\npackage=editable-legacy\n[testenv:.pkg]\npackage_root={{tox_root}}/{name}", encoding="utf-8"
    )
    calls = package_root_project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    package_root_project.run("r", "--notest").assert_success()
    assert [call.args[3].cmd[-2:] for call in calls.call_args_list if call.args[3].run_id == "install_package"] == [
        ["-e", expected(root)]
    ]


@pytest.mark.parametrize(
    ("conf", "extra", "deps"),
    [
        pytest.param("[project]\ndependencies=['B', 'A']", "", ["A", "B"], id="deps"),
        pytest.param(
            "[project]\ndependencies=['A']\noptional-dependencies.alpha=['B']\noptional-dependencies.beta=['C']",
            "alpha",
            ["A", "B"],
            id="deps_with_one_extra",
        ),
        pytest.param(
            "[project]\ndependencies=['A']\noptional-dependencies.alpha=['B']\noptional-dependencies.beta=['C']",
            "alpha,beta",
            ["A", "B", "C"],
            id="deps_with_two_extra",
        ),
        pytest.param(
            "[project]\ndependencies=['A']\noptional-dependencies.Foo_Bar=['B']",
            "foo-bar",
            ["A", "B"],
            id="deps_with_non_normalized_extra_name",
        ),
        pytest.param(
            "[project]\ndependencies=['A']\noptional-dependencies.alpha=[]",
            "alpha",
            ["A"],
            id="deps_with_empty_extra",
        ),
        pytest.param(
            "[project]\ndependencies=['A']\ndynamic=['optional-dependencies']",
            "",
            ["A"],
            id="deps_with_dynamic_optional_no_extra",
        ),
        pytest.param(
            dedent(
                """
                [project]
                name='foo'
                dependencies=['foo[alpha]']
                optional-dependencies.alpha=['A']""",
            ),
            "",
            ["A"],
            id="deps_reference_extra",
        ),
        pytest.param(
            dedent(
                """
                [project]
                name='foo'
                dependencies=['A']
                optional-dependencies.alpha=['B']
                optional-dependencies.beta=['foo[alpha]']""",
            ),
            "beta",
            ["A", "B"],
            id="deps_with_recursive_extra",
        ),
        pytest.param(
            dedent(
                """
                [project]
                name='foo'
                dependencies=['A']
                optional-dependencies.alpha=['B']
                optional-dependencies.beta=['foo[alpha]']
                optional-dependencies.delta=['foo[beta]', 'D']""",
            ),
            "delta",
            ["A", "B", "D"],
            id="deps_with_two_recursive_extra",
        ),
        pytest.param(
            dedent(
                """
                [project]
                name='foo'
                optional-dependencies.alpha=['foo[beta]', 'A']
                optional-dependencies.beta=['foo[alpha]', 'B']""",
            ),
            "alpha",
            ["A", "B"],
            id="deps_with_circular_recursive_extra",
        ),
    ],
)
def test_pyproject_deps_from_static(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    conf: str,
    extra: str,
    deps: list[str],
) -> None:
    toml = f"{(demo_pkg_inline / 'pyproject.toml').read_text()}{conf}"
    proj = tox_project({"tox.ini": f"[testenv]\nextras={extra}", "pyproject.toml": toml}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    assert found_calls == [
        (".pkg", "_optional_hooks"),
        (".pkg", "get_requires_for_build_sdist"),
        (".pkg", "build_sdist"),
        ("py", "install_package_deps"),
        ("py", "install_package"),
        (".pkg", "_exit"),
    ]

    expected_args = ["python", "-I", "-m", "pip", "install", *deps]
    args = execute_calls.call_args_list[-3][0][3].cmd
    assert expected_args == args


def test_pyproject_no_deps_static(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    toml = f"{(demo_pkg_inline / 'pyproject.toml').read_text()}[project]"
    proj = tox_project({"tox.ini": "[testenv]\nextras=", "pyproject.toml": toml}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    assert found_calls == [
        (".pkg", "_optional_hooks"),
        (".pkg", "get_requires_for_build_sdist"),
        (".pkg", "build_sdist"),
        ("py", "install_package"),
        (".pkg", "_exit"),
    ]


def test_wheel_build_ignores_metadata_from_previous_run(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, mocker: MockerFixture
) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=wheel\nwheel_build_env=.pkg"}, base=demo_pkg_inline)
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    project.run("r", "--notest").assert_success()
    metadata_dir = project.path / ".tox" / ".pkg" / ".meta"
    assert any(metadata_dir.iterdir())

    pyproject = project.path / "pyproject.toml"
    pyproject.write_text(f"{pyproject.read_text()}\n[project]\nname='demo-pkg-inline'\ndependencies=[]\n")
    build_wheel = mocker.spy(Pep517VirtualEnvFrontend, "build_wheel")
    project.run("r", "--notest").assert_success()

    assert build_wheel.call_args.kwargs["metadata_directory"] is None


def test_pyproject_invalid_extra_static(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    conf = "[project]\nname='demo'\ndependencies=['A']\noptional-dependencies.alpha=['B']"
    toml = f"{(demo_pkg_inline / 'pyproject.toml').read_text()}{conf}"
    proj = tox_project({"tox.ini": "[testenv]\nextras=typo", "pyproject.toml": toml}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "--notest")
    result.assert_failed()
    assert "extras not found for package demo: typo (available: alpha)" in result.out


def test_pyproject_invalid_extra_no_optional_deps(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    conf = "[project]\nname='demo'"
    toml = f"{(demo_pkg_inline / 'pyproject.toml').read_text()}{conf}"
    proj = tox_project({"tox.ini": "[testenv]\nextras=alpha", "pyproject.toml": toml}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "--notest")
    result.assert_failed()
    assert "extras not found for package demo: alpha (available: none)" in result.out


@pytest.mark.parametrize(
    ("metadata", "dynamic", "extra", "deps"),
    [
        pytest.param("Requires-Dist: A", "['dependencies']", "", ["A"], id="deps"),
        pytest.param(
            "Provides-Extra: alpha\nRequires-Dist: A\nRequires-Dist: B;extra=='alpha'",
            "['dependencies']",
            "alpha",
            ["A", "B"],
            id="deps_extra",
        ),
        pytest.param(
            "Provides-Extra: alpha\nRequires-Dist: A\nRequires-Dist: B;extra=='alpha'",
            "['optional-dependencies']",
            "alpha",
            ["A", "B"],
            id="deps_extra_dynamic_opt",
        ),
        pytest.param(
            "Provides-Extra: alpha\nRequires-Dist: A\nRequires-Dist: B;'alpha'==extra",
            "['optional-dependencies']",
            "alpha",
            ["A", "B"],
            id="deps_extra_reversed_marker",
        ),
    ],
)
def test_pyproject_deps_static_with_dynamic(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    monkeypatch: pytest.MonkeyPatch,
    metadata: str,
    dynamic: str,
    extra: str,
    deps: list[str],
) -> None:
    monkeypatch.setenv("METADATA_EXTRA", metadata)
    toml = f"{(demo_pkg_inline / 'pyproject.toml').read_text()}[project]\ndynamic={dynamic}"
    ini = f"[testenv]\nextras={extra}\n[testenv:.pkg]\npass_env=METADATA_EXTRA"
    proj = tox_project({"tox.ini": ini, "pyproject.toml": toml}, base=demo_pkg_inline)

    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    expected_calls = [
        (".pkg", "_optional_hooks"),
        (".pkg", "get_requires_for_build_sdist"),
        (".pkg", "get_requires_for_build_wheel"),
        (".pkg", "build_wheel"),
        (".pkg", "build_sdist"),
        ("py", "install_package_deps"),
        ("py", "install_package"),
        (".pkg", "_exit"),
    ]
    assert found_calls == expected_calls

    args = execute_calls.call_args_list[-3][0][3].cmd
    assert args == ["python", "-I", "-m", "pip", "install", *deps]


def test_invalid_metadata_requirement_masks_url(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    ini = "[testenv:.pkg]\nset_env = METADATA_EXTRA=Requires-Dist: demo @ https://ci:demo@example.invalid/pkg invalid"
    project = tox_project({"tox.ini": ini}, base=demo_pkg_inline)
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = project.run("r", "--notest")
    result.assert_failed()
    assert "invalid Requires-Dist" in result.out
    assert "ci:demo" not in result.out


@pytest.mark.parametrize("package", ["wheel", "sdist", "sdist-wheel", "editable", "editable-legacy"])
def test_install_rejects_incompatible_self_requirement(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, package: str
) -> None:
    project = tox_project(
        {
            "tox.ini": (
                f"[testenv]\npackage = {package}\nset_env =\n  PIP_NO_INDEX=1\n  BACKEND_HAS_EDITABLE=1\n"
                "[testenv:.pkg]\nset_env =\n  BACKEND_HAS_EDITABLE=1\n"
                "  METADATA_EXTRA=Requires-Dist: demo-pkg-inline>=2"
            )
        },
        base=demo_pkg_inline,
    )
    result = project.run("r", "-e", "py", "--notest")
    result.assert_failed()
    assert "local package demo-pkg-inline 1.0.0 does not satisfy its own requirement demo-pkg-inline>=2" in result.out


@pytest.mark.parametrize("inactive_pin", ["demo-pkg-inline>=1", "demo-pkg-inline>=2"])
def test_install_satisfies_self_requirement_offline(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, inactive_pin: str
) -> None:
    metadata = (
        '[project]\nname = "demo-pkg-inline"\nversion = "1.0.0"\n'
        'dependencies = ["Demo_Pkg_Inline[inner]==1.0.0"]\n'
        "[project.optional-dependencies]\ninner = [\"demo-pkg-inline[never]; python_version < '2'\"]\n"
        f'never = ["{inactive_pin}"]'
    )
    project = tox_project(
        {
            "pyproject.toml": (demo_pkg_inline / "pyproject.toml").read_text() + metadata,
            "tox.ini": "[testenv]\npackage=wheel\nset_env=PIP_NO_INDEX=1\ncommands=python -c 'import demo_pkg_inline'",
        },
        base=demo_pkg_inline,
    )
    project.run("r", "-e", "py").assert_success()


def test_legacy_sdist_checks_backend_version(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    project = tox_project(
        {
            "tox.ini": "[testenv]\npackage=sdist\n[testenv:.pkg]\n"
            "set_env=METADATA_EXTRA=Requires-Dist: demo-pkg-inline>=2",
            "build.py": (demo_pkg_inline / "build.py")
            .read_text()
            .replace('f"{name}-{version}.tar.gz"', '"legacy.tar.gz"'),
        },
        base=demo_pkg_inline,
    )
    result = project.run("r", "-e", "py", "--notest")
    result.assert_failed()
    assert "local package demo-pkg-inline 1.0.0 does not satisfy its own requirement demo-pkg-inline>=2" in result.out


def test_base_self_requirement_selects_dynamic_extra(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "METADATA_EXTRA",
        "Requires-Dist: demo-pkg-inline[docs]\nProvides-Extra: docs\n"
        "Requires-Dist: demo-pkg-inline>=2; extra == 'docs'",
    )
    project = tox_project(
        {
            "pyproject.toml": (
                f"{(demo_pkg_inline / 'pyproject.toml').read_text()}[project]\n"
                'name = "demo-pkg-inline"\ndependencies = ["demo-pkg-inline[docs]"]\n'
                'dynamic = ["optional-dependencies", "version"]'
            ),
            "tox.ini": "[testenv]\npackage=wheel\n[testenv:.pkg]\npass_env=METADATA_EXTRA",
        },
        base=demo_pkg_inline,
    )
    result = project.run("r", "-e", "py", "--notest")
    result.assert_failed()
    assert "local package demo-pkg-inline 1.0.0 does not satisfy its own requirement demo-pkg-inline>=2" in result.out


def test_pyproject_no_build_editable_fallback(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.ini": "[tox]\nenv_list=a,b"}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "-e", "a,b", "--notest", "--develop")
    result.assert_success()
    warning = (
        ".pkg: package config for a, b is editable, however the build backend build does not support PEP-660, "
        "falling back to editable-legacy - change your configuration to it"
    )
    assert warning in result.out.splitlines()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    expected_calls = [
        (".pkg", "_optional_hooks"),
        (".pkg", "get_requires_for_build_wheel"),
        (".pkg", "build_wheel"),
        (".pkg", "get_requires_for_build_sdist"),
        ("a", "install_package"),
        ("b", "install_package"),
        (".pkg", "_exit"),
    ]
    assert found_calls == expected_calls


@pytest.mark.parametrize("package", ["sdist", "sdist-wheel", "wheel", "editable"])
def test_pep517_pkg_env_rejects_deps(tox_project: ToxProjectCreator, demo_pkg_setuptools: Path, package: str) -> None:
    proj = tox_project({"tox.ini": f"[testenv]\npackage={package}\n[pkgenv]\ndeps = A"}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "--notest")
    result.assert_failed()
    assert "does not support the deps configuration" in result.out


def test_pep517_pkg_env_allows_deps_for_editable_legacy(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=editable-legacy\n[pkgenv]\ndeps = A"}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "--notest")
    result.assert_success()
    assert "does not support the deps configuration" not in result.out


def test_pep517_pkg_env_rejects_deps_via_testenv(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=sdist\n[testenv:.pkg]\ndeps = B"}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "--notest")
    result.assert_failed()
    assert "does not support the deps configuration" in result.out


def test_pyproject_build_editable_and_wheel(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    # test that build wheel and build editable are cached separately

    ini = """
    [testenv:.pkg]
    set_env= BACKEND_HAS_EDITABLE=1
    [testenv:a,b]
    package = editable
    [testenv:c,d]
    package = wheel
    """
    proj = tox_project({"tox.ini": ini}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r", "-e", "a,b,c,d", "--notest", "--workdir", str(proj.path / ".tox")).assert_success()
    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    assert found_calls == [
        (".pkg", "_optional_hooks"),
        (".pkg", "get_requires_for_build_wheel"),
        (".pkg", "build_editable"),
        ("a", "install_package"),
        ("b", "install_package"),
        (".pkg", "build_wheel"),
        ("c", "install_package"),
        ("d", "install_package"),
        (".pkg", "_exit"),
    ]


def test_pyproject_config_settings_sdist(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
    mocker: MockerFixture,
) -> None:
    ini = """
    [tox]
    env_list = sdist

    [testenv]
    wheel_build_env = .pkg
    package = sdist

    [testenv:.pkg]
    config_settings_get_requires_for_build_sdist = A = 1
    config_settings_build_sdist = B = 2
    config_settings_get_requires_for_build_wheel = C = 3
    config_settings_prepare_metadata_for_build_wheel = D = 4
    """
    proj = tox_project({"tox.ini": ini}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    write_stdin = mocker.spy(LocalSubprocessExecuteStatus, "write_stdin")

    proj.run("r", "--notest", from_cwd=proj.path).assert_success()

    found = {
        message["cmd"]: message["kwargs"]["config_settings"]
        for message in [json.loads(call[0][1]) for call in write_stdin.call_args_list]
        if not message["cmd"].startswith("_")
    }
    assert found == {
        "build_sdist": {"B": "2"},
        "get_requires_for_build_sdist": {"A": "1"},
        "get_requires_for_build_wheel": {"C": "3"},
        "prepare_metadata_for_build_wheel": {"D": "4"},
    }


def test_pyproject_config_settings_wheel(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
    mocker: MockerFixture,
) -> None:
    ini = """
    [tox]
    env_list = wheel

    [testenv]
    wheel_build_env = .pkg
    package = wheel

    [testenv:.pkg]
    config_settings_get_requires_for_build_wheel = C = 3
    config_settings_prepare_metadata_for_build_wheel = D = 4
    config_settings_build_wheel = E = 5
    """
    proj = tox_project({"tox.ini": ini}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    write_stdin = mocker.spy(LocalSubprocessExecuteStatus, "write_stdin")
    mocker.patch.object(Pep517VirtualEnvFrontend, "_can_skip_prepare", autospec=True, return_value=False)

    proj.run("r", "--notest", from_cwd=proj.path).assert_success()

    found = {
        message["cmd"]: message["kwargs"]["config_settings"]
        for message in [json.loads(call[0][1]) for call in write_stdin.call_args_list]
        if not message["cmd"].startswith("_")
    }
    assert found == {
        "get_requires_for_build_wheel": {"C": "3"},
        "prepare_metadata_for_build_wheel": {"D": "4"},
        "build_wheel": {"E": "5"},
    }


def test_pyproject_config_settings_editable(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
    mocker: MockerFixture,
) -> None:
    ini = """
    [tox]
    env_list = editable

    [testenv:.pkg]
    config_settings_get_requires_for_build_editable = F = 6
    config_settings_prepare_metadata_for_build_editable = G = 7
    config_settings_build_editable = H = 8

    [testenv]
    wheel_build_env = .pkg
    package = editable
    """
    proj = tox_project({"tox.ini": ini}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    write_stdin = mocker.spy(LocalSubprocessExecuteStatus, "write_stdin")
    mocker.patch.object(Pep517VirtualEnvFrontend, "_can_skip_prepare", autospec=True, return_value=False)

    proj.run("r", "--notest", from_cwd=proj.path).assert_success()

    found = {
        message["cmd"]: message["kwargs"]["config_settings"]
        for message in [json.loads(call[0][1]) for call in write_stdin.call_args_list]
        if not message["cmd"].startswith("_")
    }
    assert found == {
        "get_requires_for_build_editable": {"F": "6"},
        "prepare_metadata_for_build_editable": {"G": "7"},
        "build_editable": {"H": "8"},
    }


def test_pyproject_config_settings_editable_legacy(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
    mocker: MockerFixture,
) -> None:
    ini = """
    [tox]
    env_list = editable

    [testenv:.pkg]
    config_settings_get_requires_for_build_sdist = A = 1
    config_settings_get_requires_for_build_wheel = C = 3
    config_settings_prepare_metadata_for_build_wheel = D = 4

    [testenv]
    wheel_build_env = .pkg
    package = editable-legacy
    """
    proj = tox_project({"tox.ini": ini}, base=demo_pkg_setuptools)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    write_stdin = mocker.spy(LocalSubprocessExecuteStatus, "write_stdin")
    mocker.patch.object(Pep517VirtualEnvFrontend, "_can_skip_prepare", autospec=True, return_value=False)

    proj.run("r", "--notest", from_cwd=proj.path).assert_success()

    found = {
        message["cmd"]: message["kwargs"]["config_settings"]
        for message in [json.loads(call[0][1]) for call in write_stdin.call_args_list]
        if not message["cmd"].startswith("_")
    }
    assert found == {
        "get_requires_for_build_sdist": {"A": "1"},
        "get_requires_for_build_wheel": {"C": "3"},
        "prepare_metadata_for_build_wheel": {"D": "4"},
    }


def test_pyproject_config_settings_sdist_passed_to_pip_install(
    tox_project: ToxProjectCreator,
    demo_pkg_setuptools: Path,
    mocker: MockerFixture,
) -> None:
    toml = """
    [tox]
    env_list = ["sdist"]

    [env_run_base]
    wheel_build_env = ".pkg"
    package = "sdist"

    [env.".pkg"]
    config_settings_build_wheel = {X = "y", Z = "w"}
    """
    proj = tox_project({"tox.toml": dedent(toml)}, base=demo_pkg_setuptools)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    mocker.spy(LocalSubprocessExecuteStatus, "write_stdin")

    proj.run("r", "--notest", from_cwd=proj.path).assert_success()

    pip_install_cmds = [i[0][3].cmd for i in execute_calls.call_args_list if i[0][3].run_id == "install_package"]
    assert pip_install_cmds, "expected at least one install_package call"
    cmd = pip_install_cmds[0]
    assert "--config-settings=X=y" in cmd
    assert "--config-settings=Z=w" in cmd


@pytest.mark.integration
@pytest.mark.usefixtures("enable_pip_pypi_access")
def test_pyproject_installpkg_pep517_envs(tox_project: ToxProjectCreator, pkg_with_pdm_backend: Path) -> None:
    # Regression test for #3512
    sdist = pkg_with_pdm_backend / "dist" / "skeleton-0.1.1337.tar.gz"
    tox_ini = """
    [tox]
    envlist = dummy1,dummy2

    [testenv:dummy1]
    commands =
        python -c print(1)

    [testenv:dummy2]
    commands =
        python -c print(42)
    """
    tox_project({"tox.ini": tox_ini}, base=pkg_with_pdm_backend).run("--installpkg", str(sdist)).assert_success()


def test_sdist_wheel_package_type(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=sdist-wheel"}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]

    # The .pkg env builds the sdist
    assert (".pkg", "build_sdist") in found_calls, f"expected .pkg to build_sdist, got {found_calls}"

    # A wheel is built from the extracted sdist (may be in .pkg or a wheel_build_env child)
    wheel_calls = [(i, env, rid) for i, (env, rid) in enumerate(found_calls) if rid == "build_wheel"]
    assert wheel_calls, f"expected build_wheel call, got {found_calls}"

    # The sdist-wheel flow: build_sdist must happen before the final build_wheel
    # (an earlier build_wheel may occur for metadata extraction)
    sdist_idx = found_calls.index((".pkg", "build_sdist"))
    last_wheel_idx = wheel_calls[-1][0]
    assert sdist_idx < last_wheel_idx, f"build_sdist must happen before final build_wheel, got {found_calls}"

    # The final package installed should be a wheel
    install_calls = [(env, rid) for env, rid in found_calls if rid == "install_package"]
    assert install_calls, "expected install_package call"


def test_sdist_wheel_config(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=sdist-wheel"}, base=demo_pkg_inline)
    result = proj.run("c", "-k", "package", "-k", "wheel_build_env")
    result.assert_success()
    res = result.env_conf("py")["package"]
    assert res == "sdist-wheel"
    # wheel_build_env should be present (reusing existing infrastructure)
    build_env = result.env_conf("py")["wheel_build_env"]
    assert build_env  # has a value (name depends on Python version)


def test_sdist_wheel_custom_build_env(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    ini = "[testenv]\npackage=sdist-wheel\nwheel_build_env=.custom-wheel-builder"
    proj = tox_project({"tox.ini": ini}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()

    found_calls = [(i[0][0].conf.name, i[0][3].run_id) for i in execute_calls.call_args_list]
    env_names = {env for env, _ in found_calls}
    assert ".custom-wheel-builder" in env_names, f"expected custom child env name, got {env_names}"


def test_wheel_package_does_not_build_sdist(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=wheel"}, base=demo_pkg_inline)
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    proj.run("r", "--notest").assert_success()
    # Verify that build_sdist was NOT called with plain wheel package type
    call_ids = [i[0][3].run_id for i in execute_calls.call_args_list]
    assert "build_sdist" not in call_ids
    assert "build_wheel" in call_ids


def test_sdist_wheel_rejects_path_traversal(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, mocker: MockerFixture
) -> None:
    proj = tox_project({"tox.ini": "[testenv]\npackage=sdist-wheel"}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    original_build_sdist = Pep517VirtualEnvFrontend.build_sdist

    def _build_malicious_sdist(
        self: Pep517VirtualEnvFrontend,
        *args: Any,
        **kwargs: Any,
    ) -> object:  # simplint: ignore[imprecise-annotation]  # patched backend takes any arguments
        result = original_build_sdist(self, *args, **kwargs)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo(name="../escape.txt")
            info.size = 4
            tar.addfile(info, io.BytesIO(b"evil"))
        result.sdist.write_bytes(buf.getvalue())
        return result

    mocker.patch.object(Pep517VirtualEnvFrontend, "build_sdist", _build_malicious_sdist)
    result = proj.run("r", "--notest")
    result.assert_failed()
    assert "cannot extract tar member '../escape.txt' into" in result.out


def test_config_inspection_does_not_read_pyproject(tox_project: ToxProjectCreator) -> None:
    # Registering the packaging env config must not build the PEP 517 frontend (which reads pyproject.toml).
    project = tox_project({
        "tox.ini": "[testenv]\npackage = wheel\n",
        "pyproject.toml": "[build-system\nbroken toml\n",
    })
    result = project.run("c", "-e", "py", "-k", "env_name")
    result.assert_success()
    assert "[testenv:py]\nenv_name = py\n" in result.out


def test_pyproject_no_build_editable_fallback_from_config(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path
) -> None:
    # The editable-legacy fallback must also work when package=editable comes from configuration (not --develop).
    toml_cfg = dedent("""\
        env_list = ["a", "b"]
        [env_run_base]
        package = "editable"
    """)
    proj = tox_project({"tox.toml": toml_cfg}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "-e", "a,b", "--notest")
    result.assert_success()
    warning = (
        ".pkg: package config for a, b is editable, however the build backend build does not support PEP-660, "
        "falling back to editable-legacy - change your configuration to it"
    )
    assert warning in result.out.splitlines()


def test_pyproject_no_build_editable_fallback_static_meta(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path
) -> None:
    # The fallback must fire even when static metadata delays the missing PEP-660 detection to build time.
    toml = f"{(demo_pkg_inline / 'pyproject.toml').read_text()}[project]\nname='demo'\nversion='1.0'\n"
    toml_cfg = dedent("""\
        env_list = ["a"]
        [env_run_base]
        package = "editable"
    """)
    proj = tox_project({"tox.toml": toml_cfg, "pyproject.toml": toml}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    result = proj.run("r", "-e", "a", "--notest")
    result.assert_success()
    warning = (
        ".pkg: package config for a is editable, however the build backend build does not support PEP-660, "
        "falling back to editable-legacy - change your configuration to it"
    )
    assert warning in result.out.splitlines()


@pytest.mark.parametrize(
    ("package", "extras", "added", "expected"),
    [
        pytest.param("editable", "", [], ["A", "import-hook>=1"], id="editable"),
        pytest.param("editable", "extras=test", [], ["A", "B", "import-hook>=1"], id="editable-with-extra"),
        pytest.param("editable", "", ["Requires-Dist: A>=2"], ["A", "A>=2", "import-hook>=1"], id="constrained-dup"),
        pytest.param("wheel", "", [], ["A"], id="wheel"),
    ],
)
def test_editable_installs_deps_added_by_backend(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    package: str,
    extras: str,
    added: list[str],
    expected: list[str],
) -> None:
    pyproject = (demo_pkg_inline / "pyproject.toml").read_text(encoding="utf-8")
    ini = f"""
    [testenv]
    package = {package}
    wheel_build_env = .pkg
    {extras}
    [testenv:.pkg]
    set_env =
        BACKEND_HAS_EDITABLE = 1
        METADATA_EXTRA = {{env:METADATA_EXTRA}}
    """
    project = (
        '[project]\nname="demo-pkg-inline"\nversion="1.0.0"\ndependencies=["A"]\noptional-dependencies.test=["B"]\n'
    )
    proj = tox_project({"tox.ini": ini, "pyproject.toml": f"{pyproject}\n{project}"}, base=demo_pkg_inline)
    requires = [
        "Provides-Extra: test",
        "Requires-Dist: A",
        'Requires-Dist: B; extra == "test"',
        "Requires-Dist: import-hook>=1",
        *added,
    ]
    proj.monkeypatch.setenv("METADATA_EXTRA", "\n".join(requires))
    execute_calls = proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    proj.run("r", "-e", "py", "--notest").assert_success()

    installs = [i[0][3].cmd for i in execute_calls.call_args_list if i[0][3].run_id == "install_package_deps"]
    assert [cmd[5:] for cmd in installs] == [expected]


def test_editable_reports_invalid_dep_added_by_backend(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    pyproject = (demo_pkg_inline / "pyproject.toml").read_text(encoding="utf-8")
    project = '[project]\nname="demo-pkg-inline"\nversion="1.0.0"\n'
    ini = """
    [testenv]
    package = editable
    wheel_build_env = .pkg
    [testenv:.pkg]
    set_env =
        BACKEND_HAS_EDITABLE = 1
        METADATA_EXTRA = Requires-Dist: import-hook>>1
    """
    proj = tox_project({"tox.ini": ini, "pyproject.toml": f"{pyproject}\n{project}"}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result = proj.run("r", "-e", "py", "--notest")

    result.assert_failed()
    assert "py: failed with could not read the metadata of " in result.out
    assert "import-hook>>1" in result.out


def test_build_wheel_via_sdist_restores_root(tox_project: ToxProjectCreator, demo_pkg_inline: Path) -> None:
    # The sdist-based wheel build must not leave the builder pointed at the extracted sdist tree.
    toml_cfg = dedent("""\
        env_list = ["a"]
        [env_run_base]
        package = "sdist-wheel"
    """)
    proj = tox_project({"tox.toml": toml_cfg}, base=demo_pkg_inline)
    proj.patch_execute(lambda request: 0 if "install" in request.run_id else None)

    result = proj.run("r", "-e", "a", "--notest")

    result.assert_success()
    pkg = cast("pyproject_pkg.Pep517VenvPackager", result.state.envs[".pkg"])
    assert pkg.root == pkg.conf["package_root"]


@pytest.mark.parametrize(
    ("skip", "message"),
    [
        pytest.param(
            "false", "a: failed with could not find python interpreter matching any of the specs python3.99", id="fail"
        ),
        pytest.param(
            "true",
            (
                "a: skipped because could not find python interpreter with spec(s): python3.99 "
                "for package environment .pkg"
            ),
            id="skip",
        ),
    ],
)
def test_pkg_env_missing_interpreter(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path, skip: str, message: str
) -> None:
    toml_cfg = 'env_list = ["a"]\n[env_pkg_base]\nbase_python = ["python3.99"]\n'
    proj = tox_project({"tox.toml": toml_cfg}, base=demo_pkg_inline)

    result = proj.run("r", "-e", "a", "--skip-missing-interpreters", skip)

    result.assert_failed()
    assert message in result.out.splitlines()


def test_backend_failure_survives_copying() -> None:
    failure = ToxBackendFailed(BackendFailed({"code": 1, "exc_type": "ValueError", "exc_msg": "bad"}, "out", "err"))
    restored = copy.deepcopy(failure)
    assert (type(restored), str(restored)) == (ToxBackendFailed, str(failure))
