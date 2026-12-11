from __future__ import annotations

import sys
from io import StringIO
from typing import TYPE_CHECKING, Final

import argcomplete
import pytest
from argcomplete import io as argcomplete_io

from tox.config.cli.parse import get_options
from tox.report import HandledError
from tox.util.typing_compat import override

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from pathlib import Path

    from pytest_mock import MockerFixture


def test_argcomplete_autocomplete_called(mocker: MockerFixture) -> None:
    mock_autocomplete = mocker.patch.object(argcomplete, "autocomplete", autospec=True)
    get_options("r")
    mock_autocomplete.assert_called_once()


def test_argcomplete_missing_does_not_break(mocker: MockerFixture) -> None:
    mocker.patch.dict("sys.modules", {"argcomplete": None})
    result = get_options("r")
    assert result.parsed is not None


@pytest.mark.plugin_test
@pytest.mark.parametrize(
    ("line", "skip", "inline_next_to"),
    [
        pytest.param("tox -c {project}/tox.ini -e ", 1, "project", id="conf"),
        pytest.param("tox --conf={project}/tox.ini r -e ", 1, "project", id="conf-equals"),
        pytest.param("tox --conf={project}/tox.ini ", 1, "project", id="conf-equals-complete"),
        pytest.param("tox -c{project}/tox.ini -e ", 1, "project", id="conf-attached"),
        pytest.param("tox -c{project}/tox.ini ", 1, "project", id="conf-attached-complete"),
        pytest.param("tox -c '{project}/tox.ini' -", 1, "project", id="conf-quoted"),
        pytest.param("python -m tox -c {project}/tox.ini ", 3, "project", id="conf-python-m"),
        pytest.param("tox -c ", 1, None, id="conf-no-value"),
        pytest.param("tox -c {project}/to", 1, None, id="conf-partial-value"),
        pytest.param("tox --conf={project}/to", 1, None, id="conf-equals-partial-value"),
        pytest.param("tox -c{project}/to", 1, None, id="conf-attached-partial-value"),
        pytest.param("tox -c {project}/missing.ini -e ", 1, None, id="conf-missing"),
        pytest.param("tox --root ", 1, None, id="root-no-value"),
        pytest.param("tox --colored=bad ", 1, None, id="invalid-complete-value"),
        pytest.param("tox --colored=bad", 1, None, id="invalid-current-value"),
        pytest.param("tox --colored bad", 1, None, id="invalid-current-separate-value"),
        pytest.param("tox ", 1, "cwd", id="nothing"),
        pytest.param("tox --co", 1, "cwd", id="partial-option"),
        pytest.param("tox r -e ", 1, "cwd", id="env"),
        pytest.param("tox r -e a -- -c ", 1, "cwd", id="conf-within-posargs"),
    ],
)
def test_argcomplete_project_from_typed_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    line: str,
    skip: int,
    inline_next_to: str | None,
) -> None:
    for name in ("project", "cwd"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "tox.ini").write_text("")
        (tmp_path / name / "toxfile.py").write_text(
            "from pathlib import Path\nPath(__file__).with_name('loaded').write_text('loaded')\n"
        )
    monkeypatch.chdir(tmp_path / "cwd")
    typed_line: Final[str] = line.format(project=(tmp_path / "project").as_posix())
    monkeypatch.setenv("_ARGCOMPLETE", str(skip))
    monkeypatch.setenv("COMP_LINE", f"{typed_line}ignored-as-after-cursor")
    monkeypatch.setenv("COMP_POINT", str(len(typed_line)))
    mocker.patch.object(argcomplete, "autocomplete", autospec=True, side_effect=SystemExit(0))

    with pytest.raises(SystemExit):
        get_options()

    assert (tmp_path / "project" / "loaded").exists() is (inline_next_to == "project")
    assert (tmp_path / "cwd" / "loaded").exists() is (inline_next_to == "cwd")


