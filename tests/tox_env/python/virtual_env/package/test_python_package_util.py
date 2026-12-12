from __future__ import annotations

import io
import re
import sys
import tarfile
from itertools import zip_longest
from pathlib import Path
from stat import S_IMODE
from typing import TYPE_CHECKING, Final

import pytest
from packaging.requirements import Requirement
from pyproject_api import SubprocessFrontend

from tox.tox_env.errors import Fail
from tox.tox_env.python.package import SelfRequirements
from tox.tox_env.python.virtual_env.package.util import dependencies_with_extras, safe_extractall

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

from importlib.metadata import Distribution, PathDistribution


@pytest.fixture(scope="session")
def pkg_with_extras(pkg_with_extras_project: Path) -> PathDistribution:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(pkg_with_extras_project)[:-1])
    result = frontend.prepare_metadata_for_build_wheel(pkg_with_extras_project / "meta")
    assert result is not None
    return Distribution.at(result.metadata)


def test_load_dependency_no_extra(pkg_with_extras: PathDistribution) -> None:
    requires = pkg_with_extras.requires
    assert requires is not None
    result = dependencies_with_extras([Requirement(i) for i in requires], set(), "")
    for left, right in zip_longest(result, (Requirement("platformdirs>=4.3.8"), Requirement("colorama>=0.4.6"))):
        assert isinstance(right, Requirement)
        assert str(left) == str(right)


def test_load_dependency_many_extra(pkg_with_extras: PathDistribution) -> None:
    py_ver = ".".join(str(i) for i in sys.version_info[0:2])
    requires = pkg_with_extras.requires
    assert requires is not None
    result = dependencies_with_extras([Requirement(i) for i in requires], {"docs", "testing"}, "")
    exp = [
        Requirement("platformdirs>=4.3.8"),
        Requirement("colorama>=0.4.6"),
        Requirement(f'covdefaults>=1.2; python_version == "2.7" or python_version == "{py_ver}"'),
        Requirement(f'pytest>=5.4.1; python_version == "{py_ver}"'),
        Requirement("sphinx>=3"),
        Requirement("sphinx-rtd-theme<1,>=0.4.3"),
    ]
    for left, right in zip_longest(result, exp):
        assert isinstance(right, Requirement)
        assert str(left) == str(right)


def test_loads_deps_recursive_extras() -> None:
    requires = [
        Requirement("no-extra"),
        Requirement('dep1[magic]; extra=="dev"'),
        Requirement('dep1; extra=="test"'),
        Requirement('dep2[a,b]; extra=="test"'),
        Requirement('dep3; extra=="docs"'),
        Requirement('name; extra=="dev"'),
        Requirement('name[test]; extra=="dev"'),
    ]
    result = dependencies_with_extras(requires, {"dev"}, "name")
    assert [str(i) for i in result] == ["no-extra", "dep1[magic]", "dep1", "dep2[a,b]"]


@pytest.mark.parametrize(
    ("requires", "expected"),
    [
        pytest.param(
            [
                Requirement('six; extra == "dev"'),
                Requirement('name[dev]; python_version < "3.0" and extra == "all"'),
            ],
            ['six; python_version < "3.0"'],
            id="single",
        ),
        pytest.param(
            [
                Requirement('six; extra == "dev"'),
                Requirement('name[dev]; python_version < "3.0" and extra == "all"'),
                Requirement('name[all]; sys_platform == "win32" and extra == "dev"'),
            ],
            [
                'six; python_version < "3.0"',
            ],
            id="cycle",
        ),
    ],
)
def test_recursive_extra_keeps_marker_of_self_reference(requires: list[Requirement], expected: list[str]) -> None:
    assert [str(requirement) for requirement in dependencies_with_extras(requires, {"all"}, "name")] == expected


def test_recursive_extra_combines_markers_through_nested_self_references() -> None:
    requires: Final[list[Requirement]] = [
        Requirement('six; implementation_name == "cpython" and extra == "dev"'),
        Requirement('name[dev]; sys_platform == "win32" and extra == "mid"'),
        Requirement('name[mid]; python_version < "3.0" and extra == "all"'),
        Requirement('name[dev]; extra == "other"'),
    ]
    assert [str(requirement) for requirement in dependencies_with_extras(requires, {"all", "other"}, "name")] == [
        'six; implementation_name == "cpython"',
        'six; python_version < "3.0" and sys_platform == "win32" and implementation_name == "cpython"',
    ]


