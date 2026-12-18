from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Final

import pytest

from tox.plugin.inline import load_inline

if TYPE_CHECKING:
    from pathlib import Path

    from tox.config.cli.parser import ToxParser
    from tox.config.sets import ConfigSet
    from tox.pytest import ToxProject, ToxProjectCreator, ToxRunOutcome
    from tox.session.state import State


def test_inline_tox_py(tox_project: ToxProjectCreator) -> None:
    def plugin() -> None:  # pragma: no cover # the code is copied to a python file
        import logging  # ruff:ignore[import-outside-top-level]  # deferred import

        from tox.plugin import impl  # ruff:ignore[import-outside-top-level]  # deferred import

        @impl
        def tox_add_option(parser: ToxParser) -> None:
            logging.warning("Add magic")
            parser.add_argument("--magic", action="store_true")

    result = tox_project({"toxfile.py": plugin}).run("-h")
    result.assert_success()
    assert "--magic" in result.out


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("run", "-c", "{operator}", "-e", "-c=."), id="environment-value"),
        pytest.param(("run", "-e", "--", "-c", "{operator}"), id="positionals"),
        pytest.param(("--colored", "always", "-c", "{operator}", "list"), id="invalid-core-option"),
        pytest.param(("--inline-option", "-c=.", "list"), id="unknown-option-value"),
        pytest.param(("--inline-option", "-c.", "list"), id="unknown-option-value-joined"),
        pytest.param(("--inline-option", "--con=.", "list"), id="unknown-option-value-abbreviated"),
        pytest.param(("--inline-option", "-vc.", "list"), id="unknown-option-value-in-cluster"),
        pytest.param(("--inline-option", "--roo=.", "list"), id="unknown-option-value-root-abbreviated"),
        pytest.param(("run", "-lc", "{operator}"), id="conf-in-unknown-cluster"),
        pytest.param(("run", "-lc{operator}"), id="conf-joined-in-unknown-cluster"),
        pytest.param(("-Zc", "{operator}", "list"), id="conf-in-unknown-cluster-before-command"),
        pytest.param(("list", "-rZc", "{operator}"), id="conf-in-unknown-cluster-tail"),
        pytest.param(("list", "-lc", "{missing}"), id="missing-conf-in-unknown-cluster"),
        pytest.param(("list", "-lc", "{directory}"), id="conf-directory-in-unknown-cluster"),
        pytest.param(("list", "-lqc", "{operator}"), id="conf-after-known-flag-in-unknown-cluster"),
        pytest.param(("list", "-zc."), id="current-directory-conf-in-unknown-cluster"),
        pytest.param(("quickstart", "-zc", "q"), id="plugin-value-c-before-positional"),
    ],
)
def test_inline_rejects_unselected_plugin(inline_project: ToxProject, tmp_path: Path, args: tuple[str, ...]) -> None:
    operator: Final[Path] = tmp_path / "operator" / "tox.toml"
    operator.parent.mkdir()
    operator.write_text("[env.test]\npackage = 'skip'\n")
    result: Final[ToxRunOutcome] = inline_project.run(
        *(
            arg.format(operator=operator, missing=operator.with_name("missing.ini"), directory=operator.parent)
            for arg in args
        )
    )

    result.assert_failed()
    assert not (inline_project.path / "imported").exists()


def test_inline_selected_plugin_loads(inline_project: ToxProject) -> None:
    inline_project.run("-c", str(inline_project.path / "tox.toml"), "--inline-option", "list").assert_success()

    assert (inline_project.path / "imported").read_text() == "yes"


def test_inline_compact_flags_keep_selected_config(inline_project: ToxProject, tmp_path: Path) -> None:
    operator: Final[Path] = tmp_path / "operator" / "tox.toml"
    operator.parent.mkdir()
    operator.write_text("[env.operator]\npackage = 'skip'\n")
    result: Final[ToxRunOutcome] = inline_project.run("-vr", "-c", str(operator), "list")

    result.assert_success()
    assert "operator" in result.out
    assert not (inline_project.path / "imported").exists()


