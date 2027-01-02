from __future__ import annotations

import json
import os
import stat
import sys
import time
from contextlib import contextmanager
from importlib.metadata import Distribution
from pathlib import Path
from shutil import which
from subprocess import check_call
from textwrap import dedent
from typing import TYPE_CHECKING, Final, Protocol
from zipfile import ZipFile

import pytest
from filelock import FileLock
from packaging.requirements import Requirement

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from build import DistributionType
    from devpi_process import Index, IndexServer
    from pytest_mock import MockerFixture, MockType

    from tox.execute.request import ExecuteRequest
    from tox.pytest import MonkeyPatch, TempPathFactory, ToxProject, ToxProjectCreator, ToxRunOutcome
    from tox.tox_env.api import ToxEnv


_ROOT: Final[Path] = Path(__file__).parents[1]


class _Lstat(Protocol):
    def __call__(self, path: Path, *, dir_fd: int | None = None) -> os.stat_result: ...


@pytest.fixture(scope="session")
def tox_wheel(
    tmp_path_factory: TempPathFactory,
    worker_id: str,
    pkg_builder: Callable[[Path, Path, list[str], bool], Path],
) -> Path:
    if worker_id == "master":  # if not running under xdist we can just return
        return _make_tox_wheel(tmp_path_factory, pkg_builder)  # pragma: no cover  # untested error path
    # otherwise we need to ensure only one worker creates the wheel, and the rest reuses
    cache_file = tmp_path_factory.getbasetemp().parent / "tox_wheel.json"
    with FileLock(f"{cache_file}.lock"):
        if cache_file.is_file():
            data = Path(json.loads(cache_file.read_text()))  # pragma: no cover  # setup not built by tests
        else:
            data = _make_tox_wheel(tmp_path_factory, pkg_builder)
            cache_file.write_text(json.dumps(str(data)))
    return data


def _make_tox_wheel(
    tmp_path_factory: TempPathFactory,
    pkg_builder: Callable[[Path, Path, list[str], bool], Path],
) -> Path:
    with elapsed("acquire current tox wheel"):  # takes around 3.2s on build
        into = tmp_path_factory.mktemp("dist")  # pragma: no cover  # setup not built by tests
        from tox.version import version_tuple  # ruff:ignore[import-outside-top-level]  # deferred import

        patch_version = version_tuple[2]
        if isinstance(patch_version, str) and patch_version.startswith("dev"):
            # Version is in the form of 1.23.dev456, we need to increment the 456 part
            version = f"{version_tuple[0]}.{version_tuple[1]}.dev{int(patch_version[3:]) + 1}"
        else:
            version = f"{version_tuple[0]}.{version_tuple[1]}.{int(patch_version) + 1}"

        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setenv("SETUPTOOLS_SCM_PRETEND_VERSION", version)
            # not reached in tests
            return pkg_builder(into, Path(__file__).parents[1], ["wheel"], False)  # pragma: no cover


@contextmanager
def elapsed(msg: str) -> Generator[None, None, None]:
    start = time.monotonic()
    try:
        yield
    finally:
        print(f"done in {time.monotonic() - start}s {msg}")  # ruff:ignore[print]  # test output


@pytest.fixture(scope="session")
def tox_wheels(tox_wheel: Path, tmp_path_factory: TempPathFactory) -> list[Path]:
    with elapsed("acquire dependencies for current tox"):  # takes around 1.5s if already cached
        result: list[Path] = [tox_wheel]
        info = tmp_path_factory.mktemp("info")
        with ZipFile(str(tox_wheel), "r") as zip_file:
            zip_file.extractall(path=info)
        dist_info = next((i for i in info.iterdir() if i.suffix == ".dist-info"), None)
        if dist_info is None:  # pragma: no cover  # setup not built by tests
            msg = f"no tox.dist-info inside {tox_wheel}"
            raise RuntimeError(msg)
        distribution = Distribution.at(dist_info)
        wheel_cache = _ROOT / ".wheel_cache" / f"{sys.version_info.major}.{sys.version_info.minor}"
        wheel_cache.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "pip", "download", "-d", str(wheel_cache)]
        assert distribution.requires is not None
        for req in distribution.requires:
            requirement = Requirement(req)
            if not requirement.extras:  # pragma: no branch # we don't need to install any extras (tests/docs/etc)
                cmd.append(req)
        check_call(cmd)
        result.extend(wheel_cache.iterdir())
        res = "\n".join(str(i) for i in result)
        with elapsed(f"acquired dependencies for current tox: {res}"):
            pass
        return result


@pytest.fixture(scope="session")
def local_pypi_indexes(
    pypi_server: IndexServer, tox_wheels: list[Path], demo_pkg_inline_wheel: Path
) -> tuple[Index, Index]:
    with elapsed("start devpi and create indexes"):  # takes around 1s
        pypi_server.create_index("mirror", "type=mirror", "mirror_url=https://pypi.org/simple/")
        mirrored_index = pypi_server.create_index("magic", f"bases={pypi_server.user}/mirror")
        self_index = pypi_server.create_index("self", "volatile=False")
    with elapsed("upload tox and its wheels to devpi"):  # takes around 3.2s on build
        mirrored_index.upload(*tox_wheels, demo_pkg_inline_wheel)
        self_index.upload(*tox_wheels, demo_pkg_inline_wheel)
    return mirrored_index, self_index


@pytest.fixture
def _pypi_index_mirrored(local_pypi_indexes: tuple[Index, Index], monkeypatch: MonkeyPatch) -> None:
    pypi_index_mirrored, _ = local_pypi_indexes
    _use_pypi_index(pypi_index_mirrored, monkeypatch)