def test_loads_deps_recursive_extras_non_canonical_name() -> None:
    # A self-referential extra resolves even when the package name is not canonical.
    requires = [
        Requirement('dep1; extra == "dev"'),
        Requirement('my-pkg[sub]; extra == "dev"'),
        Requirement('dep2; extra == "sub"'),
    ]
    result = dependencies_with_extras(requires, {"dev"}, "my_pkg")
    assert sorted(str(i) for i in result) == ["dep1", "dep2"]


@pytest.mark.parametrize("extras", ["extras1", "extras2"])
def test_load_dependency_requirement_or_extras(extras: str) -> None:
    requires = [Requirement('filelock<4.0.0,>=3.9.0; extra == "extras1" or extra == "extras2"')]
    result = dependencies_with_extras(requires, {extras}, "")
    assert [str(r) for r in result] == ["filelock<4.0.0,>=3.9.0"]


@pytest.mark.parametrize("extra", ["extras1", "extras2", "extras3"])
def test_load_dependency_requirement_many_or_extras(extra: str) -> None:
    requires = [Requirement('filelock<4.0.0,>=3.9.0; extra == "extras1" or extra == "extras2" or extra == "extras3"')]
    result = dependencies_with_extras(requires, {extra}, "")
    assert [str(r) for r in result] == ["filelock<4.0.0,>=3.9.0"]


@pytest.mark.parametrize(
    ("marker", "extras", "expected"),
    [
        pytest.param('"dev" == extra', {"dev"}, ["six"], id="selected"),
        pytest.param('"dev" == extra', set(), [], id="no-extras"),
        pytest.param('"dev" == extra', {"other"}, [], id="other-extra"),
        pytest.param('"my_extra" == extra', {"my-extra"}, ["six"], id="normalized-name"),
        pytest.param(
            'python_version < "4" and "dev" == extra', {"dev"}, ['six; python_version < "4"'], id="keeps-python-marker"
        ),
        pytest.param('"dev" == extra or "test" == extra', {"test"}, ["six"], id="or-expression"),
    ],
)
def test_reversed_extra_markers(marker: str, extras: set[str], expected: list[str]) -> None:
    result = dependencies_with_extras([Requirement(f"six; {marker}")], extras, "name")
    assert [str(requirement) for requirement in result] == expected


@pytest.mark.parametrize(
    ("marker", "extras", "systems"),
    [
        pytest.param('python_version >= "3" and extra == "dev" and os_name == "nt"', {"dev"}, {"nt"}, id="middle"),
        pytest.param('extra == "dev" or os_name == "nt"', {"dev"}, {"nt", "posix"}, id="or-selected"),
        pytest.param('extra == "dev" or os_name == "nt"', set(), {"nt"}, id="or-unselected"),
        pytest.param('os_name == "nt" or extra == "dev" and python_version < "3"', {"dev"}, {"nt"}, id="precedence"),
        pytest.param('(os_name == "nt" or extra == "dev") and python_version < "3"', {"dev"}, set(), id="parentheses"),
        pytest.param(
            'os_name == "posix" and ((os_name == "posix" or os_name == "nt")) and extra == "dev"',
            {"dev"},
            {"posix"},
            id="redundant-parentheses",
        ),
        pytest.param('extra == "dev" and extra == "test"', {"dev", "test"}, set(), id="distinct-extras"),
        pytest.param('extra != "dev" and extra != "" and os_name == "nt"', {"test"}, {"nt"}, id="inequality"),
        pytest.param('"test" in extra and os_name == "posix"', {"testing"}, {"posix"}, id="membership"),
    ],
)
def test_compound_extra_marker(marker: str, extras: set[str], systems: set[str]) -> None:
    result = [
        Requirement(str(req)) for req in dependencies_with_extras([Requirement(f"six; {marker}")], extras, "name")
    ]
    assert {
        system
        for system in ("nt", "posix")
        if any(
            req.marker is None or req.marker.evaluate({"os_name": system, "python_version": "3.14"}) for req in result
        )
    } == systems


