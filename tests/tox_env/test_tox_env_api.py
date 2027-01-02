from __future__ import annotations

import json
import os
import subprocess
import sys
from shutil import rmtree
from textwrap import dedent
from typing import TYPE_CHECKING, Final

import pytest

from tox.tox_env.api import ToxEnv
from tox.util.path import ensure_cachedir_tag, is_junction

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome

_RECREATE_COMMANDS_TOML: Final[str] = f"""
[env_run_base]
package = "skip"
allowlist_externals = [{json.dumps(sys.executable)}]
recreate_commands = [[{json.dumps(sys.executable)}, "-c", "print(1)"]]
"""


def test_recreate(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip\nrecreate=True"})
    prj.run("r").assert_success()

    result_second = prj.run("r")
    result_second.assert_success()
    assert "remove tox env folder" in result_second.out


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({}, id="missing"),
        pytest.param({".tox-info.json": "{"}, id="truncated"),
        pytest.param({".tox-info.json": "[]"}, id="non-object"),
        pytest.param({".tox-info.json": "{}"}, id="empty-object"),
        pytest.param({".tox-info.json": '{"ToxEnv": {}}'}, id="incomplete-runner"),
        pytest.param({".tox-info.json": '{"ToxEnv": {"type": "VirtualEnvRunner", "name": "py"}}'}, id="no-python"),
    ],
)
@pytest.mark.parametrize("recreate", ["", "recreate=True"])
def test_unrecorded_env_requires_explicit_recreate(
    tox_project: ToxProjectCreator, files: dict[str, str], recreate: str
) -> None:
    project = tox_project({
        "tox.ini": f"[testenv]\npackage=skip\n{recreate}",
        ".tox": {"py": {"notes.txt": "keep", **files}},
    })
    env_dir = project.path / ".tox" / "py"

    result = project.run("r", "--notest")

    result.assert_failed()
    assert f"{env_dir} has no usable .tox-info.json" in result.out
    assert "--recreate" in result.out
    assert (env_dir / "notes.txt").read_text() == "keep"
    project.run("r", "--notest", "--recreate").assert_success()
    assert not (env_dir / "notes.txt").exists()
    assert (env_dir / "pyvenv.cfg").is_file()


def test_env_created_beside_logs_of_moved_env_dir(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[testenv]\npackage=skip\nenv_dir=elsewhere"})
    project.run("r", "--notest").assert_success()
    (project.path / "tox.ini").write_text("[testenv]\npackage=skip")

    project.run("r", "--notest").assert_success()
    assert (project.path / ".tox" / "py" / "pyvenv.cfg").is_file()


@pytest.mark.parametrize(
    ("setting", "files"),
    [
        pytest.param("", {"log": {}, "tmp": {}, "data": {"notes.txt": "keep"}}, id="extra-directory"),
        pytest.param("env_log_dir=logs", {"log": {"notes.txt": "keep"}}, id="log-not-configured"),
        pytest.param("", {"log": "keep"}, id="log-is-file"),
        pytest.param("", {"log": {}, "tmp": {}, "file.lock": ""}, id="lock-in-run-env"),
    ],
)
def test_unrecorded_env_with_logs_keeps_other_files(
    tox_project: ToxProjectCreator, setting: str, files: dict[str, str | dict[str, str]]
) -> None:
    project = tox_project({"tox.ini": f"[testenv]\npackage=skip\n{setting}", ".tox": {"py": files}})
    env_dir = project.path / ".tox" / "py"

    result = project.run("r", "--notest")

    result.assert_failed()
    assert f"{env_dir} has no usable .tox-info.json" in result.out
    assert {path.name for path in env_dir.iterdir()} == files.keys()


def test_disabled_recreate_preserves_unrecorded_env(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=skip\nrecreate=false",
        ".tox": {"py": {"notes.txt": "keep"}},
    })

    result = project.run("r", "--notest", "--recreate")

    result.assert_failed()
    assert "recreation is disabled" in result.out
    assert (project.path / ".tox" / "py" / "notes.txt").read_text() == "keep"


def test_configured_recreate_preserves_unrecorded_package_env(
    tox_project: ToxProjectCreator, demo_pkg_inline: Path
) -> None:
    project = tox_project({
        "tox.ini": (
            f"[tox]\npackage_root={demo_pkg_inline}\n[testenv]\npackage=sdist\n"
            "recreate=true\n[testenv:.pkg]\nrecreate=true"
        ),
        ".tox": {".pkg": {"notes.txt": "keep"}},
    })

    result = project.run("r", "--notest")

    result.assert_failed()
    assert f"{project.path / '.tox' / '.pkg'} has no usable .tox-info.json" in result.out
    assert (project.path / ".tox" / ".pkg" / "notes.txt").read_text() == "keep"