def _use_pypi_index(pypi_index: Index, monkeypatch: MonkeyPatch) -> None:
    pypi_index.use()
    monkeypatch.setenv("PIP_INDEX_URL", pypi_index.url)
    monkeypatch.setenv("PIP_RETRIES", str(2))
    monkeypatch.setenv("PIP_TIMEOUT", str(5))


@pytest.fixture
def _pypi_index_self(local_pypi_indexes: tuple[Index, Index], monkeypatch: MonkeyPatch) -> None:
    _, pypi_index_self = local_pypi_indexes
    _use_pypi_index(pypi_index_self, monkeypatch)


def test_provision_requires_nok(tox_project: ToxProjectCreator) -> None:
    ini = "[tox]\nrequires = pkg-does-not-exist\n setuptools==1\nskipsdist=true\n"
    outcome = tox_project({"tox.ini": ini}).run("c", "-e", "py")
    outcome.assert_failed()
    outcome.assert_out_err(
        r".*will run in automatically provisioned tox, host .* is missing \[requires \(has\)\]:"
        r" pkg-does-not-exist, setuptools==1 \(.*\).*",
        r".*",
        regex=True,
    )


def test_provision_requires_substitution_cannot_add_requirement(
    tox_project: ToxProjectCreator, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("PIN", "1,pkg-not-required")
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": "[tox]\nrequires = pkg-does-not-exist=={env:PIN}\n"}).run(
        "c", "-e", "py"
    )
    outcome.assert_failed()
    assert "replace failed in tox.requires with ValueError('a substitution within an entry cannot" in outcome.out
    assert "provisioned" not in outcome.out


