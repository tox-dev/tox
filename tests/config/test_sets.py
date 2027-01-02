from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, TypeVar

import pytest

from tox.config.cli.parser import Parsed
from tox.config.loader.memory import MemoryLoader
from tox.config.main import Config
from tox.config.sets import ConfigSet, EnvConfigSet
from tox.config.source.api import Section
from tox.config.types import Command
from tox.report import HandledError
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tests.conftest import ToxIniCreator
    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome

ConfBuilder = Callable[[str], ConfigSet]


@pytest.fixture(name="conf_builder")
def _conf_builder(tox_ini_conf: ToxIniCreator) -> ConfBuilder:
    def _make(conf_str: str) -> ConfigSet:
        return tox_ini_conf(f"[tox]\nenvlist=py39\n[testenv]\n{conf_str}").get_env("py39")

    return _make


def test_config_str(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("deps-x = 1\n    other: 2")
    config_set.add_config(keys="deps-x", of_type=str, default="", desc="ok")
    result = config_set["deps-x"]
    assert result == "1"


def test_config_path(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("path = path")
    config_set.add_config(keys="path", of_type=Path, default=Path(), desc="path")
    path_materialize = config_set["path"]
    assert path_materialize == Path("path")


def test_constant_install_command_reference(tox_ini_conf: ToxIniCreator) -> None:
    env = tox_ini_conf("[testenv:py]").get_env("py")
    command = Command(["custom-installer"])
    env.add_constant(keys="install_command", value=command, desc="custom installer")
    assert env.configured_install_command([]) == command


def test_package_root_discovery_leaves_core_cache_empty(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    loader = MemoryLoader(package_root=Path("service root"))
    core.loaders.insert(0, loader)
    discovered = core.package_root_for_discovery()
    loader.raw["package_root"] = Path("updated")
    root = core.get("tox_root", Path)
    assert (discovered, core.get("package_root", Path)) == (root / "service root", root / "updated")


def test_package_root_discovery_preserves_explicit_overwrite(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    root = core.get("tox_root", Path)
    next(conf for conf in core.get_configs() if next(iter(conf.keys)) == "package_root").overwrite(root / "overwritten")
    assert core.package_root_for_discovery() == root / "overwritten"


def test_invalidate_preserves_explicit_overwrite(conf_builder: ConfBuilder) -> None:
    config = conf_builder("setting = from file")
    definition = config.add_config("setting", of_type=str, default="", desc="setting")
    definition.overwrite("from plugin")
    definition.invalidate_cache()
    assert config.get("setting", str) == "from plugin"


def test_config_set(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("set = 1\n 2\n 3")
    config_set.add_config(keys="set", of_type=set[int], default=set(), desc="set")
    set_materialize = config_set["set"]
    assert set_materialize == {1, 2, 3}


def test_config_optional_none(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("")
    config_set.add_config(
        keys="optional_none",
        of_type=int | None,
        default=None,
        desc="optional_none",
    )
    optional_none = config_set["optional_none"]
    assert optional_none is None


def test_config_dict(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("dict = a=1\n  b=2\n  c=3")
    config_set.add_config(keys="dict", of_type=dict[str, int], default={}, desc="dict")
    dict_val = config_set["dict"]
    assert dict_val == OrderedDict([("a", 1), ("b", 2), ("c", 3)])


def test_config_bad_type(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("crazy = something-bad")

    config_set.add_config(keys="crazy", of_type=TypeVar, default=TypeVar("V"), desc="crazy")  # ty: ignore[invalid-legacy-type-variable] # the test needs a type the converter cannot handle, to reach its error path
    with pytest.raises(HandledError) as context:
        assert config_set["crazy"]
    assert str(context.value) == f"failed to load py39.crazy: something-bad cannot cast to {TypeVar!r}"


def test_config_bad_dict(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("bad_dict = something")

    config_set.add_config(keys="bad_dict", of_type=dict[str, str], default={}, desc="bad_dict")
    with pytest.raises(HandledError) as context:
        assert config_set["bad_dict"]
    assert (
        str(context.value)
        == "failed to load py39.bad_dict: dictionary lines must be of form key=value, found 'something'"
    )


def test_config_bad_bool(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("bad_bool = whatever")
    config_set.add_config(keys="bad_bool", of_type=bool, default=False, desc="bad_bool")
    with pytest.raises(HandledError) as context:
        assert config_set["bad_bool"]
    error = "value 'whatever' cannot be transformed to bool, valid: , 0, 1, false, no, off, on, true, yes"
    assert str(context.value) == f"failed to load py39.bad_bool: {error}"


def test_config_constant(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("")
    config_set.add_constant(keys="a", value=1, desc="ok")
    const = config_set["a"]
    assert const == 1


def test_config_lazy_constant(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("")
    config_set.add_constant(keys="b", value=lambda: 2, desc="ok")
    lazy_const = config_set["b"]
    assert lazy_const == 2


def test_config_redefine_constant_fail(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("path = path")
    config_set.add_constant(keys="path", desc="desc", value="value")
    msg = (
        "duplicate configuration definition for py39:\n"
        "has: ConfigConstantDefinition(keys=('path',), desc=desc, value=value)\n"
        "new: ConfigConstantDefinition(keys=('path',), desc=desc2, value=value)"
    )
    with pytest.raises(ValueError, match=re.escape(msg)):
        config_set.add_constant(keys="path", desc="desc2", value="value")


def test_config_redefine_dynamic_fail(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("path = path")
    config_set.add_config(keys="path", of_type=str, default="default_1", desc="path")
    msg = (
        "duplicate configuration definition for py39:\n"
        "has: ConfigDynamicDefinition(keys=('path',), desc=path, of_type=<class 'str'>, default=default_1)\n"
        "new: ConfigDynamicDefinition(keys=('path',), desc=path, of_type=<class 'str'>, default=default_2)"
    )
    with pytest.raises(ValueError, match=re.escape(msg)):
        config_set.add_config(keys="path", of_type=str, default="default_2", desc="path")


def test_core_config_redefine_matching_keeps_first(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    first = core.add_config(["duplicate", "duplicate_alias"], of_type=str, default="default", desc="duplicate")

    duplicate = core.add_config(["duplicate", "duplicate_alias"], of_type=str, default="default", desc="duplicate")

    assert duplicate is first
    assert core.get("duplicate", str) == "default"
    assert core.get("duplicate_alias", str) == "default"


def test_core_config_redefine_desc_differs_keeps_first(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    first = core.add_config(["duplicate", "duplicate_alias"], of_type=str, default="default", desc="first wording")

    duplicate = core.add_config(["duplicate", "duplicate_alias"], of_type=str, default="default", desc="second wording")

    assert duplicate is first
    assert core.get("duplicate", str) == "default"
    assert core.get("duplicate_alias", str) == "default"


def test_core_config_redefine_new_alias_fails(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    core.add_config("duplicate", of_type=str, default="default", desc="duplicate")

    with pytest.raises(ValueError, match="duplicate configuration definition for tox"):
        core.add_config(["duplicate", "duplicate_alias"], of_type=str, default="default", desc="duplicate")

    assert core.get("duplicate", str) == "default"
    assert "duplicate_alias" not in core


def test_core_config_redefine_matching_partial_keeps_first(tox_ini_conf: ToxIniCreator) -> None:
    def post_process(value: str, suffix: str) -> str:
        return f"{value}{suffix}"

    core = tox_ini_conf("[tox]").core
    first = core.add_config(
        "duplicate",
        of_type=str,
        default="default",
        desc="duplicate",
        post_process=partial(post_process, suffix=""),
    )

    duplicate = core.add_config(
        "duplicate",
        of_type=str,
        default="default",
        desc="duplicate",
        post_process=partial(post_process, suffix=""),
    )

    assert duplicate is first


def test_core_config_redefine_matching_bound_method_keeps_first(tox_ini_conf: ToxIniCreator) -> None:
    root = Path.cwd()
    core = tox_ini_conf("[tox]").core
    first = core.add_config(
        "duplicate",
        of_type=Path,
        default=root,
        desc="duplicate",
        post_process=root.joinpath,
    )

    duplicate = core.add_config(
        "duplicate",
        of_type=Path,
        default=root,
        desc="duplicate",
        post_process=root.joinpath,
    )

    assert duplicate is first


def test_core_config_redefine_different_post_process_fails(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    core.add_config(
        "duplicate",
        of_type=str,
        default="default",
        desc="duplicate",
        post_process=str.strip,
    )

    with pytest.raises(ValueError, match="duplicate configuration definition for tox"):
        core.add_config(
            "duplicate",
            of_type=str,
            default="default",
            desc="duplicate",
            post_process=str.title,
        )

    assert core.get("duplicate", str) == "default"


def test_core_config_redefine_different_core_key_preserves_first(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    root = core.get("tox_root", Path)
    before = core.get("package_root", Path)

    with pytest.raises(ValueError, match="duplicate configuration definition for tox"):
        core.add_config("package_root", of_type=Path, default=root / "plugin", desc="plugin default")

    assert core.get("package_root", Path) == before
    assert core.get("setupdir", Path) == before


def test_core_config_redefine_alias_collision_fails(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    before = core.get("package_root", Path)

    with pytest.raises(ValueError, match="duplicate configuration definition for tox"):
        core.add_config(["plugin_root", "setupdir"], of_type=Path, default=before / "plugin", desc="plugin")

    registered = {next(iter(conf.keys)) for conf in core.get_configs()}
    assert "package_root" in registered
    assert "plugin_root" not in registered
    assert "plugin_root" not in core
    assert core.get("package_root", Path) == before
    assert core.get("setupdir", Path) == before


def test_env_config_redefine_alias_collision_fails(tox_ini_conf: ToxIniCreator) -> None:
    env = tox_ini_conf("[testenv:py]\nold = configured").get_env("py")
    env.add_config(["primary", "old"], of_type=str, default="base", desc="setting")

    with pytest.raises(ValueError, match="duplicate configuration definition for py"):
        env.add_constant(["plugin", "old"], desc="plugin", value=42)

    assert "plugin" not in env
    with pytest.raises(KeyError):
        env["plugin"]
    assert env["primary"] == env["old"] == "configured"


def test_env_config_redefine_fresh_alias_keeps_env(tox_ini_conf: ToxIniCreator) -> None:
    env = tox_ini_conf("[testenv:py]\nold = configured").get_env("py")
    env.add_config(["primary", "old"], of_type=str, default="base", desc="setting")

    env.add_constant(["plugin", "plugin_alias"], desc="plugin", value=42)

    assert (env["plugin"], env["plugin_alias"]) == (42, 42)
    assert env["primary"] == env["old"] == "configured"


def test_core_config_redefine_fresh_alias_keeps_core(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    before = core.get("package_root", Path)

    core.add_config(["plugin_root", "plugin_alias"], of_type=Path, default=before / "plugin", desc="plugin")

    assert core.get("package_root", Path) == before
    assert core.get("setupdir", Path) == before
    assert core.get("plugin_root", Path) == before / "plugin"
    assert core.get("plugin_alias", Path) == before / "plugin"


def test_core_config_redefine_different_fails(tox_ini_conf: ToxIniCreator) -> None:
    core = tox_ini_conf("[tox]").core
    core.add_config("duplicate", of_type=str, default="first", desc="duplicate")
    msg = (
        "duplicate configuration definition for tox:\n"
        "has: ConfigDynamicDefinition(keys=('duplicate',), desc=duplicate, of_type=<class 'str'>, default=first)\n"
        "new: ConfigDynamicDefinition(keys=('duplicate',), desc=duplicate, of_type=<class 'str'>, default=second)"
    )
    with pytest.raises(ValueError, match=re.escape(msg)):
        core.add_config("duplicate", of_type=str, default="second", desc="duplicate")


def test_config_dynamic_not_equal(conf_builder: ConfBuilder) -> None:
    config_set = conf_builder("")
    path = config_set.add_config(keys="path", of_type=Path, default=Path(), desc="path")
    paths = config_set.add_config(keys="paths", of_type=Path, default=Path(), desc="path")
    assert path != paths


def test_define_custom_set(tox_project: ToxProjectCreator) -> None:
    class MagicConfigSet(ConfigSet):
        SECTION = Section(None, "magic")

        @override
        def register_config(self) -> None:
            self.add_config("a", of_type=int, default=0, desc="number")
            self.add_config("b", of_type=str, default="", desc="string")

    result = tox_project({"tox.ini": "[testenv]\npackage=skip\n[A]\na=1\n[magic]\nb = ok"}).run()
    section = MagicConfigSet.SECTION
    conf = result.state.conf.get_section_config(section, base=["A"], of_type=MagicConfigSet, for_env=None)
    assert (conf["a"], conf["b"]) == (1, "ok")
    exp = "MagicConfigSet(loaders=[IniLoader(section=magic, overrides={}), IniLoader(section=A, overrides={})])"
    assert repr(conf) == exp

    assert isinstance(result.state.conf._options, Parsed)  # ruff:ignore[private-member-access]  # internal state


def test_do_not_allow_create_config_set(mocker: MockerFixture) -> None:
    with pytest.raises(TypeError, match="Can't instantiate"):
        ConfigSet(mocker.create_autospec(Config))  # ty: ignore[missing-argument, abstract-class-instantiation] # the test proves the runtime rejects the same invalid call ty reports


def test_set_env_raises_on_non_str(mocker: MockerFixture) -> None:
    env_set = EnvConfigSet(mocker.create_autospec(Config), Section("a", "b"), "b")
    env_set.loaders.insert(0, MemoryLoader(set_env=1))
    with pytest.raises(HandledError, match=r"failed to load b\.set_env: set_env expected str.*got int: 1"):
        assert env_set["set_env"]


@pytest.mark.parametrize(
    ("args", "work_dir"),
    [
        pytest.param(["--workdir", "a"], "a", id="flag"),
        pytest.param([], "b", id="from-config"),
    ],
)
def test_config_work_dir(tox_project: ToxProjectCreator, args: list[str], work_dir: str) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[tox]\ntoxworkdir=b"})
    result: Final[ToxRunOutcome] = project.run("c", *args)
    expected: Final[Path] = project.path / work_dir
    assert expected == result.state.conf.core["work_dir"]


@pytest.mark.parametrize(
    ("key", "path"),
    [
        pytest.param("tox_root", "r", id="root"),
        pytest.param("work_dir", "r/w", id="work"),
        pytest.param("temp_dir", "r/t", id="temp"),
    ],
)
def test_config_core_dirs_are_relative_to_conf(tox_project: ToxProjectCreator, key: str, path: str) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[tox]\ntox_root=r\nwork_dir=w\ntemp_dir=t"})
    result: Final[ToxRunOutcome] = project.run("c", "--core", "-c", project.path.name, from_cwd=project.path.parent)
    result.assert_success()
    assert result.state.conf.core[key] == project.path / path


@pytest.mark.parametrize(
    ("args", "cwd", "expected", "files"),
    [
        pytest.param(("-c", "{name}/tox.ini"), "", "{name}/tox.ini", {"tox.ini": "[tox]"}, id="conf-file"),
        pytest.param(("-c", "{name}"), "", "{name}/tox.ini", {"tox.ini": "[tox]"}, id="conf-dir"),
        pytest.param(("--root", "{name}"), "", "{name}/tox.ini", {}, id="root-no-conf"),
        pytest.param(
            ("-c", "../{name}/tox.ini"), "sib", "sib/../{name}/tox.ini", {"tox.ini": "[tox]"}, id="sibling-dir"
        ),
    ],
)
def test_config_file_path_is_absolute(
    tox_project: ToxProjectCreator, args: tuple[str, str], cwd: str, expected: str, files: dict[str, str]
) -> None:
    project: Final[ToxProject] = tox_project(files)
    name: Final[str] = project.path.name
    (start := project.path.parent / cwd).mkdir(exist_ok=True)
    result: Final[ToxRunOutcome] = project.run("c", "--core", *(arg.format(name=name) for arg in args), from_cwd=start)
    result.assert_success()
    config_file_path: Final[Path] = result.state.conf.core["config_file_path"]
    assert config_file_path == project.path.parent / expected.format(name=name)
    assert config_file_path.resolve() == project.path / "tox.ini"


def test_config_file_path_is_absolute_from_env(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project: Final[ToxProject] = tox_project({"tox.ini": "[tox]"})
    monkeypatch.setenv("TOX_CONFIG_FILE", f"{project.path.name}/tox.ini")
    result: Final[ToxRunOutcome] = project.run("c", "--core", from_cwd=project.path.parent)
    result.assert_success()
    assert result.state.conf.core["config_file_path"] == project.path / "tox.ini"


def test_config_work_dir_substitutions(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tox_project({"tox.toml": 'work_dir = "{home}/.local/state/tox/{tox_root_name}"'})
    home = project.path.parent / "home"
    for var in ("HOME", "USERPROFILE"):  # Path.home() reads HOME on POSIX, USERPROFILE on Windows
        monkeypatch.setenv(var, str(home))
    result = project.run("c")
    assert result.state.conf.core["work_dir"] == home / ".local" / "state" / "tox" / project.path.name


def test_config_work_dir_substitutions_cli_override(tox_project: ToxProjectCreator) -> None:
    project = tox_project({"tox.toml": 'work_dir = "{home}/.local/state/tox/{tox_root_name}"'})
    result = project.run("c", "--workdir", str(project.path / "wd"))
    assert result.state.conf.core["work_dir"] == project.path / "wd"