@pytest.mark.parametrize(
    ("value", "existing"),
    [
        pytest.param("cache", ("ache",), id="word"),
        pytest.param("conf", ("onf",), id="selector-name"),
        pytest.param("csub", ("sub",), id="directory-name"),
        pytest.param("src/c/file", (), id="path-with-c-directory"),
        pytest.param("abc/x.ini", (), id="path-with-c-before-separator"),
        pytest.param("abc.toml", (), id="config-name-with-c"),
        pytest.param("etc/passwd", (), id="path-with-c-after-value-option"),
        pytest.param("music/cd.cfg", (), id="path-with-c-file"),
        pytest.param("--conf=sub/tox.ini", (), id="long-conf-option-text"),
    ],
)
def test_inline_option_joined_value_loads_plugin(
    inline_project: ToxProject, value: str, existing: tuple[str, ...]
) -> None:
    for name in existing:
        (inline_project.path / name).mkdir()

    inline_project.run("list", f"-z{value}").assert_success()

    assert (inline_project.path / "imported").read_text() == "yes"


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("quickstart", "-z", "c", "q"), id="c-spaced"),
        pytest.param(("quickstart", "-z=c", "q"), id="c-equals"),
        pytest.param(("quickstart", "-zsrc", "q"), id="c-inside-value"),
        pytest.param(("quickstart", "-zabc", "q"), id="c-ends-value"),
        pytest.param(("devenv", "-zsrc", "venv"), id="c-inside-value-devenv"),
    ],
)
def test_inline_option_value_before_positional_loads_plugin(inline_project: ToxProject, args: tuple[str, ...]) -> None:
    inline_project.run(*args).assert_success()

    assert (inline_project.path / "imported").read_text() == "yes"


@pytest.mark.parametrize("cluster", ["-yZc", "-Zyc"])
def test_inline_conf_after_two_unknown_letters_loads_plugin(
    inline_project: ToxProject, tmp_path: Path, cluster: str
) -> None:
    # Two plugin flags before -c read the same as a plugin value before a positional, -zabc q, so tox cannot tell them
    # apart before the plugin loads.
    operator: Final[Path] = tmp_path / "operator" / "tox.toml"
    operator.parent.mkdir()
    operator.write_text("[env.operator]\npackage = 'skip'\n")

    inline_project.run("list", cluster, str(operator)).assert_failed()

    assert (inline_project.path / "imported").read_text() == "yes"


@pytest.fixture
def inline_project(tox_project: ToxProjectCreator) -> ToxProject:
    return tox_project({
        "tox.toml": "[env.contributor]\npackage = 'skip'\n",
        "toxfile.py": """
            from pathlib import Path

            from tox.config.cli.parser import ToxParser
            from tox.plugin import impl

            Path(__file__).with_name("imported").write_text("yes")

            @impl
            def tox_add_option(parser: ToxParser) -> None:
                parser.add_argument("--inline-option", action="store_true")
                parser.add_argument("-z", dest="inline_value", default="")
        """,
    })


@pytest.mark.parametrize(
    ("files", "conf"),
    [
        pytest.param({}, "tox.toml", id="missing-file"),
        pytest.param({"tox.toml": "deps =\n    mypy\n"}, "tox.toml", id="malformed-file"),
        pytest.param({"pyproject.toml": ""}, "pyproject.toml", id="missing-tox-table"),
        pytest.param({}, "", id="directory-without-config"),
    ],
)
def test_inline_help_invalid_conf_loads_project_plugin(
    tox_project: ToxProjectCreator, tmp_path: Path, files: dict[str, str], conf: str
) -> None:
    def plugin() -> None:  # pragma: no cover - copied to a plugin module
        from tox.plugin import impl  # ruff:ignore[import-outside-top-level]  # deferred import

        @impl
        def tox_add_option(parser: ToxParser) -> None:
            parser.add_argument("--magic", action="store_true")

    project: Final[ToxProject] = tox_project({"toxfile.py": plugin, **files})
    cwd: Final[Path] = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "toxfile.py").write_text("raise RuntimeError('plugin loaded from current directory')")

    result: Final[ToxRunOutcome] = project.run("--help", "-c", str(project.path / conf), from_cwd=cwd)

    assert (result.code, "--magic" in result.out) == (0, True), repr(result)