def test_provision_requires_skips_false_markers(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
            requires = ['pkg-does-not-exist; python_version < "2.0"']

            [env_run_base]
            package = "skip"
        """,
    })
    outcome = project.run("c", "-e", "py")
    outcome.assert_success()
    assert "provisioned" not in outcome.out


def test_provision_requires_checks_true_markers(tox_project: ToxProjectCreator) -> None:
    project = tox_project({
        "tox.toml": """
            requires = ['pkg-does-not-exist; python_version >= "3.0"']

            [env_run_base]
            package = "skip"
        """,
    })
    outcome = project.run("c", "-e", "py")
    outcome.assert_failed()
    assert "pkg-does-not-exist" in outcome.out


def test_provision_requires_direct_url_not_satisfied_by_installed_name(tox_project: ToxProjectCreator) -> None:
    url: Final[str] = "file:///srv/wheels/tox-99.0-py3-none-any.whl"
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": f"[tox]\nrequires = tox @ {url}\nno_package = true\n"}).run(
        "c", "-e", "py", "--no-provision"
    )
    outcome.assert_failed()
    assert f"is missing [requires (has)]: {Requirement(f'tox @ {url}')} (" in outcome.out


@pytest.mark.usefixtures("installed_pkg_info")
def test_provision_requires_direct_url_without_origin(tox_project: ToxProjectCreator) -> None:
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": "[tox]\nrequires = pkg @ file:///w/pkg-1.0.whl\n"}).run(
        "c", "-e", "py", "--no-provision"
    )

    assert ("is missing [requires (has)]" in outcome.out, outcome.success) == (True, False)


def test_provision_requires_direct_url_invalid_encoding(
    tox_project: ToxProjectCreator, installed_pkg_info: Path
) -> None:
    (installed_pkg_info / "direct_url.json").write_bytes(b"\xff")
    outcome: Final[ToxRunOutcome] = tox_project({"tox.ini": "[tox]\nrequires = pkg @ file:///w/pkg-1.0.whl\n"}).run(
        "c", "-e", "py", "--no-provision"
    )

    assert ("is missing [requires (has)]" in outcome.out, outcome.success) == (True, False)


@pytest.mark.parametrize(
    "fragment",
    [
        pytest.param("", id="no-fragment"),
        pytest.param("#egg=pkg", id="egg-fragment"),
        pytest.param("#sha3_256=abc", id="unsupported-hash"),
    ],
)
def test_provision_requires_direct_url_credentialed_without_hash(
    tox_project: ToxProjectCreator, installed_pkg_info: Path, fragment: str
) -> None:
    (installed_pkg_info / "direct_url.json").write_text(
        '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}'
    )
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f'requires = ["pkg @ https://user:token@h/pkg-1.0.whl{fragment}"]\n'
    }).run("c", "-e", "py")

    assert ("cannot verify the installed origin of a credentialed direct URL" in outcome.out, outcome.success) == (
        True,
        False,
    )


@pytest.mark.parametrize(
    ("requirement", "direct_url", "is_missing"),
    [
        pytest.param("pkg @ file:///w/pkg-1.0.whl", "not json", True, id="invalid-json"),
        pytest.param("pkg @ file:///w/pkg-1.0.whl", "[]", True, id="not-object"),
        pytest.param("pkg @ file:///w/pkg-1.0.whl", '{"url": 1}', True, id="url-not-str"),
        pytest.param("pkg @ file:///w/pkg-1.0.whl", '{"url": "file:///w/pkg-1.0.whl"}', True, id="missing-origin"),
        pytest.param(
            "pkg @ file:///w/pkg-1.0.whl", '{"url": "file:///other/pkg-1.0.whl", "archive_info": {}}', True, id="other"
        ),
        pytest.param(
            "pkg @ file:///w/pkg-1.0.whl", '{"url": "file:///w/pkg-1.0.whl", "archive_info": {}}', False, id="same"
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#sha256=abc",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}',
            False,
            id="hash-fragment",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#egg=pkg",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}}',
            False,
            id="ignored-egg-fragment",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#other=value",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}}',
            False,
            id="ignored-other-fragment",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#sha3_256=abc",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}}',
            False,
            id="ignored-unsupported-hash",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#sha256=abc&sha256=def",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}',
            False,
            id="first-duplicate-hash",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#sha256=abc&sha512=def",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}',
            False,
            id="first-hash-algorithm",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#sha256=def",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}',
            True,
            id="different-hash",
        ),
        pytest.param(
            "pkg @ https://user:pass@[bad/pkg-1.0.whl",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}}',
            True,
            id="invalid-url-authority",
        ),
        pytest.param(
            "pkg @ https://user:token@h/pkg-1.0.whl#sha256=abc",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}',
            False,
            id="credentialed-matching-hash",
        ),
        pytest.param(
            "pkg @ https://user:token@h/pkg-1.0.whl#sha256=def",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hashes": {"sha256": "abc"}}}',
            True,
            id="credentialed-different-hash",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#sha256=abc",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {"hash": "sha256=abc"}}',
            False,
            id="legacy-hash",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#subdirectory=src",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}, "subdirectory": "src"}',
            False,
            id="same-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#subdirectory=src&subdirectory=other",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}, "subdirectory": "src"}',
            False,
            id="first-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#subdirectory=src%2Fpkg",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}, "subdirectory": "src%2Fpkg"}',
            False,
            id="encoded-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#subdirectory=src+pkg",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}, "subdirectory": "src+pkg"}',
            False,
            id="plus-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#subdirectory=",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}}',
            False,
            id="empty-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl#subdirectory=src",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}, "subdirectory": "other"}',
            True,
            id="different-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}, "subdirectory": "src"}',
            True,
            id="unexpected-subdirectory",
        ),
        pytest.param(
            "pkg @ https://h/pkg-1.0.whl/",
            '{"url": "https://h/pkg-1.0.whl", "archive_info": {}}',
            True,
            id="different-trailing-slash",
        ),
        pytest.param(
            "pkg @ git+https://h/r.git@v1",
            '{"url": "https://h/r.git", "vcs_info": {"vcs": "git", "requested_revision": "v1", "commit_id": "c"}}',
            False,
            id="vcs-same-revision",
        ),
        pytest.param(
            "pkg @ git+https://h/r.git@v1#egg=pkg",
            '{"url": "https://h/r.git", "vcs_info": {"vcs": "git", "requested_revision": "v1", "commit_id": "c"}}',
            False,
            id="vcs-ignored-egg",
        ),
        pytest.param(
            "pkg @ git+https://h/r.git@v2",
            '{"url": "https://h/r.git", "vcs_info": {"vcs": "git", "requested_revision": "v1", "commit_id": "c"}}',
            True,
            id="vcs-other-revision",
        ),
        pytest.param(
            "pkg @ git+https://h/r.git@v1#sha256=abc",
            '{"url": "https://h/r.git", "vcs_info": {"vcs": "git", "requested_revision": "v1", "commit_id": "c"}}',
            True,
            id="vcs-unverifiable-hash",
        ),
        pytest.param(
            "pkg @ git+https://h/r.git",
            '{"url": "https://h/r.git", "vcs_info": {"vcs": "git", "commit_id": "c"}}',
            False,
            id="vcs-no-revision",
        ),
    ],
)
def test_provision_requires_direct_url_origin(
    tox_project: ToxProjectCreator,
    installed_pkg_info: Path,
    requirement: str,
    direct_url: str,
    is_missing: bool,
) -> None:
    (installed_pkg_info / "direct_url.json").write_text(direct_url)
    outcome: Final[ToxRunOutcome] = tox_project({"tox.toml": f"requires = [{json.dumps(requirement)}]\n"}).run(
        "c", "-e", "py", "--no-provision"
    )

    assert ("is missing [requires (has)]" in outcome.out, outcome.success) == (is_missing, not is_missing)


@pytest.fixture
def installed_pkg_info(tmp_path: Path, mocker: MockerFixture) -> Path:
    dist_info: Final[Path] = tmp_path / "pkg-1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text("Metadata-Version: 2.1\nName: pkg\nVersion: 1.0\n")
    mocker.patch("tox.provision.distribution", autospec=True, return_value=Distribution.at(dist_info))
    return dist_info


@pytest.mark.integration
@pytest.mark.timeout(120)
def test_provision_requires_direct_url_ignored_fragment_with_pip(
    tox_project: ToxProjectCreator,
    tox_wheels: list[Path],
    demo_pkg_inline_wheel: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv(
        "PIP_FIND_LINKS", "\n".join(sorted({path.parent.as_uri() for path in [*tox_wheels, demo_pkg_inline_wheel]}))
    )
    outcome: Final[ToxRunOutcome] = tox_project({
        "tox.toml": f'requires = ["demo-pkg-inline @ {demo_pkg_inline_wheel.as_uri()}#egg=demo-pkg-inline"]\n'
    }).run("c", "-e", "py")

    outcome.assert_success()
    assert "automatically provisioned tox" in outcome.out


@pytest.mark.integration
@pytest.mark.timeout(120)
@pytest.mark.parametrize("subcommand", [pytest.param("l", id="list"), pytest.param("c", id="show-config")])
@pytest.mark.parametrize(
    ("provision_config", "safe_path_flag"),
    [
        pytest.param("", "-P", id="supported-python"),
        pytest.param(
            '[env.".tox"]\nbase_python = "python3.10"',
            "-I",
            marks=pytest.mark.skipif(which("python3.10") is None, reason="python3.10 is unavailable"),
            id="older-python",
        ),
    ],
)
def test_provision_before_loading_env_list(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    pkg_builder: Callable[[Path, Path, Sequence[DistributionType], bool], Path],
    subcommand: str,
    provision_config: str,
    safe_path_flag: str,
) -> None:
    future_tox = tmp_path / "future-tox"
    (future_tox / "tox").mkdir(parents=True)
    (future_tox / "pyproject.toml").write_text(
        """
        [build-system]
        requires = ["hatchling"]
        build-backend = "hatchling.build"

        [project]
        name = "tox"
        version = "999"
        """,
        encoding="utf-8",
    )
    (future_tox / "tox" / "__init__.py").write_text("", encoding="utf-8")
    (future_tox / "tox" / "__main__.py").write_text(
        "import sys\n\n"
        'command = next(arg for arg in sys.argv[1:] if arg in {"l", "c"})\n'
        'print(f"future tox ran {command}")\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("PIP_FIND_LINKS", str(pkg_builder(tmp_path / "dist", future_tox, ["wheel"], False).parent))
    monkeypatch.setenv("PIP_NO_INDEX", "1")

    project = tox_project({
        "tox.toml": f"""
            requires = ["tox>=999"]
            env_list = [1]
            {provision_config}
        """,
        "tox.py": "raise SystemExit('loaded from the start directory')",
    })

    outcome = project.run(subcommand)

    outcome.assert_success()
    assert "will run in automatically provisioned tox" in outcome.out
    assert f" {safe_path_flag} -m tox" in outcome.out
    assert f"future tox ran {subcommand}" in outcome.out


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_self")
@pytest.mark.timeout(120)
def test_provision_requires_ok(tox_project: ToxProjectCreator, tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("TOX_ENV_NAME", raising=False)
    work_dir = tmp_path / "custom"
    monkeypatch.setenv("TOX_WORK_DIR", str(work_dir))
    proj = tox_project({"tox.ini": "[tox]\nrequires=demo-pkg-inline\n[testenv]\npackage=skip"})
    log = tmp_path / "out.log"

    # initial run
    result_first = proj.run("r", "--result-json", str(log), "--no-list-dependencies")
    result_first.assert_success()
    prov_msg = (
        f"ROOT: will run in automatically provisioned tox, host {sys.executable} is missing"
        f" [requires (has)]: demo-pkg-inline"
    )
    assert prov_msg in result_first.out

    with log.open("rt") as file_handler:
        log_report = json.load(file_handler)
    assert "py" in log_report["testenvs"]
    assert (work_dir / "py" / "pyvenv.cfg").is_file()

    # recreate without recreating the provisioned env
    provision_env = result_first.env_conf(".tox")["env_dir"]
    result_recreate_no_pr = proj.run("r", "--recreate", "--no-recreate-provision", "--no-list-dependencies")
    result_recreate_no_pr.assert_success()
    assert prov_msg in result_recreate_no_pr.out
    assert f"ROOT: remove tox env folder {provision_env}" not in result_recreate_no_pr.out, result_recreate_no_pr.out

    # recreate with recreating the provisioned env
    result_recreate = proj.run("r", "--recreate", "--no-list-dependencies")
    result_recreate.assert_success()
    assert prov_msg in result_recreate.out
    assert f"ROOT: remove tox env folder {provision_env}" in result_recreate.out, result_recreate.out


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_self")
def test_provision_platform_check(tox_project: ToxProjectCreator) -> None:
    ini = "[tox]\nrequires=demo-pkg-inline\n[testenv]\npackage=skip\n[testenv:.tox]\nplatform=wrong_platform"

    result = tox_project({"tox.ini": ini}).run("r")
    result.assert_failed(-2)
    msg = f"cannot provision tox environment .tox because platform {sys.platform} does not match wrong_platform"
    assert msg in result.out


def test_provision_invalid_platform_regex(tox_project: ToxProjectCreator) -> None:
    toml = """
    requires = ["p"]
    [env.".tox"]
    platform = "linux("
    """
    result = tox_project({"tox.toml": dedent(toml)}).run("r")

    result.assert_failed(-2)
    msg = "ROOT: HandledError| invalid platform regular expression 'linux(': missing ), unterminated subpattern"
    assert msg in result.out


@pytest.mark.parametrize(
    ("name", "config"),
    [
        pytest.param(
            "tox.ini",
            "[tox]\nrequires =\n  other\n  sample @ file:///dist/{env:ARTIFACT}/${LABEL}\n",
            id="ini",
        ),
        pytest.param(
            "tox.toml",
            'requires = ["other", "sample @ file:///dist/{env:ARTIFACT}/${LABEL}"]',
            id="toml",
        ),
    ],
)
def test_provision_preserves_substituted_requirement_text(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, name: str, config: str
) -> None:
    monkeypatch.setenv("ARTIFACT", "${LABEL}")
    monkeypatch.setenv("LABEL", "stable")
    result = tox_project({name: config}).run("list", "--no-provision")
    result.assert_failed(-2)
    assert str(result.state.conf.core["requires"][1]) == "sample @ file:///dist/${LABEL}/${LABEL}"
    deps = result.state.envs[".tox"].conf["deps"]
    assert deps.as_root_args == ["other", "sample @ file:///dist/${LABEL}/stable", "tox"]


def test_provision_preserves_substituted_marker_text(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BUILD_LABEL", "${LABEL}")
    monkeypatch.setenv("LABEL", "stable")
    result = tox_project({"tox.ini": """[tox]\nrequires = sample; sys_platform != "{env:BUILD_LABEL}"\n"""}).run(
        "list", "--no-provision"
    )
    result.assert_failed(-2)
    assert str(result.state.conf.core["requires"][0]) == 'sample; sys_platform != "${LABEL}"'
    assert result.state.envs[".tox"].conf["deps"].as_root_args == ['sample; sys_platform != "${LABEL}"', "tox"]


def test_provision_no_recreate(tox_project: ToxProjectCreator) -> None:
    result = tox_project({"tox.ini": "[tox]\nrequires = p\nskipsdist=true\n"}).run("c", "-e", "py", "--no-provision")
    result.assert_failed()
    assert f"provisioning explicitly disabled within {sys.executable}, but is missing [requires (has)]: p" in result.out


@pytest.mark.parametrize(
    ("command_args", "expected_code"),
    [
        pytest.param(("l", "--no-provision"), -2, id="disabled"),
        pytest.param(("l",), 0, id="automatic"),
    ],
)
def test_provision_masks_requires_url_userinfo(
    tox_project: ToxProjectCreator,
    mocker: MockerFixture,
    command_args: tuple[str, ...],
    expected_code: int,
) -> None:
    mocker.patch("tox.provision.run_provision", autospec=True, return_value=0)
    result: Final[ToxRunOutcome] = tox_project({
        "tox.ini": "[tox]\nrequires = demo-pkg @ https://user:pass@example.invalid/demo_pkg-1.0-py3-none-any.whl\n",
    }).run(*command_args)
    assert result.code == expected_code
    assert "https://*********@example.invalid/demo_pkg-1.0-py3-none-any.whl" in result.out
    assert "user:pass" not in result.out


def test_provision_masks_url_before_inline_flag(tox_project: ToxProjectCreator) -> None:
    result: Final[ToxRunOutcome] = tox_project({
        "tox.ini": "[tox]\nrequires = demo-pkg @ https://user:pass@example.invalid/demo.whl?x=--token=abc\n",
    }).run("l", "--no-provision")
    result.assert_failed(-2)
    assert "https://*********@example.invalid/demo.whl?x=--token=***" in result.out
    assert "user:pass" not in result.out


def test_no_provision_before_command_keeps_command(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": 'env_list = ["py"]\n'})
    result = project.run("--no-provision", "l")
    result.assert_success()
    assert "default environments:" in result.out
    assert "congratulations :)" not in result.out
    assert not (project.path / ".tox").exists()
    assert not (project.path / "l").exists()


def test_no_provision_path_before_command_still_written(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": 'requires = ["p"]\n'})
    result = project.run("--no-provision", "out.json", "l")
    result.assert_failed(-2)
    assert "and wrote to out.json" in result.out
    assert (project.path / "out.json").is_file()


def test_no_provision_path_named_like_command_needs_equals(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": 'requires = ["p"]\n'})
    result = project.run("--no-provision=l", "l")
    result.assert_failed(-2)
    assert "and wrote to l" in result.out
    assert (project.path / "l").is_file()


def test_provision_no_recreate_json(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = p\nskipsdist=true\n"})
    result = project.run("c", "-e", "py", "--no-provision", "out.json")
    result.assert_failed()
    msg = (
        f"provisioning explicitly disabled within {sys.executable}, "
        f"but is missing [requires (has)]: p and wrote to out.json"
    )
    assert msg in result.out
    with (project.path / "out.json").open() as file_handler:
        requires = json.load(file_handler)
    assert requires == {"minversion": None, "requires": ["p", "tox"]}


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_self")
@pytest.mark.parametrize("plugin_testenv", ["testenv", "testenv:a"])
def test_provision_plugin_runner(tox_project: ToxProjectCreator, tmp_path: Path, plugin_testenv: str) -> None:
    # Ensure that testenv runner doesn't affect the provision env.
    log = tmp_path / "out.log"
    proj = tox_project(
        {"tox.ini": f"[tox]\nrequires=demo-pkg-inline\nlabels=l=py\n[{plugin_testenv}]\nrunner=example"},
    )
    prov_msg = (
        f"ROOT: will run in automatically provisioned tox, host {sys.executable} is missing"
        f" [requires (has)]: demo-pkg-inline"
    )

    result_env = proj.run("r", "-e", "py", "--result-json", str(log))
    result_env.assert_success()
    assert prov_msg in result_env.out

    result_label = proj.run("r", "-m", "l", "--result-json", str(log))
    result_label.assert_success()
    assert prov_msg in result_label.out


@pytest.mark.integration
def test_provision_plugin_runner_in_provision(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    # Ensure that provision environment can be explicitly configured.
    log = tmp_path / "out.log"
    proj = tox_project({"tox.ini": "[tox]\nrequires=somepkg123xyz\n[testenv:.tox]\nrunner=example"})
    with pytest.raises(KeyError, match="example"):
        proj.run("r", "-e", "py", "--result-json", str(log))


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_self")
def test_provision_conf_file_relative(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = demo-pkg-inline\nskipsdist=true\n"}, prj_path=tmp_path / "sub")
    project.run("c", "--conf", str(Path(project.path.name) / "tox.ini"), "-e", "py", from_cwd=tmp_path).assert_success()


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_self")
def test_provision_conf_file_absolute(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = demo-pkg-inline\nskipsdist=true\n"}, prj_path=tmp_path / "sub")
    project.run("c", "--conf", str(project.path / "tox.ini"), "-e", "py", from_cwd=tmp_path).assert_success()


def test_provision_acquires_file_lock(tox_project: ToxProjectCreator) -> None:
    lock_held_during_provision: dict[str, bool] = {}

    def _check_lock(request: ExecuteRequest) -> int | None:
        if request.run_id == "provision":
            lock_held_during_provision["held"] = (Path(request.env.get("TOX_ENV_DIR", "")) / "file.lock").exists()
            return 0
        return 0 if "install" in request.run_id else None

    project = tox_project({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"})
    project.patch_execute(_check_lock)
    project.run("r")
    assert lock_held_during_provision.get("held") is True


@pytest.mark.parametrize(
    ("files", "args", "removed"),
    [
        pytest.param({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"}, (), False, id="default"),
        pytest.param({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"}, ("-r",), True, id="flag"),
        pytest.param(
            {"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip\n[testenv:.tox]\nrecreate = true"},
            (),
            True,
            id="ini-setting",
        ),
        pytest.param(
            {"tox.toml": 'requires = ["tox<4.14"]\n[env_run_base]\npackage = "skip"\n[env.".tox"]\nrecreate = true'},
            (),
            True,
            id="toml-setting",
        ),
        pytest.param(
            {"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip\nrecreate = true"},
            (),
            False,
            id="run-base-setting-not-inherited",
        ),
        pytest.param(
            {"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip\n[testenv:.tox]\nrecreate = false"},
            ("-r",),
            False,
            id="setting-over-flag",
        ),
        pytest.param(
            {"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"},
            ("-r", "--no-recreate-provision"),
            False,
            id="flag-no-recreate-provision",
        ),
        pytest.param(
            {"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip\n[testenv:.tox]\nrecreate = true"},
            ("--no-recreate-provision",),
            False,
            id="setting-no-recreate-provision",
        ),
    ],
)
def test_provision_recreate(
    tox_project: ToxProjectCreator, files: dict[str, str], args: tuple[str, ...], removed: bool
) -> None:
    project = tox_project(files)
    marker: Final[Path] = project.path / ".tox" / ".tox" / "marker"
    project.patch_execute(lambda _request: 0)
    project.run("r").assert_success()
    marker.write_text("marker")

    result = project.run("r", *args)

    result.assert_success()
    assert (f"remove tox env folder {marker.parent}" in result.out) is removed
    assert marker.exists() is not removed


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
@pytest.mark.parametrize("target_files", [pytest.param(("keep",), id="existing"), pytest.param((), id="dangling")])
def test_provision_recreate_replaces_env_link_without_touching_target(
    tox_project: ToxProjectCreator, tmp_path: Path, target_files: tuple[str, ...]
) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"})
    outside: Final[Path] = tmp_path / "outside"
    for filename in target_files:
        outside.mkdir()
        (outside / filename).write_text("keep")
    env_dir: Final[Path] = project.path / ".tox" / ".tox"
    env_dir.parent.mkdir()
    env_dir.symlink_to(outside, target_is_directory=True)
    provisioned_with: list[str] = []

    def _record(request: ExecuteRequest) -> int | None:
        if request.run_id == "provision":
            provisioned_with.append(request.cmd[0])
        return 0

    project.patch_execute(_record)

    project.run("r", "-r").assert_success()

    assert not env_dir.is_symlink()
    assert [Path(python).parent.parent for python in provisioned_with] == [env_dir]
    assert (env_dir / "pyvenv.cfg").is_file()
    assert [(entry.name, entry.read_text()) for entry in outside.glob("*")] == [
        (filename, "keep") for filename in target_files
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks needs privileges on Windows")
def test_provision_work_dir_link_to_foreign_dir(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"})
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    (project.path / ".tox").symlink_to(outside, target_is_directory=True)
    execute_calls = project.patch_execute(lambda _request: 0)

    result = project.run("r")

    result.assert_failed()
    assert f"{project.path / '.tox'} links the work directory to a directory tox did not create" in result.out
    assert "Traceback" not in result.out + result.err
    assert [entry.name for entry in outside.iterdir()] == ["keep"]
    execute_calls.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions")
def test_provision_locks_legacy_work_dir_before_provisioned_tox(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"})
    work_dir: Final[Path] = project.path / ".tox"
    work_dir.mkdir()
    (work_dir / "planted").write_bytes(b"planted")
    work_dir.chmod(0o777)
    seen: dict[str, tuple[int, bool]] = {}

    def _check(request: ExecuteRequest) -> int | None:
        if request.run_id == "provision":
            seen["state"] = (stat.S_IMODE(work_dir.stat().st_mode), (work_dir / "planted").exists())
            return 0
        return 0 if "install" in request.run_id else None

    project.patch_execute(_check)
    project.run("r")
    assert seen == {"state": (0o700, False)}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory permissions")
def test_provision_reports_entry_owned_by_other_account(tox_project: ToxProjectCreator, mocker: MockerFixture) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = tox<4.14\n[testenv]\npackage = skip"})
    work_dir: Final[Path] = project.path / ".tox"
    work_dir.mkdir()
    planted: Final[Path] = work_dir / "planted"
    planted.write_bytes(b"planted")
    work_dir.chmod(0o777)
    original_lstat: Final[_Lstat] = os.lstat

    def lstat_as_other_account(path: Path, *, dir_fd: int | None = None) -> os.stat_result:
        values: Final[list[int | float]] = list(original_lstat(path, dir_fd=dir_fd))
        values[4] += int(path == planted)
        return os.stat_result(values)

    mocker.patch("tox.util.file_view.os.lstat", autospec=True, side_effect=lstat_as_other_account)

    project.run("r").assert_failed()
    result = project.run("r")  # the same command run again must not use the work dir tox refused to empty

    output: Final[str] = result.out + result.err
    result.assert_failed()
    assert f"{planted} is owned by uid" in output
    assert "Traceback" not in output
    assert planted.read_bytes() == b"planted"


def test_provision_accepts_missing_root(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'})

    project.run("l", "--root", str(tmp_path / "missing")).assert_success()


def test_provision_unrecognized_args_no_provision(tox_project: ToxProjectCreator) -> None:
    # When provisioning is not needed, unknown CLI args should still error.
    proj = tox_project({
        "tox.toml": """
            [env_run_base]
            package = "skip"
        """,
    })
    result = proj.run("r", "--some-unknown-flag")
    result.assert_failed()
    assert "unrecognized arguments: --some-unknown-flag" in result.out


def test_provision_unrecognized_args_mask_secret(tox_project: ToxProjectCreator) -> None:
    result: Final[ToxRunOutcome] = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n'}).run(
        "r", "--api-token=hunter2"
    )
    result.assert_failed()
    assert "--api-token=*******" in result.out
    assert "hunter2" not in result.out


@pytest.mark.parametrize(
    ("args", "option"),
    [
        pytest.param(("--no-provision=out.json",), "--no-provision", id="no-provision"),
        pytest.param(("--no-prov=out.json",), "--no-provision", id="no-provision-abbreviated"),
        pytest.param(("-xrequires=other",), "-x/--override", id="override"),
        pytest.param(("-rxrequires=other",), "-x/--override", id="override-in-cluster"),
        pytest.param(("--workdir=out",), "--workdir", id="workdir"),
        pytest.param(("--discover", "out"), "--discover", id="discover"),
        pytest.param(("--skip-env-install",), "--skip-env-install", id="skip-env-install"),
        pytest.param(("--runner", "virtualenv-pep-723"), "--runner", id="runner"),
        pytest.param(("value", "--workdir", "out"), "--workdir", id="behind-value"),
    ],
)
def test_provision_rejects_option_after_unknown_option(
    tox_project: ToxProjectCreator, mocker: MockerFixture, args: tuple[str, ...], option: str
) -> None:
    run_provision: Final[MockType] = mocker.patch("tox.provision.run_provision", autospec=True, return_value=0)
    project: Final[ToxProject] = tox_project({"tox.toml": 'requires = ["p"]\n'})

    result: Final[ToxRunOutcome] = project.run("r", "--plugin-option", *args)

    result.assert_failed(2)
    assert f"argument {option}: not allowed after the unrecognized argument --plugin-option," in result.err
    run_provision.assert_not_called()
    assert not (project.path / "out.json").exists()


def test_provision_rejects_option_after_unknown_option_masks_secret(tox_project: ToxProjectCreator) -> None:
    result: Final[ToxRunOutcome] = tox_project({"tox.toml": 'requires = ["p"]\n'}).run(
        "r", "--api-token=hunter2", "--workdir", "out"
    )

    result.assert_failed(2)
    assert "unrecognized argument --api-token=*******" in result.err
    assert "hunter2" not in result.err


def test_provision_rejects_option_after_unknown_flag_in_cluster(
    tox_project: ToxProjectCreator, mocker: MockerFixture
) -> None:
    run_provision: Final[MockType] = mocker.patch("tox.provision.run_provision", autospec=True, return_value=0)

    # argparse rejects the whole cluster before Python 3.12, and reports only its unknown tail since
    tox_project({"tox.toml": 'requires = ["p"]\n'}).run("r", "-rz", "--workdir=out").assert_failed(2)

    run_provision.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("--workdir", "out", "-x", "env_list=a", "--plugin-option", "value", "l"), id="command-last"),
        pytest.param(("-epy", "--workdir", "out", "-y", "value"), id="value-ends-like-unknown-flag"),
    ],
)
def test_provision_keeps_option_before_unknown_option(
    tox_project: ToxProjectCreator, mocker: MockerFixture, monkeypatch: MonkeyPatch, args: tuple[str, ...]
) -> None:
    monkeypatch.setenv("TOX_DISCOVER", "python")
    run_provision: Final[MockType] = mocker.patch("tox.provision.run_provision", autospec=True, return_value=0)

    tox_project({"tox.toml": 'requires = ["p"]\n'}).run(*args).assert_success()

    run_provision.assert_called_once()


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_self")
def test_provision_plugin_cli_options(tox_project: ToxProjectCreator, tmp_path: Path) -> None:
    # Tox should provision before rejecting CLI options from not-yet-installed plugins.
    log = tmp_path / "out.log"
    proj = tox_project({
        "tox.toml": """
            requires = ["demo-pkg-inline"]
            [env_run_base]
            package = "skip"
        """,
    })
    prov_msg = (
        f"ROOT: will run in automatically provisioned tox, host {sys.executable} is missing"
        f" [requires (has)]: demo-pkg-inline"
    )

    result = proj.run("r", "-e", "py", "--demo-plugin", "--result-json", str(log))
    result.assert_success()
    assert prov_msg in result.out


@pytest.mark.parametrize("subcommand", ["r", "p", "de", "l", "d", "c", "q", "e", "le"])
def test_provision_default_arguments_exists(tox_project: ToxProjectCreator, subcommand: str) -> None:
    ini = r"""
    [tox]
    requires =
        tox<4.14
    [testenv]
    package = skip
    """
    project = tox_project({"tox.ini": ini})
    project.patch_execute(lambda request: 0 if "install" in request.run_id else None)
    outcome = project.run(subcommand)
    missing = [
        argument
        for argument in ("result_json", "hash_seed", "discover", "list_dependencies")
        if not hasattr(outcome.state.conf.options, argument)
    ]
    assert missing == []


@pytest.mark.integration
@pytest.mark.usefixtures("_pypi_index_mirrored")
@pytest.mark.timeout(120)
def test_provision_install_pkg_pep517(
    tmp_path_factory: TempPathFactory,
    tox_project: ToxProjectCreator,
    pkg_builder: Callable[[Path, Path, Sequence[DistributionType], bool], Path],
) -> None:
    example = tmp_path_factory.mktemp("example")
    (example / "pyproject.toml").write_text("""
    [build-system]
    requires = ["setuptools"]
    build-backend = "setuptools.build_meta"
    [project]
    name = "skeleton"
    version = "0.1.1337"
    """)
    wheel = pkg_builder(example / "dist", example, ["wheel"], False)

    tox_ini = r"""
    [tox]
    requires = demo-pkg-inline
    [testenv]
    commands = python -c "print(42)"
    """
    project = tox_project({"tox.ini": tox_ini}, base=example)
    project.run("r", "-e", "py", "--installpkg", str(wheel), "--notest", "--no-list-dependencies").assert_success()


@pytest.mark.integration
@pytest.mark.timeout(120)
def test_install_pkg_only_in_test_environment(
    tox_project: ToxProjectCreator,
    tox_wheels: list[Path],
    demo_pkg_inline_wheel: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    project: Final[ToxProject] = tox_project({
        "tox.ini": "[tox]\nrequires = demo-pkg-inline\n[testenv]\ncommands = python -c 'import artifact'",
    })
    imports: Final[Path] = project.path / "imports.txt"
    artifact: Final[Path] = project.path / "artifact-1.0-py3-none-any.whl"
    with ZipFile(artifact, "w") as wheel:
        wheel.writestr(
            "artifact.py",
            f"import sys\nwith open({str(imports)!r}, 'a') as log:\n    print(sys.prefix, file=log)\n",
        )
        wheel.writestr("artifact-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: artifact\nVersion: 1.0\n")
        wheel.writestr("artifact-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        wheel.writestr("artifact-1.0.dist-info/entry_points.txt", "[tox]\nartifact = artifact\n")
        wheel.writestr("artifact-1.0.dist-info/RECORD", "")
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv(
        "PIP_FIND_LINKS", "\n".join(sorted({path.parent.as_uri() for path in [*tox_wheels, demo_pkg_inline_wheel]}))
    )

    result: Final[ToxRunOutcome] = project.run("run", "-e", "py", "--installpkg", str(artifact))

    result.assert_success()
    assert imports.read_text().splitlines() == [str(project.path / ".tox" / "py")]
    provision_env: Final[ToxEnv] = result.state.envs[".tox"]
    assert provision_env.conf["package"] == "skip"
    check_call([
        str(provision_env.conf.get("env_python", Path)),
        "-c",
        (
            "from importlib.metadata import version, distributions; "
            "assert version('demo-pkg-inline') == '1.0.0'; "
            "assert 'artifact' not in {dist.metadata['Name'] for dist in distributions()}"
        ),
    ])


def test_provision_colored_passed_to_subprocess(tox_project: ToxProjectCreator) -> None:

    captured_cmd = None

    def handle_provision(request: ExecuteRequest) -> int | None:
        nonlocal captured_cmd
        if "provision" in str(request.run_id):
            captured_cmd = request.cmd
        return 0

    ini = "[tox]\nrequires = tox>=999\n\n[testenv]\npackage = skip\ncommands = python -c 'pass'"
    project = tox_project({"tox.ini": ini})
    project.patch_execute(handle_provision)
    project.run("c", "--colored", "yes").assert_success()
    assert captured_cmd is not None, "provision command not captured"
    assert "--colored" in captured_cmd, f"--colored not in command: {captured_cmd}"
    assert "yes" in captured_cmd, f"'yes' not in command: {captured_cmd}"


def test_provision_no_recreate_json_pinned_tox(tox_project: ToxProjectCreator) -> None:
    # A == pin on tox lands in the report as the version, not an empty string.
    project = tox_project({"tox.ini": "[tox]\nrequires = tox==999\nskipsdist=true\n"})

    project.run("c", "-e", "py", "--no-provision", "out.json").assert_failed()
    requires = json.loads((project.path / "out.json").read_text())
    assert requires == {"minversion": "999", "requires": ["tox==999", "tox"]}


@pytest.mark.parametrize(
    ("tox_ini", "expected_requires"),
    [
        pytest.param(
            "[tox]\nmin_version = 999\nrequires = tox\nskipsdist=true\n",
            ["tox", "tox>=999"],
            id="bare_tox_before_min_version",
        ),
        pytest.param(
            "[tox]\nmin_version = 999\nrequires = tox<1000\nskipsdist=true\n",
            ["tox<1000", "tox>=999"],
            id="upper_bound_before_min_version",
        ),
        pytest.param(
            "[tox]\nmin_version = 999\nrequires = tox>=4\nskipsdist=true\n",
            ["tox>=4", "tox>=999"],
            id="lower_bound_before_min_version",
        ),
        pytest.param(
            "[tox]\nmin_version = 999\nrequires = tox==998.*\nskipsdist=true\n",
            ["tox==998.*", "tox>=999"],
            id="wildcard_pin_before_min_version",
        ),
        pytest.param(
            "[tox]\nmin_version = 999\nrequires = tox>=1000; python_version < '3'\nskipsdist=true\n",
            ['tox>=1000; python_version < "3"', "tox>=999"],
            id="inactive_marker_ignored",
        ),
        pytest.param(
            "[tox]\nrequires = TOX>=999\nskipsdist=true\n",
            ["TOX>=999", "tox"],
            id="uppercase_tox_requirement",
        ),
    ],
)
def test_provision_no_recreate_json_minversion_from_matching_tox_req(
    tox_project: ToxProjectCreator, tox_ini: str, expected_requires: list[str]
) -> None:
    project = tox_project({"tox.ini": tox_ini})

    project.run("c", "-e", "py", "--no-provision", "out.json").assert_failed()
    requires = json.loads((project.path / "out.json").read_text())
    assert requires == {"minversion": "999", "requires": expected_requires}


def test_provision_no_recreate_json_compatible_release_tox(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nmin_version = 4\nrequires = tox~=999.0\nskipsdist=true\n"})

    project.run("c", "-e", "py", "--no-provision", "out.json").assert_failed()
    requires = json.loads((project.path / "out.json").read_text())
    assert requires == {"minversion": "999.0", "requires": ["tox~=999.0", "tox>=4"]}


def test_provision_reports_work_dir_file(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.ini": "[tox]\nrequires = tox>=99\n[testenv]\npackage=skip", ".tox": ""})

    result = project.run("r")

    result.assert_failed()
    assert f"cannot create the directory {project.path / '.tox'}: a file is in the way" in result.out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX path repair")
def test_provision_reports_root_file(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": '[env_run_base]\npackage = "skip"\n', "a_file": ""})

    result = project.run("l", "--root", str(project.path / "a_file"))

    result.assert_failed()
    assert f"ROOT: HandledError| [Errno 20] Not a directory: '{project.path.resolve() / 'a_file'}'" in result.out
