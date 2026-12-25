from __future__ import annotations

import sys
from functools import partial
from io import StringIO
from typing import TYPE_CHECKING, Final

import argcomplete
import pytest

from tox.config.cli.parse import get_options

if TYPE_CHECKING:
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
        pytest.param("tox run --conf| {project}/tox.ini -e py", 1, None, id="cursor-after-conf"),
        pytest.param("tox run --roo|t {project} -e py", 1, None, id="cursor-in-root"),
        pytest.param("tox run |--conf={project}/tox.ini -e py", 1, None, id="cursor-before-conf"),
        pytest.param("tox run |-c{project}/tox.ini -e py", 1, None, id="cursor-before-short-conf"),
        pytest.param("tox run -e py --| -c {project}/tox.ini", 1, "cwd", id="cursor-on-posargs"),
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
    typed_line, _, suffix = line.format(project=(tmp_path / "project").as_posix()).partition("|")
    monkeypatch.setenv("_ARGCOMPLETE", str(skip))
    monkeypatch.setenv("COMP_LINE", typed_line + (suffix or "ignored-as-after-cursor"))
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


def test_argcomplete_missing_exits_on_completion_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "argcomplete", None)
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", "tox list ")
    monkeypatch.setenv("COMP_POINT", "9")

    with pytest.raises(SystemExit) as outcome:
        get_options()

    assert outcome.value.code == 0


@pytest.mark.parametrize(("point", "skip"), [("invalid", "1"), ("9", "invalid"), ("-1", "1"), ("9", "-1")])
def test_argcomplete_invalid_position_exits(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, point: str, skip: str
) -> None:
    mocker.patch.object(argcomplete, "autocomplete", autospec=True)
    monkeypatch.setenv("_ARGCOMPLETE", skip)
    monkeypatch.setenv("COMP_LINE", "tox list ")
    monkeypatch.setenv("COMP_POINT", point)

    with pytest.raises(SystemExit) as outcome:
        get_options()

    assert outcome.value.code == 0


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


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param("tox -c project/tox.ini -e |", {"ALL", "py311", "lint"}, id="before-cursor"),
        pytest.param("tox run -e | -c project/tox.ini", {"ALL", "py311", "lint"}, id="after-cursor"),
        pytest.param("tox run -e p|y --conf=project/tox.ini", {"py311"}, id="inside-env"),
        pytest.param("tox run -e | -- -c project/tox.ini", {"ALL", "cwd"}, id="after-posargs"),
        pytest.param("tox -c ~/project/tox.ini -e |", {"ALL", "py311", "lint"}, id="home"),
        pytest.param('tox run -e | -c "${PROJECT}/tox.ini"', {"ALL", "py311", "lint"}, id="variable"),
        pytest.param("tox run -e | -c '$PROJECT/tox.ini'", set(), id="literal-variable"),
        pytest.param("tox run -e | -c ${PROJECT:-project}/tox.ini", set(), id="shell-expression"),
    ],
)
def test_argcomplete_environment_candidates_from_typed_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, command: str, expected: set[str]
) -> None:
    (tmp_path / "tox.ini").write_text("[tox]\nenv_list = cwd\n")
    config: Final[Path] = tmp_path / "project" / "tox.ini"
    config.parent.mkdir()
    config.write_text("[tox]\nenv_list = py311,lint\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", tmp_path.as_posix())
    monkeypatch.setenv("USERPROFILE", tmp_path.as_posix())
    monkeypatch.setenv("PROJECT", config.parent.as_posix())
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", command.replace("|", ""))
    monkeypatch.setenv("COMP_POINT", str(command.index("|")))
    monkeypatch.setenv("_ARGCOMPLETE_SUPPRESS_SPACE", "1")

    output = StringIO()
    finder = argcomplete.CompletionFinder()
    # The shell reserves descriptor 9 for debugging. Pytest can own it during capture.
    mocker.patch.object(finder, "_init_debug_stream", autospec=True)
    mocker.patch.object(
        argcomplete,
        "autocomplete",
        autospec=True,
        side_effect=partial(finder, exit_method=sys.exit, output_stream=output),
    )

    with pytest.raises(SystemExit) as outcome:
        get_options()

    assert outcome.value.code == 0
    assert set(output.getvalue().splitlines()) == expected