def test_compound_marker_through_self_reference() -> None:
    requires = [
        Requirement('name[dev]; extra == "all" and (os_name == "posix" or os_name == "nt")'),
        Requirement('six; python_version >= "3" and extra == "dev" and implementation_name == "pypy"'),
    ]
    assert dependencies_with_extras(requires, {"all"}, "name") == [
        Requirement(
            'six; (os_name == "posix" or os_name == "nt") and (python_version >= "3" and implementation_name == "pypy")'
        )
    ]


def test_unconditional_self_reference_covers_conditional_paths() -> None:
    requires = [
        Requirement('name[sub]; extra != "dev" or os_name == "nt"'),
        Requirement('six; extra == "sub"'),
    ]
    assert dependencies_with_extras(requires, {"dev"}, "name") == [Requirement("six")]


def test_compound_self_requirement_uses_normalized_extra() -> None:
    constraints = SelfRequirements()
    requires = [Requirement('name[sub]>=2; (extra == "Dev_Tools" and os_name == "posix")')]
    dependencies_with_extras(requires, {"dev-tools"}, "name", self_requirements=constraints)
    with pytest.raises(Fail, match="local package name 1 does not satisfy its own requirement"):
        constraints.validate("1", {"dev-tools"}, lambda: {"os_name": "posix"})


def test_reversed_extra_marker_in_self_reference() -> None:
    requires = [
        Requirement('name[sub]; python_version < "4" and "dev" == extra'),
        Requirement('six; "sub" == extra'),
    ]
    result = dependencies_with_extras(requires, {"dev"}, "name")
    assert [str(requirement) for requirement in result] == ['six; python_version < "4"']


@pytest.mark.parametrize("marker", ['os_name == "extra"', '"extra" == os_name'])
def test_extra_literal_is_not_an_extra_marker(marker: str) -> None:
    requirement = Requirement(f"six; {marker}")
    assert dependencies_with_extras([requirement], set(), "name") == [requirement]


def test_validate_extras_unknown() -> None:
    with pytest.raises(Fail, match=r"extras not found for package pkg: typo \(available: alpha, beta\)"):
        dependencies_with_extras([], {"typo"}, "pkg", available_extras={"alpha", "beta"})


def test_validate_extras_valid() -> None:
    requires = [Requirement('A; extra == "alpha"')]
    result = dependencies_with_extras(requires, {"alpha"}, "pkg", available_extras={"alpha", "beta"})
    assert [str(r) for r in result] == ["A"]


def test_validate_extras_none_skips_validation() -> None:
    result = dependencies_with_extras([], {"nonexistent"}, "pkg", available_extras=None)
    assert result == []


def test_validate_extras_empty_requested() -> None:
    result = dependencies_with_extras([], set(), "pkg", available_extras={"alpha"})
    assert result == []


def test_validate_extras_normalization() -> None:
    requires = [Requirement('A; extra == "my-extra"')]
    result = dependencies_with_extras(requires, {"my-extra"}, "pkg", available_extras={"my_extra"})
    assert [str(r) for r in result] == ["A"]


def test_validate_extras_no_available() -> None:
    with pytest.raises(Fail, match=r"extras not found for package pkg: alpha \(available: none\)"):
        dependencies_with_extras([], {"alpha"}, "pkg", available_extras=set())


def test_extras_underscore_hyphen_matching() -> None:
    # Extras with underscores in tox.ini should match hyphens in metadata markers (#3433).
    requires = [
        Requirement('dep-a; extra == "kebab-case"'),
        Requirement('dep-b; extra == "snake-case"'),
        Requirement('dep-c; extra == "kebab-case-2"'),
    ]
    result = dependencies_with_extras(requires, {"kebab-case", "snake_case", "kebab-case-2"}, "pkg")
    assert sorted(str(r) for r in result) == ["dep-a", "dep-b", "dep-c"]