@pytest.mark.parametrize(
    ("arguments", "additional_configs"),
    [
        pytest.param("--conf='{project}/tox.ini' --", ("tox.ini",), id="long-conf"),
        pytest.param("-c='{project}/tox.ini' --e", ("tox.ini",), id="short-conf"),
        pytest.param("-c'{project}/tox.ini' --e", ("tox.ini",), id="attached-conf"),
        pytest.param("--root='{project}' --", (), id="root"),
        pytest.param("--conf '{project}/tox.ini' --", ("tox.ini",), id="separate-conf"),
        pytest.param("--conf='{project}/tox.ini' -v", ("tox.ini",), id="current-short-option"),
    ],
)
def test_argcomplete_keeps_completed_project_option(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    arguments: str,
    additional_configs: tuple[str, ...],
) -> None:
    config = tmp_path / "selected project" / "tox.ini"
    config.parent.mkdir()
    config.touch()
    for relative in additional_configs:
        (tmp_path / relative).touch()
    monkeypatch.chdir(tmp_path)
    line = f"tox {arguments.format(project=config.parent.as_posix())}"
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", line)
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    mocker.patch.object(argcomplete, "autocomplete", autospec=True)

    source = get_options().source

    assert source.path == config


def test_argcomplete_missing_ignores_completion_request(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
    mocker.patch.dict("sys.modules", {"argcomplete": None})
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    assert get_options("r").parsed.command == "r"


@pytest.mark.plugin_test
def test_argcomplete_without_line_exits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "toxfile.py").write_text("from pathlib import Path\nPath(__file__).with_name('loaded').touch()\n")
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.delenv("COMP_LINE", raising=False)

    with pytest.raises(SystemExit) as outcome:
        get_options()

    assert outcome.value.code == 0
    assert not (tmp_path / "loaded").exists()


def test_argcomplete_environment_candidates_from_typed_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    (tmp_path / "tox.ini").write_text("[tox]\nenv_list = cwd\n")
    config: Final[Path] = tmp_path / "project" / "tox.ini"
    config.parent.mkdir()
    config.write_text("[tox]\nenv_list = py311,lint\n")
    monkeypatch.chdir(tmp_path)
    line: Final[str] = f"tox -c {config.as_posix()} -e "
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", line)
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    output: Final[StringIO] = StringIO()

    def complete(parser: ArgumentParser) -> None:
        argcomplete.CompletionFinder()(parser, exit_method=sys.exit, output_stream=output)

    mocker.patch.object(argcomplete, "autocomplete", autospec=True, side_effect=complete)

    with pytest.raises(SystemExit) as outcome:
        get_options()

    assert outcome.value.code == 0
    assert set(output.getvalue().split("\v")) == {"ALL", "py311", "lint"}


class _CompletionFinder(argcomplete.CompletionFinder):
    @override
    def _init_debug_stream(self) -> None:
        # The base method does os.fdopen(9). Pytest may keep the saved stderr on that descriptor, and replacing the
        # stream closes it, which kills the process with "lost sys.stderr" on the next test.
        stream = argcomplete_io.debug_stream
        if stream is not None and not getattr(stream, "closed", False):
            return
        argcomplete_io.debug_stream = StringIO()


def _completion_candidates(monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, line: str) -> set[str]:
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", f"{line}ignored-as-after-cursor")
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    output: Final[StringIO] = StringIO()

    def complete(parser: ArgumentParser) -> None:
        _CompletionFinder()(parser, exit_method=sys.exit, output_stream=output)

    mocker.patch.object(argcomplete, "autocomplete", autospec=True, side_effect=complete)
    with pytest.raises(SystemExit) as outcome:
        get_options()
    assert outcome.value.code == 0
    return {item for item in output.getvalue().split("\v") if item}