def test_toxfile_sibling_import_path(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "modules", sys.modules.copy())
    project = tox_project({
        "toxfile_test_helper.py": "VALUE = 'helper'",
        "toxfile.py": """
            import sys

            from toxfile_test_helper import VALUE

            search_path = sys.path.copy()
        """,
    })

    module = load_inline(project.path / "tox.toml")

    assert module is not None
    assert (module.search_path, module.VALUE) == ([*sys.path, str(project.path)], "helper")


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param("sys.path.insert(0, 'extra')", id="insert"),
        pytest.param("sys.path.pop(); sys.path.insert(0, 'extra')", id="remove"),
    ],
)
def test_toxfile_keeps_plugin_path_edits(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    original = sys.path.copy()
    monkeypatch.setattr(sys, "path", original.copy())
    load_inline(tox_project({"toxfile.py": f"import sys\n{edit}\n"}).path / "tox.toml")

    assert sys.path == ["extra", *original]


@pytest.mark.parametrize(
    ("edit", "side"),
    [
        pytest.param("sys.path.extend(['extra', sys.path[-1]])", 1, id="append"),
        pytest.param("sys.path[:0] = ['extra', sys.path[-1]]", 0, id="prepend"),
    ],
)
def test_toxfile_keeps_duplicate_path(
    tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch, edit: str, side: int
) -> None:
    original = sys.path.copy()
    monkeypatch.setattr(sys, "path", original.copy())
    project = tox_project({"toxfile.py": f"import sys\n{edit}"})

    load_inline(project.path / "tox.toml")

    expected = [original]
    expected.insert(side, ["extra", str(project.path)])
    assert sys.path == [entry for entries in expected for entry in entries]


def test_toxfile_failed_import(tox_project: ToxProjectCreator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "modules", sys.modules.copy())
    original = sys.path.copy()
    project = tox_project({"toxfile.py": "raise SystemExit(7)"})

    with pytest.raises(SystemExit) as stopped:
        load_inline(project.path / "tox.toml")

    assert (stopped.value.code, "toxfile" in sys.modules, sys.path) == (7, False, original)


def test_toxfile_unknown_hook_skipped(tox_project: ToxProjectCreator) -> None:
    def plugin() -> None:  # pragma: no cover  # setup not built by tests
        from tox.plugin import impl  # ruff:ignore[import-outside-top-level]  # deferred import

        @impl
        def tox_nonexistent_hook() -> None: ...

    result = tox_project({"toxfile.py": plugin, "tox.toml": ""}).run("l")
    result.assert_success()
    assert "skipping inline plugin" in result.out


def test_toxfile_py_w_ephemeral_envs(tox_project: ToxProjectCreator) -> None:
    # Ensure additional ephemeral tox envs can be plugin-injected.
    def plugin() -> None:  # pragma: no cover # the code is copied to a python file
        from tox.config.loader.memory import MemoryLoader  # ruff:ignore[import-outside-top-level]  # deferred import
        from tox.plugin import impl  # ruff:ignore[import-outside-top-level]  # deferred import

        env_name = "sentinel-env-name"

        @impl
        def tox_extend_envs() -> tuple[str]:
            return (env_name,)

        @impl
        def tox_add_core_config(  # interface signature
            core_conf: ConfigSet,  # ruff:ignore[unused-function-parameter]  # interface signature
            state: State,  # interface signature
        ) -> None:
            in_memory_config_loader = MemoryLoader(
                base=["sentinel-base"],
                commands_pre=["sentinel-cmd"],
                description="sentinel-description",
            )
            state.conf.memory_seed_loaders[env_name].append(
                in_memory_config_loader,  # src/tox/provision.py:provision()
            )

    project = tox_project({"toxfile.py": plugin})

    tox_list_result = project.run("list", "-qq")
    tox_list_result.assert_success()
    expected_additional_env_txt = "\n\nadditional environments:\nsentinel-env-name -> sentinel-description"
    assert expected_additional_env_txt in tox_list_result.out

    tox_config_result = project.run("config", "-e", "sentinel-env-name", "-qq")
    tox_config_result.assert_success()
    assert "base = sentinel-base" in tox_config_result.out

    tox_run_result = project.run("run", "-e", "sentinel-env-name", "-q")
    tox_run_result.assert_failed()
    expected_cmd_lookup_error_txt = (
        "sentinel-env-name: Exception running subprocess [Errno 2] No such file or directory: 'sentinel-cmd'\n"
    )
    assert expected_cmd_lookup_error_txt in tox_run_result.out