def test_extras_underscore_in_markers() -> None:
    # Extras with underscores in markers should match hyphens in tox.ini (#3433).
    requires = [
        Requirement('dep-a; extra == "snake_case"'),
    ]
    result = dependencies_with_extras(requires, {"snake-case"}, "pkg")
    assert [str(r) for r in result] == ["dep-a"]


def test_extras_normalization_with_recursive() -> None:
    # Recursive extras with underscores should be resolved correctly (#3433).
    requires = [
        Requirement('dep1; extra == "my-extra"'),
        Requirement('name[sub_extra]; extra == "my-extra"'),
        Requirement('dep2; extra == "sub-extra"'),
    ]
    result = dependencies_with_extras(requires, {"my_extra"}, "name")
    assert sorted(str(r) for r in result) == ["dep1", "dep2"]


@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_regular(tmp_path: Path) -> None:
    archive: Final[Path] = _make_tar(tmp_path / "ok.tar.gz", [("dir", "pkg-1.0", ""), ("file", "pkg-1.0/a.txt", "hi")])
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar:
        safe_extractall(tar, dest)
    assert (dest / "pkg-1.0" / "a.txt").read_text() == "hi"


def _make_tar(path: Path, members: list[tuple[str, str, str]]) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for kind, name, value in members:
            info: tarfile.TarInfo = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            elif kind in {"sym", "hard"}:
                info.type = tarfile.SYMTYPE if kind == "sym" else tarfile.LNKTYPE
                info.linkname = value
                tar.addfile(info)
            else:
                data: bytes = value.encode()
                info.mode = 0o644
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return path


@pytest.mark.parametrize(
    ("members", "bad"),
    [
        pytest.param([("file", "../escape.txt", "evil")], "../escape.txt", id="traversal"),
        pytest.param(
            [("dir", "evil-1.0", ""), ("sym", "evil-1.0/escape", "{outside}"), ("file", "evil-1.0/escape/v.txt", "x")],
            "evil-1.0/escape",
            id="absolute-symlink",
        ),
        pytest.param(
            [
                ("dir", "evil-1.0", ""),
                ("sym", "evil-1.0/escape", "../../outside"),
                ("file", "evil-1.0/escape/v.txt", "x"),
            ],
            "evil-1.0/escape",
            id="relative-symlink",
        ),
        pytest.param([("hard", "evil-1.0/v.txt", "../outside/victim.txt")], "evil-1.0/v.txt", id="hardlink"),
    ],
)
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_rejects_link_escape(
    tmp_path: Path,
    members: list[tuple[str, str, str]],
    bad: str,
) -> None:
    outside: Final[Path] = tmp_path / "outside"
    outside.mkdir()
    victim: Final[Path] = outside / "victim.txt"
    victim.write_text("original")
    archive: Final[Path] = _make_tar(
        tmp_path / "evil.tar.gz", [(kind, name, value.format(outside=outside)) for kind, name, value in members]
    )
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar, pytest.raises(Fail, match=re.escape(f"cannot extract tar member {bad!r} into")):
        safe_extractall(tar, dest)
    assert (victim.read_text(), (outside / "v.txt").exists()) == ("original", False)


@pytest.mark.parametrize(
    "kind",
    [
        pytest.param(tarfile.FIFOTYPE, id="fifo"),
        pytest.param(tarfile.CHRTYPE, id="char-device"),
        pytest.param(b"Z", id="unknown-type"),
    ],
)
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_rejects_special_file(tmp_path: Path, kind: bytes) -> None:
    archive: Final[Path] = tmp_path / "special.tar"
    with tarfile.open(archive, "w") as tar:
        info = tarfile.TarInfo("pkg/node")
        info.type = kind
        tar.addfile(info)
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar, pytest.raises(Fail, match="cannot extract tar member 'pkg/node' into"):
        safe_extractall(tar, dest)
    assert not (dest / "pkg" / "node").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlink support")
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_rejects_hardlink_to_symlink(tmp_path: Path) -> None:
    # copied to the hard link's place, the symlink's relative target would point outside
    archive: Final[Path] = _make_tar(
        tmp_path / "evil.tar.gz", [("dir", "a/b", ""), ("sym", "a/b/s", "../x"), ("hard", "h", "a/b/s")]
    )
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar, pytest.raises(Fail, match="cannot extract tar member 'h' into"):
        safe_extractall(tar, dest)
    assert not (dest / "h").is_symlink()


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlink support")
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_normalizes_symlink_target(tmp_path: Path) -> None:
    # unnormalized, L -> d/../secret would leave the destination once d -> . exists
    archive: Final[Path] = _make_tar(tmp_path / "evil.tar.gz", [("sym", "L", "d/../secret"), ("sym", "d", ".")])
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar:
        safe_extractall(tar, dest)
    assert (dest / "L").readlink() == Path("secret")