def _write_listed_envs(directory: Path, env_list: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tox.ini").write_text(f"[tox]\nenv_list = {env_list}\n")


def _write_marker_plugin(directory: Path, marker: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "toxfile.py").write_text(
        f"from pathlib import Path\nPath(__file__).with_name({marker!r}).write_text('loaded')\n"
    )


@pytest.mark.parametrize(
    "line",
    [
        pytest.param("tox -c ~/p/tox.ini -e ", id="tilde"),
        pytest.param("tox -c $HOME/p/tox.ini -e ", id="home-var"),
        pytest.param("tox --conf=~/p/tox.ini -e ", id="conf-equals-tilde"),
        pytest.param("tox -c~/p/tox.ini -e ", id="conf-attached-tilde"),
    ],
)
def test_argcomplete_expands_tilde_and_env_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    line: str,
) -> None:
    home: Final[Path] = tmp_path / "home"
    _write_listed_envs(home / "p", "alpha, beta")
    cwd: Final[Path] = tmp_path / "cwd"
    _write_listed_envs(cwd, "here")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("HOME", home.as_posix())

    assert _completion_candidates(monkeypatch, mocker, line) == {"ALL", "alpha", "beta"}


@pytest.mark.plugin_test
def test_argcomplete_tilde_config_skips_literal_tilde_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    home: Final[Path] = tmp_path / "home"
    project: Final[Path] = home / "p"
    _write_listed_envs(project, "alpha, beta")
    _write_marker_plugin(project, "loaded-home")
    cwd: Final[Path] = tmp_path / "cwd"
    literal: Final[Path] = cwd / "~" / "p"
    _write_listed_envs(literal, "from-tilde-dir")
    _write_marker_plugin(literal, "loaded-tilde")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("HOME", home.as_posix())

    assert _completion_candidates(monkeypatch, mocker, "tox -c ~/p/tox.ini -e ") == {"ALL", "alpha", "beta"}
    assert (project / "loaded-home").is_file()
    assert not (literal / "loaded-tilde").exists()


@pytest.mark.plugin_test
def test_argcomplete_unexpanded_variable_discovers_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    cwd: Final[Path] = tmp_path / "cwd"
    _write_listed_envs(cwd, "here")
    literal: Final[Path] = cwd / "$NO_SUCH_TOX_VAR" / "p"
    _write_listed_envs(literal, "literal-dollar")
    _write_marker_plugin(literal, "loaded-literal")
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("NO_SUCH_TOX_VAR", raising=False)

    assert _completion_candidates(monkeypatch, mocker, "tox -c $NO_SUCH_TOX_VAR/p/tox.ini -e ") == set()
    assert not (literal / "loaded-literal").exists()


@pytest.mark.plugin_test
def test_argcomplete_expands_tilde_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
    home: Final[Path] = tmp_path / "home"
    project: Final[Path] = home / "proj"
    _write_marker_plugin(project, "loaded-home-root")
    cwd: Final[Path] = tmp_path / "cwd"
    literal: Final[Path] = cwd / "~" / "proj"
    _write_marker_plugin(literal, "loaded-literal-root")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("HOME", home.as_posix())

    monkeypatch.setenv("_ARGCOMPLETE", "1")
    line: Final[str] = "tox --root ~/proj -e "
    monkeypatch.setenv("COMP_LINE", f"{line}ignored-as-after-cursor")
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    mocker.patch.object(argcomplete, "autocomplete", autospec=True, side_effect=SystemExit(0))

    with pytest.raises(SystemExit):
        get_options()

    assert (project / "loaded-home-root").is_file()
    assert not (literal / "loaded-literal-root").exists()


def test_runtime_does_not_expand_tilde_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home: Final[Path] = tmp_path / "home"
    _write_listed_envs(home / "p", "alpha, beta")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", home.as_posix())
    monkeypatch.delenv("_ARGCOMPLETE", raising=False)

    with pytest.raises(HandledError, match="does not exist"):
        get_options("-c", "~/p/tox.ini")