@pytest.fixture(
    params=[
        pytest.param(
            "symlink",
            marks=pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows"),
        ),
        pytest.param("junction", marks=pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")),
    ]
)
def make_link(request: pytest.FixtureRequest) -> Callable[[Path, Path], object]:
    if request.param == "symlink":
        return lambda link, target: link.symlink_to(target, target_is_directory=True)
    return lambda link, target: subprocess.run(
        [os.environ["COMSPEC"], "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
    )


def test_unrecorded_env_with_linked_logs_is_refused(
    tox_project: ToxProjectCreator, make_link: Callable[[Path, Path], object]
) -> None:
    project = tox_project({
        "tox.ini": "[testenv]\npackage=skip",
        ".tox": {"py": {}},
        "outside": {"notes.txt": "keep"},
    })
    env_dir = project.path / ".tox" / "py"
    make_link(env_dir / "log", project.path / "outside")

    result = project.run("r", "--notest")

    result.assert_failed()
    assert f"{env_dir} has no usable .tox-info.json" in result.out
    assert (env_dir / "log" / "notes.txt").read_text() == "keep"


def test_env_link_fails_without_recreate(
    tox_project: ToxProjectCreator, tmp_path: Path, make_link: Callable[[Path, Path], object]
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    env_dir: Final[Path] = project.path / ".tox" / "py"
    env_dir.parent.mkdir()
    make_link(env_dir, outside)

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    assert "is a link where this environment should live" in result.out
    assert (outside / "keep").read_text() == "keep"


@pytest.mark.parametrize(
    ("core", "args", "work_dir"),
    [
        pytest.param("", (), ".tox", id="default"),
        pytest.param("work_dir = a_file", (), "a_file", id="config"),
        pytest.param("", ("--workdir", "a_file"), "a_file", id="cli"),
        pytest.param("", ("--workdir", "a_file/sub"), "a_file/sub", id="cli-under-file"),
    ],
)
def test_work_dir_blocked_by_file(
    tox_project: ToxProjectCreator, core: str, args: tuple[str, ...], work_dir: str
) -> None:
    blocker: Final[str] = work_dir.split("/", maxsplit=1)[0]
    project: Final[ToxProject] = tox_project({"tox.ini": f"[tox]\n{core}\n[testenv]\npackage=skip", blocker: ""})

    result: Final[ToxRunOutcome] = project.run(*args, "r")

    result.assert_failed()
    assert f"cannot create the directory {project.path / work_dir}: a file is in the way" in result.out


def test_package_env_dir_blocked_by_file(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[tox]\nenv_list = py\n", "setup.py": "", ".tox": ""})

    result: Final[ToxRunOutcome] = project.run("l")

    result.assert_failed()
    assert f"cannot create the directory {project.path / '.tox' / '.pkg'}: a file is in the way" in result.out


def test_package_env_junction_skips_directory_and_lock(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    project = tox_project({"tox.ini": "[tox]\nenv_list = py", "setup.py": ""})
    package_env = project.path / ".tox" / ".pkg"
    mocker.patch("tox.tox_env.package.is_junction", autospec=True, side_effect=package_env.__eq__)

    result = project.run("list")

    result.assert_success()
    assert "py" in result.out
    assert not package_env.exists()


def test_env_tmp_dir_holding_a_file_is_reset(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    tmp_dir: Final[Path] = project.path / ".tox" / "py" / "tmp"
    project.run("r", "--notest").assert_success()
    tmp_dir.rmdir()
    tmp_dir.write_text("a file where the temp folder goes")

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_success()
    assert (tmp_dir.is_dir(), list(tmp_dir.iterdir())) == (True, [])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions")
@pytest.mark.parametrize(
    ("files", "args"),
    [
        pytest.param({"tox.ini": "[testenv]\npackage=skip"}, ("r",), id="run"),
        pytest.param({"tox.ini": "[testenv]\npackage=skip"}, ("r", "-r"), id="recreate"),
        pytest.param({"tox.ini": "[tox]\nenv_list = py\n", "setup.py": ""}, ("l",), id="package"),
        pytest.param({"tox.ini": "[tox]\nrequires = tox>=99\n[testenv]\npackage=skip"}, ("r",), id="provision"),
    ],
)
def test_work_dir_changeable_by_other_account(
    tox_project: ToxProjectCreator, tmp_path: Path, files: dict[str, str], args: tuple[str, ...]
) -> None:
    work_dir: Final[Path] = tmp_path / "shared"
    kept: Final[Path] = work_dir / "py" / "kept"
    kept.parent.mkdir(parents=True)
    kept.write_text("")
    work_dir.chmod(0o777)
    project: Final[ToxProject] = tox_project(files)

    result: Final[ToxRunOutcome] = project.run("--workdir", str(work_dir), *args)

    result.assert_failed()
    assert (
        f"directory {work_dir} (owner uid {work_dir.stat().st_uid}, mode 0777) "
        f"can be changed by an account that cannot change {project.path}"
    ) in result.out
    assert [path for path in work_dir.rglob("*") if path.is_file()] == [kept]


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows")
@pytest.mark.parametrize(
    ("command", "expected_success"),
    [pytest.param(("l",), True, id="list"), pytest.param(("r", "--notest"), False, id="run")],
)
def test_package_env_symlink_leaves_target_untouched(
    tox_project: ToxProjectCreator, tmp_path: Path, command: tuple[str, ...], expected_success: bool
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[tox]\nenv_list = py\n[testenv]\ncommands = python -c 'print(1)'",
        "pyproject.toml": '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"',
    })
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    pkg_dir: Final[Path] = project.path / ".tox" / ".pkg"
    pkg_dir.parent.mkdir()
    pkg_dir.symlink_to(outside, target_is_directory=True)
    outcome: Final[ToxRunOutcome] = project.run(*command)

    assert outcome.success is expected_success, outcome
    assert pkg_dir.is_symlink()
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"tox.ini": "[testenv]\npackage=skip"}, id="skip"),
        # the default wheel_build_env asks for the run environment's interpreter before it is cleaned
        pytest.param(
            {
                "tox.ini": "[testenv]\npackage=wheel",
                "pyproject.toml": '[build-system]\nrequires=[]\nbuild-backend="setuptools.build_meta"',
            },
            id="wheel",
        ),
    ],
)
@pytest.mark.parametrize("target_files", [pytest.param(("keep",), id="existing"), pytest.param((), id="dangling")])
def test_env_link_recreated_without_touching_target(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    target_files: tuple[str, ...],
    files: dict[str, str],
) -> None:
    project: Final[ToxProject] = tox_project(files)
    outside: Final[Path] = tmp_path / "outside"
    for filename in target_files:
        outside.mkdir()
        (outside / filename).write_text("keep")
    env_dir: Final[Path] = project.path / ".tox" / "py"
    env_dir.parent.mkdir()
    make_link(env_dir, outside)

    project.run("r", "-r", "--skip-pkg-install").assert_success()

    assert env_dir.is_dir()
    assert not env_dir.is_symlink()
    assert not is_junction(env_dir)
    assert [(entry.name, entry.read_text()) for entry in outside.glob("*")] == [
        (filename, "keep") for filename in target_files
    ]


@pytest.mark.parametrize("link_at", [pytest.param(("py",), id="env-dir"), pytest.param(("py", "log"), id="log-dir")])
def test_recreate_commands_leave_link_target_untouched(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    link_at: tuple[str, ...],
) -> None:
    project: Final[ToxProject] = tox_project({"tox.toml": _RECREATE_COMMANDS_TOML})
    project.run("r").assert_success()
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    link: Final[Path] = project.path.joinpath(".tox", *link_at)
    rmtree(link)
    make_link(link, outside)

    project.run("r", "-r").assert_success()

    assert [(entry.name, entry.read_text()) for entry in outside.iterdir()] == [("keep", "keep")]


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs privileges on Windows")
def test_recreate_commands_log_file_link_leaves_target_untouched(
    tox_project: ToxProjectCreator, tmp_path: Path
) -> None:
    project: Final[ToxProject] = tox_project({"tox.toml": _RECREATE_COMMANDS_TOML})
    project.run("r").assert_success()
    victim: Final[Path] = tmp_path / "victim"
    victim.write_text("keep")
    (project.path / ".tox" / "py" / "log" / "1-recreate_commands[0].log").symlink_to(victim)

    project.run("r", "-r").assert_success()

    assert victim.read_text() == "keep"


@pytest.mark.parametrize("name", [pytest.param("log", id="log"), pytest.param("tmp", id="tmp")])
@pytest.mark.parametrize("target_files", [pytest.param(("keep",), id="existing"), pytest.param((), id="dangling")])
def test_env_child_link_replaced_without_touching_target(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    name: str,
    target_files: tuple[str, ...],
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'print(1)'"})
    project.run("r").assert_success()
    outside: Final[Path] = tmp_path / "outside"
    for filename in target_files:
        outside.mkdir()
        (outside / filename).write_text("keep")
    child: Final[Path] = project.path / ".tox" / "py" / name
    rmtree(child)
    make_link(child, outside)

    project.run("r").assert_success()

    assert child.is_dir()
    assert not child.is_symlink()
    assert not is_junction(child)
    assert [(entry.name, entry.read_text()) for entry in outside.glob("*")] == [
        (filename, "keep") for filename in target_files
    ]


@pytest.mark.parametrize(
    ("key", "location", "link", "args"),
    [
        pytest.param("env_log_dir", "{tox_root}/out/{env_name}", "out", (), id="log"),
        pytest.param("env_tmp_dir", "{tox_root}/out/{env_name}", "out", (), id="tmp"),
        pytest.param("env_dir", "{tox_root}/out/{env_name}", "out", (), id="env"),
        pytest.param("env_dir", "{tox_root}/out/{env_name}", "out", ("-r",), id="env-recreate"),
        pytest.param("env_log_dir", "{tox_root}/out/deep/{env_name}", "out", (), id="log-deeper"),
        pytest.param("env_log_dir", "{work_dir}/../out/{env_name}", "out", (), id="log-parent-of-work-dir"),
        pytest.param("env_log_dir", "{work_dir}/../out/{env_name}", ".tox", (), id="log-parent-of-linked-work-dir"),
        pytest.param("env_log_dir", "{work_dir}/out/{env_name}", ".tox/out", (), id="log-in-work-dir"),
        pytest.param("env_dir", "{work_dir}/out/{env_name}", ".tox/out", ("-r",), id="env-in-work-dir-recreate"),
    ],
)
def test_env_link_above_dir_fails_without_touching_target(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    key: str,
    location: str,
    link: str,
    args: tuple[str, ...],
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": f"[testenv]\npackage=skip\n{key}={location}"})
    outside: Final[Path] = tmp_path / "outside"
    kept: Final[list[Path]] = [outside / "py" / "keep", outside / "deep" / "py" / "keep"]
    for keep in kept:
        keep.parent.mkdir(parents=True)
        keep.write_text("keep")
    # a tagged target passes the work dir link check, leaving the links above the env dirs to refuse
    ensure_cachedir_tag(outside)
    (project.path / link).parent.mkdir(exist_ok=True)
    make_link(project.path / link, outside)

    result: Final[ToxRunOutcome] = project.run("r", *args)

    result.assert_failed()
    assert f"{project.path / link} is a link where this environment should keep its files" in result.out
    assert sorted(path.relative_to(outside).as_posix() for path in outside.rglob("*")) == [
        "CACHEDIR.TAG",
        "deep",
        "deep/py",
        "deep/py/keep",
        "py",
        "py/keep",
    ]


def test_env_link_above_log_dir_fails_before_recreate_commands(
    tox_project: ToxProjectCreator, tmp_path: Path, make_link: Callable[[Path, Path], object]
) -> None:
    env: Final[str] = "package=skip\nenv_log_dir={tox_root}/out/{env_name}\nallowlist_externals=python"
    project: Final[ToxProject] = tox_project({"tox.ini": f"[testenv]\n{env}\nrecreate_commands=python -c ''"})
    (project.path / ".tox" / "py").mkdir(parents=True)
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    make_link(project.path / "out", outside)

    result: Final[ToxRunOutcome] = project.run("r", "-r")

    result.assert_failed()
    assert f"{project.path / 'out'} is a link where this environment should keep its files" in result.out
    assert list(outside.iterdir()) == []


def test_env_link_climbed_out_of_into_work_dir_fails(
    tox_project: ToxProjectCreator, tmp_path: Path, make_link: Callable[[Path, Path], object]
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\npackage=skip\nenv_log_dir={tox_root}/lnk/../.tox/{env_name}/log"
    })
    keep: Final[Path] = tmp_path / "outside" / ".tox" / "py" / "log" / "keep"
    keep.parent.mkdir(parents=True)
    keep.write_text("keep")
    (tmp_path / "outside" / "sub").mkdir()
    make_link(project.path / "lnk", tmp_path / "outside" / "sub")

    result: Final[ToxRunOutcome] = project.run("r")

    result.assert_failed()
    assert f"{project.path / 'lnk'} is a link where this environment should keep its files" in result.out
    assert keep.read_text() == "keep"


@pytest.mark.parametrize(
    ("work_dir", "env_log_dir", "link"),
    [
        pytest.param(".tox", "{work_dir}/{env_name}/log", ".tox", id="work-dir"),
        pytest.param("out/.tox", "{work_dir}/logs/{env_name}", "out", id="above-work-dir"),
        pytest.param(".tox", "{tox_root}/../out/{env_name}", "../out", id="outside-project"),
    ],
)
def test_env_link_outside_checked_range_is_followed(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    work_dir: str,
    env_log_dir: str,
    link: str,
) -> None:
    env: Final[str] = f"[testenv]\npackage=skip\nenv_log_dir={env_log_dir}\ncommands=python -c ''"
    project: Final[ToxProject] = tox_project({"tox.ini": f"[tox]\nwork_dir={work_dir}\n{env}"})
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    make_link(project.path / link, outside)

    project.run("r").assert_success()

    assert [entry.name for entry in outside.rglob("*.log")] == ["1-commands[0].log"]


@pytest.mark.parametrize(
    ("args", "expected_success"),
    [
        pytest.param(("r",), False, id="run"),
        pytest.param(("r", "-r"), False, id="recreate"),
        pytest.param(("c",), True, id="config"),
    ],
)
@pytest.mark.parametrize(
    ("ini", "options", "link", "work_dir_in_target"),
    [
        pytest.param("[testenv]\npackage=skip", (), ".tox", ".", id="work-dir"),
        pytest.param("[testenv]\npackage=skip", ("--workdir", ".tox"), ".tox", ".", id="cli-work-dir"),
        pytest.param("[tox]\nwork_dir=build/tox\n[testenv]\npackage=skip", (), "build", "tox", id="parent"),
        pytest.param("[testenv]\npackage=wheel", (), ".tox", ".", id="package"),
    ],
)
def test_work_dir_link_to_foreign_dir_leaves_target_untouched(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    args: tuple[str, ...],
    expected_success: bool,
    ini: str,
    options: tuple[str, ...],
    link: str,
    work_dir_in_target: str,
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": ini}, base=demo_pkg_inline)
    outside: Final[Path] = tmp_path / "outside"
    keep: Final[Path] = outside / work_dir_in_target / "py" / "keep"
    keep.parent.mkdir(parents=True)
    keep.write_text("keep")
    make_link(project.path / link, outside)

    result: Final[ToxRunOutcome] = project.run(*options, *args, "-e", "py")

    assert result.success is expected_success, result
    message: Final[str] = f"{project.path / link} links the work directory to a directory tox did not create"
    assert (message in result.out) is not expected_success
    assert [(path, path.read_text()) for path in outside.rglob("*") if path.is_file()] == [(keep, "keep")]


@pytest.mark.parametrize(
    "ini", [pytest.param("[testenv]\npackage=skip", id="skip"), pytest.param("[testenv]\npackage=wheel", id="package")]
)
def test_work_dir_link_to_empty_dir_is_used(
    tox_project: ToxProjectCreator,
    demo_pkg_inline: Path,
    tmp_path: Path,
    make_link: Callable[[Path, Path], object],
    ini: str,
) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": ini}, base=demo_pkg_inline)
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    make_link(project.path / ".tox", outside)

    project.run("r", "-e", "py", "--notest").assert_success()
    project.run("r", "-r", "-e", "py", "--notest").assert_success()

    assert (outside / "CACHEDIR.TAG").is_file()
    assert (outside / "py" / ".tox-info.json").is_file()


def test_allow_list_external_fail(tox_project: ToxProjectCreator, fake_exe_on_path: Path) -> None:
    prj = tox_project({"tox.ini": f"[testenv]\npackage=skip\ncommands={fake_exe_on_path.stem}"})
    execute_calls = prj.patch_execute(lambda request: 0 if "cmd" in request.run_id else None)

    result = prj.run("r")

    result.assert_failed(1)
    out = rf".*py: failed with {fake_exe_on_path.stem} is not allowed, use allowlist_externals to allow it.*"
    result.assert_out_err(out=out, err="", regex=True)
    execute_calls.assert_called()


def test_allow_env_executable_with_brackets_in_work_dir(tox_project: ToxProjectCreator) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'print(\"done\")'"
    })

    result: Final[ToxRunOutcome] = project.run("r", "--workdir", str(project.path / "work[1]"))

    result.assert_success()
    assert "done" in result.out


def test_env_log(tox_project: ToxProjectCreator) -> None:
    cmd = "commands=python -c 'import sys; print(1); print(2); print(3, file=sys.stderr); print(4, file=sys.stderr)'"
    prj = tox_project({"tox.ini": f"[testenv]\npackage=skip\nset_env =\n{'    UNPREDICTABLE = 🪟'}\n{cmd}"})
    result_first = prj.run("r")
    result_first.assert_success()

    log_dir = prj.path / ".tox" / "py" / "log"
    assert log_dir.exists(), result_first.out

    filename = {i.name for i in log_dir.iterdir()}
    assert filename == {"1-commands[0].log"}
    content = (log_dir / "1-commands[0].log").read_text()

    assert f"cwd: {prj.path}" in content
    assert f"allow: {prj.path}" in content
    assert "metadata " in content
    assert "env PATH: " in content
    assert content.startswith("name: py\nrun_id: commands[0]")
    assert "cmd: python -c" in content
    ending = """
    exit_code: 0
    1
    2

    standard error:
    3
    4
    """
    assert content.endswith(dedent(ending).lstrip()), content

    result_second = prj.run("r")  # second run overwrites, so no new files
    result_second.assert_success()
    filename = {i.name for i in log_dir.iterdir()}
    assert filename == {"1-commands[0].log"}


def test_env_log_cleared_without_commands(tox_project: ToxProjectCreator) -> None:
    config = '[env_run_base]\npackage = "skip"\n'
    prj = tox_project({"tox.toml": f'{config}commands = [["python", "-c", "pass"]]\n'})
    prj.run("r").assert_success()

    log_dir = prj.path / ".tox" / "py" / "log"
    assert {path.name for path in log_dir.iterdir()} == {"1-commands[0].log"}

    (prj.path / "tox.toml").write_text(f"{config}commands = []\n")
    prj.run("r").assert_success()

    assert not list(log_dir.iterdir())


def test_env_log_redacts_secret_argv(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'pass' --token=hunter2 --cov=tox"})
    result = prj.run("r")
    result.assert_success()
    content = ((prj.path / ".tox" / "py" / "log") / "1-commands[0].log").read_text()
    cmd_line = next(line for line in content.splitlines() if line.startswith("cmd:"))
    assert "hunter2" not in cmd_line
    assert "--token=*******" in cmd_line
    assert "--cov=tox" in cmd_line  # innocuous flags untouched
    assert "hunter2" not in result.out  # also masked in the LOGGER warning shown to the user


def test_env_log_redacts_secret_argv_after_open_quote(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_REF", "it's")
    monkeypatch.setenv("DEPLOY_TOKEN", "hunter2")
    prj = tox_project({
        "tox.ini": ("[testenv]\npackage=skip\ncommands=python -c 'pass' --ref={env:GIT_REF} --token={env:DEPLOY_TOKEN}")
    })
    result = prj.run("r")
    result.assert_success()
    content = (prj.path / ".tox" / "py" / "log" / "1-commands[0].log").read_text()
    assert "hunter2" not in content
    assert "--token=*******" in content
    assert "hunter2" not in result.out
    assert "--token=*******" in result.out


def test_tox_env_pass_env_literal_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "environ", {"A": "1"})
    env = ToxEnv._load_pass_env(["A"])  # ruff:ignore[private-member-access]  # internal state
    assert env == {"A": "1"}


def test_tox_env_pass_env_literal_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "environ", {})
    env = ToxEnv._load_pass_env(["A"])  # ruff:ignore[private-member-access]  # internal state
    assert not env


@pytest.mark.parametrize("key", ["pass_env", "disallow_pass_env"])
def test_tox_env_pass_env_fails_on_whitespace(tox_project: ToxProjectCreator, key: str) -> None:
    prj = tox_project({"tox.ini": f"[testenv]\npackage=skip\n{key} = A B\n C D\n E"})
    result = prj.run("c", "-k", key, raise_on_config_fail=False)
    result.assert_failed(code=-1)
    message = (
        f"{key} values cannot contain whitespace, use comma to have multiple values in a single line,"
        " invalid values found 'A B', 'C D'"
    )
    assert result.out == f'[testenv:py]\n{key} = # Exception: Fail("{message}")\n'

    result = prj.run("r")
    result.assert_failed(1)
    assert f"py: failed with {message}" in result.out


@pytest.mark.parametrize("glob", ["*", "?"])
@pytest.mark.parametrize("char", ["a", "A"])
def test_tox_env_pass_env_match_ignore_case(char: str, glob: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "environ", {"A1": "1", "a2": "2", "A2": "3", "B": "4"})
    env = ToxEnv._load_pass_env([f"{char}{glob}"])  # ruff:ignore[private-member-access]  # internal state
    assert env == {"A1": "1", "a2": "2", "A2": "3"}


def test_disallow_pass_env(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    cmd = "import os; print(os.environ.get('FOO_BAR', '')); print(os.environ.get('FOO_SECRET', ''))"
    toml = f"""
    [env_run_base]
    package = "skip"
    pass_env = ["FOO_*"]
    disallow_pass_env = ["FOO_SECRET"]
    commands = [["python", "-c", "{cmd}"]]
    """
    project = tox_project({"tox.toml": toml})
    monkeypatch.setenv("FOO_BAR", "visible")
    monkeypatch.setenv("FOO_SECRET", "hidden")
    result = project.run("r")
    result.assert_success()
    assert "visible" in result.out
    assert "hidden" not in result.out


def test_disallow_pass_env_glob(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    cmd = "import os; print(os.environ.get('APP_NAME', '')); print(os.environ.get('APP_SECRET_KEY', ''))"
    toml = f"""
    [env_run_base]
    package = "skip"
    pass_env = ["APP_*"]
    disallow_pass_env = ["APP_SECRET_*"]
    commands = [["python", "-c", "{cmd}"]]
    """
    project = tox_project({"tox.toml": toml})
    monkeypatch.setenv("APP_NAME", "myapp")
    monkeypatch.setenv("APP_SECRET_KEY", "s3cret")
    result = project.run("r")
    result.assert_success()
    assert "myapp" in result.out
    assert "s3cret" not in result.out


def test_disallow_pass_env_empty(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    toml = """
    [env_run_base]
    package = "skip"
    pass_env = ["FOO"]
    commands = [["python", "-c", "import os; print(os.environ.get('FOO', ''))"]]
    """
    project = tox_project({"tox.toml": toml})
    monkeypatch.setenv("FOO", "bar")
    result = project.run("r")
    result.assert_success()
    assert "bar" in result.out


def test_change_dir_posargs_no_recursion(tox_project: ToxProjectCreator) -> None:
    toml = """\
[env.foo]
package = "skip"
change_dir = "{posargs}"
commands = [["python", "--version"]]
"""
    prj = tox_project({"tox.toml": toml})
    (prj.path / "subdir").mkdir()
    result = prj.run("r", "-e", "foo", "--", "subdir")
    result.assert_success()
    assert f"foo: commands[0] {prj.path / 'subdir'}>" in result.out


def test_posargs_cross_drive_no_crash(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    toml = """\
[env_run_base]
package = "skip"
commands = [["python", "{posargs}"]]
"""
    prj = tox_project({"tox.toml": toml})
    (prj.path / "test.py").write_text("print('ok')")
    original_relpath = os.path.relpath

    def _relpath_cross_drive(path: str, start: str) -> str:
        if "test.py" in path:
            msg = "path is on mount 'O:', start on mount 'C:'"
            raise ValueError(msg)
        return original_relpath(path, start)

    monkeypatch.setattr(os.path, "relpath", _relpath_cross_drive)
    result = prj.run("r", "--", "test.py")
    result.assert_success()
    assert "ok" in result.out


def test_change_dir_is_created_if_not_exist(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip\nchange_dir=a{/}b\ncommands=python --version"})
    prj.run("r").assert_success()
    assert (prj.path / "a" / "b").exists()


def test_change_dir_is_relative_to_conf(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip\nchange_dir=a"})
    result = prj.run("c", "-e", "py", "-k", "change_dir", "-c", prj.path.name, from_cwd=prj.path.parent)
    result.assert_success()
    lines = result.out.splitlines()
    assert lines[1] == f"change_dir = {prj.path / 'a'}"


@pytest.mark.parametrize(
    ("key", "path"),
    [
        pytest.param("env_dir", "e", id="environment"),
        pytest.param("env_tmp_dir", "t", id="temporary"),
        pytest.param("env_log_dir", "l", id="log"),
    ],
)
def test_env_dirs_are_relative_to_conf(tox_project: ToxProjectCreator, key: str, path: str) -> None:
    ini: Final[str] = "[testenv]\npackage=skip\nenv_dir=e\nenv_tmp_dir=t\nenv_log_dir=l\ncommands=python --version"
    project: Final[ToxProject] = tox_project({"tox.ini": ini})
    result: Final[ToxRunOutcome] = project.run(
        "c", "-e", "py", "-k", key, "-c", project.path.name, from_cwd=project.path.parent
    )
    result.assert_success()
    assert result.env_conf("py")[key] == project.path / path


@pytest.mark.parametrize("suite", ["..", "../other", "unit/..", "unit/../other"])
def test_env_log_dir_refuses_parent_in_toml(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, suite: str
) -> None:
    monkeypatch.setenv("SUITE", suite.replace("/", os.sep))
    project = tox_project({"tox.toml": '[env_run_base]\nenv_log_dir = "{env:SUITE}"'})
    result = project.run("c", "-e", "py", "-k", "env_log_dir")
    result.assert_failed()
    assert "substitution introduced a parent directory" in result.out


@pytest.mark.parametrize("key", ["env_dir", "env_tmp_dir", "env_log_dir", "envdir", "envtmpdir", "envlogdir"])
def test_env_dir_refuses_substituted_parent(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv("SUITE", "unit/../other")
    project = tox_project({"tox.ini": f"[testenv]\n{key} = {{work_dir}}/runs/{{env:SUITE}}"})
    result = project.run("c", "-e", "py", "-k", key)
    result.assert_failed()
    assert "substitution introduced a parent directory" in result.out


def test_env_log_dir_keeps_literal_parent(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUITE", "unit/py..3")
    project = tox_project({"tox.toml": '[env_run_base]\nenv_log_dir = "../logs/{env:SUITE}"'})
    result = project.run("c", "-e", "py", "-k", "env_log_dir")
    result.assert_success()
    assert result.env_conf("py")["env_log_dir"] == project.path / "../logs/unit/py..3"


def test_relative_env_dirs_leave_start_dir_untouched(tox_project: ToxProjectCreator) -> None:
    ini: Final[str] = "[testenv]\npackage=skip\nenv_dir=e\nenv_tmp_dir=t\nenv_log_dir=l\ncommands=python --version"
    project: Final[ToxProject] = tox_project({"tox.ini": ini})
    kept: Final[list[Path]] = [project.path.parent / name / "keep" for name in ("e", "t", "l")]
    for file in kept:
        file.parent.mkdir()
        file.write_text("")

    result: Final[ToxRunOutcome] = project.run(
        "r", "-r", "-e", "py", "-c", project.path.name, from_cwd=project.path.parent
    )

    result.assert_success()
    assert all(file.exists() for file in kept)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX link ownership")
@pytest.mark.parametrize(
    ("setting", "cli"),
    [
        pytest.param("env_dir={link}/{{env_name}}", (), id="env_dir"),
        pytest.param("env_tmp_dir={link}/{{env_name}}", (), id="env_tmp_dir"),
        pytest.param("env_log_dir={link}/{{env_name}}", (), id="env_log_dir"),
        pytest.param("[tox]\nwork_dir={link}", (), id="work_dir"),
        pytest.param("", ("--workdir", "{link}"), id="cli-workdir"),
    ],
)
def test_env_dirs_refuse_foreign_link_above(
    tox_project: ToxProjectCreator, tmp_path: Path, mocker: MockerFixture, setting: str, cli: tuple[str, ...]
) -> None:
    (shared := tmp_path / "shared").mkdir()
    shared.chmod(0o1777)
    (thesis := tmp_path / "home" / "py" / "thesis.txt").parent.mkdir(parents=True)
    thesis.write_text("keep")
    (link := shared / "acme").symlink_to(tmp_path / "home", target_is_directory=True)
    project: Final[ToxProject] = tox_project({"tox.ini": f"[testenv]\npackage=skip\n{setting.format(link=link)}"})
    mocker.patch("os.geteuid", autospec=True, return_value=thesis.stat().st_uid + 1)

    result: Final[ToxRunOutcome] = project.run("r", "-r", "-e", "py", *(arg.format(link=link) for arg in cli))

    result.assert_failed()
    assert f"{link} is a link another account can retarget (link owner uid " in result.out
    assert thesis.read_text() == "keep"


def test_env_dir_absolute_is_kept(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    prj: Final[ToxProject] = tox_project({"tox.ini": f"[testenv]\npackage=skip\nenv_dir={tmp_path / 'e'}"})
    result: Final[ToxRunOutcome] = prj.run("c", "-e", "py", "-k", "env_dir")
    result.assert_success()
    assert result.env_conf("py")["env_dir"] == tmp_path / "e"


def test_setenv_path_not_overwritten(tox_project: ToxProjectCreator) -> None:
    toml = """
    [env_run_base]
    package = "skip"
    set_env.PATH = "{env:PATH}:/custom/test/path"
    commands = [["python", "-c", "import os; print(os.environ['PATH'])"]]
    """
    result = tox_project({"tox.toml": toml}).run("r")
    result.assert_success()
    # The custom path from set_env must survive — not be overwritten
    assert "/custom/test/path" in result.out


def test_setenv_path_venv_paths_first(tox_project: ToxProjectCreator) -> None:
    toml = """
    [env_run_base]
    package = "skip"
    set_env.PATH = "{env:PATH}:/trailing/path"
    commands = [["python", "-c", "import os; print(os.environ['PATH'])"]]
    """
    result = tox_project({"tox.toml": toml}).run("r")
    result.assert_success()
    path_line = next(line for line in result.out.splitlines() if "/trailing/path" in line)
    path_entries = path_line.split(":")
    # The virtual environment paths (containing .tox) must come before the trailing path
    tox_idx = next((i for i, p in enumerate(path_entries) if ".tox" in p), None)
    trailing_idx = next(i for i, p in enumerate(path_entries) if p == "/trailing/path")
    assert tox_idx is not None, f"expected .tox path in PATH, got: {path_line}"
    assert tox_idx < trailing_idx, f"venv paths should precede trailing path: {path_line}"


@pytest.mark.parametrize("key", ["PATH", "Path", "path"] if sys.platform == "win32" else ["PATH"])
@pytest.mark.parametrize("directories", [pytest.param([], id="empty"), pytest.param(["extra"], id="directory")])
def test_setenv_path_keeps_venv_first(tox_project: ToxProjectCreator, key: str, directories: list[str]) -> None:
    ini: Final[str] = (
        f"[testenv]\npackage=skip\nset_env={key}={os.pathsep.join(directories)}\n"
        "commands=python -c 'import os; print(os.environ[\"PATH\"])'"
    )
    result: Final[ToxRunOutcome] = tox_project({"tox.ini": ini}).run("r", "-e", "py")
    result.assert_success()
    expected: Final[str] = os.pathsep.join([str(result.env_conf("py")["env_bin_dir"]), *directories])
    assert expected in result.out.splitlines()


def test_cachedir_tag_created(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip"})
    prj.run("r").assert_success()

    tag = prj.path / ".tox" / "CACHEDIR.TAG"
    assert tag.is_file()
    content = tag.read_text(encoding="utf-8")
    assert content.startswith("Signature: 8a477f597d28d172789f06886806bc55\n")


def test_gitignore_created_in_work_dir(tox_project: ToxProjectCreator) -> None:
    prj = tox_project({"tox.ini": "[testenv]\npackage=skip\ncommands=python -c 'print(1)'"})
    prj.run("r").assert_success()
    gitignore = prj.path / ".tox" / ".gitignore"
    assert gitignore.exists()
    assert gitignore.read_text(encoding="utf-8") == "*\n"