@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_creates_nothing_outside_for_dotdot_name(tmp_path: Path) -> None:
    archive: Final[Path] = _make_tar(tmp_path / "evil.tar.gz", [("file", "x/../../sibling/../dest/f", "data")])
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar:
        safe_extractall(tar, dest)
    assert (sorted(p.name for p in tmp_path.iterdir()), [p.name for p in dest.iterdir()]) == (
        ["dest", "evil.tar.gz"],
        ["f"],
    )


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlink support")
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_keeps_chained_symlink_inside(tmp_path: Path) -> None:
    # a/b/x -> y/../.. would escape through a/b/y -> ../.. unless its target is normalized first
    archive: Final[Path] = _make_tar(
        tmp_path / "evil.tar.gz",
        [("dir", "a", ""), ("dir", "a/b", ""), ("sym", "a/b/y", "../.."), ("sym", "a/b/x", "y/../..")],
    )
    dest: Final[Path] = tmp_path / "dest"
    dest.mkdir()
    with tarfile.open(archive) as tar:
        safe_extractall(tar, dest)
    assert (dest / "a" / "b" / "x").resolve() == dest.resolve() / "a"


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX file modes")
@pytest.mark.parametrize("extract_mode", [pytest.param("fallback", id="fallback")], indirect=True)
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_legacy_link_copy(tmp_path: Path, mocker: MockerFixture) -> None:
    archive = tmp_path / "link.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        link = tarfile.TarInfo("link")
        link.type, link.linkname = tarfile.SYMTYPE, "target"
        tar.addfile(link)
        target = tarfile.TarInfo("target")
        target.mode = 0o677  # Execute bits for group and other are ignored if owner cannot execute.
        target.size = 2
        tar.addfile(target, io.BytesIO(b"hi"))
    mocker.patch("tarfile.os.symlink", autospec=True, side_effect=OSError)

    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        # a second extraction shows the archive's own members were restored after the first
        safe_extractall(tar, tmp_path / "first")
        safe_extractall(tar, tmp_path / "second")
        assert tar.getmembers() is members

    assert members[1].mode == 0o677
    assert [
        (
            (dest / "link").read_bytes(),
            S_IMODE((dest / "link").stat().st_mode),
            S_IMODE((dest / "target").stat().st_mode),
        )
        for dest in (tmp_path / "first", tmp_path / "second")
    ] == [(b"hi", 0o644, 0o644)] * 2


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX ownership")
@pytest.mark.parametrize("extract_mode", [pytest.param("fallback", id="fallback")], indirect=True)
@pytest.mark.usefixtures("extract_mode")
def test_safe_extractall_legacy_ignores_archived_owner(tmp_path: Path, mocker: MockerFixture) -> None:
    archive = tmp_path / "owned.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        member = tarfile.TarInfo("owned.txt")
        member.uid, member.gid, member.uname, member.gname = 4242, 4242, "root", "root"
        tar.addfile(member)
    # tarfile applies the archived owner only when it runs as root
    mocker.patch("tarfile.os.geteuid", autospec=True, return_value=0)
    chown = mocker.patch("tarfile.os.chown", autospec=True)

    with tarfile.open(archive) as tar:
        safe_extractall(tar, tmp_path / "dest")

    assert chown.call_args_list == [mocker.call(str(tmp_path / "dest" / "owned.txt"), -1, -1)]
