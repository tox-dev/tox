from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tox.pytest import ToxProject, ToxProjectCreator


@pytest.mark.parametrize(
    ("shell_env", "rc_file"),
    [
        pytest.param({"SHELL": "/usr/bin/fish"}, "~/.config/fish/config.fish", id="fish"),
        pytest.param({"SHELL": "/bin/bash"}, "~/.bashrc", id="bash"),
        pytest.param({"SHELL": "/bin/zsh"}, "~/.zshrc", id="zsh"),
        pytest.param({"SHELL": "/etc/profiles/per-user/bashir/bin/zsh"}, "~/.zshrc", id="zsh-shell-name-in-dir"),
        pytest.param({"SHELL": "/bin/sh"}, "~/.profile", id="sh"),
        pytest.param({"SHELL": "/bin/ksh"}, "~/.profile", id="ksh"),
        pytest.param({}, "~/.profile", id="unset"),
        pytest.param({"SHELL": "/bin/csh"}, "~/.cshrc", id="csh"),
        pytest.param({"SHELL": "/bin/tcsh"}, "~/.cshrc", id="tcsh"),
    ],
)
def test_man_rc_file(
    man_project: ToxProject, monkeypatch: pytest.MonkeyPatch, shell_env: dict[str, str], rc_file: str
) -> None:
    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items() if k != "SHELL"} | shell_env)

    assert f"To complete setup, add this to {rc_file}:" in man_project.run("man").out


def test_man_rc_file_tcshrc_when_present(man_project: ToxProject, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL", "/bin/tcsh")
    (Path.home() / ".tcshrc").touch()

    assert "To complete setup, add this to ~/.tcshrc:" in man_project.run("man").out


@pytest.mark.parametrize(
    ("shell", "export_line", "reload"),
    [
        pytest.param(
            "/usr/bin/fish",
            'set -x MANPATH "$HOME/.local/share/man:$MANPATH"',
            "source ~/.config/fish/config.fish",
            id="fish",
        ),
        pytest.param(
            "/bin/tcsh", 'setenv MANPATH "$HOME/.local/share/man:`printenv MANPATH`"', "source ~/.cshrc", id="tcsh"
        ),
        pytest.param("/bin/dash", 'export MANPATH="$HOME/.local/share/man:$MANPATH"', ". ~/.profile", id="dash"),
    ],
)
def test_man_shell_commands(
    man_project: ToxProject, monkeypatch: pytest.MonkeyPatch, shell: str, export_line: str, reload: str
) -> None:
    monkeypatch.setenv("SHELL", shell)

    assert f"  {export_line}\n\nThen restart your shell or run:\n  {reload}\n" in man_project.run("man").out


@pytest.fixture
def man_project(
    tox_project: ToxProjectCreator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> ToxProject:
    if sys.platform == "win32":
        pytest.skip("creating symlinks needs privileges on Windows")
    man_page: Final[Path] = tmp_path / "prefix" / "share" / "man" / "man1" / "tox.1"
    man_page.parent.mkdir(parents=True)
    man_page.touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "prefix"))
    (home := tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MANPATH", raising=False)
    mocker.patch(
        "tox.session.cmd.man.subprocess.run",
        autospec=True,
        return_value=subprocess.CompletedProcess(args=["man", "tox"], returncode=16),
    )
    return tox_project({"tox.toml": ""})


@pytest.mark.parametrize(
    ("manpath_kind", "expected_included"),
    [
        pytest.param("exact", True, id="exact"),
        pytest.param("trailing-sep", True, id="trailing-sep"),
        pytest.param("multiple", True, id="multiple-entries"),
        pytest.param("tilde", True, id="tilde"),
        pytest.param("sibling-prefix", False, id="sibling-prefix"),
        pytest.param("empty", False, id="empty"),
    ],
)
def test_man_manpath_matching(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    manpath_kind: str,
    expected_included: bool,
) -> None:
    man_page: Final[Path] = tmp_path / "prefix" / "share" / "man" / "man1" / "tox.1"
    man_page.parent.mkdir(parents=True)
    man_page.touch()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "prefix"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    man_dir = home / ".local" / "share" / "man"
    manpaths = {
        "exact": str(man_dir),
        "trailing-sep": f"{man_dir}{os.sep}",
        "multiple": f"{tmp_path / 'other'}{os.pathsep}{man_dir}",
        "tilde": "~/.local/share/man",
        "sibling-prefix": f"{man_dir}-backup",
        "empty": "",
    }
    monkeypatch.setenv("MANPATH", manpaths[manpath_kind])
    mocker.patch("tox.session.cmd.man._check_man_accessible", return_value=False)
    mocker.patch("tox.session.cmd.man._create_symlink", return_value=0)

    outcome = tox_project({"tox.toml": ""}).run("man")

    outcome.assert_success()
    if expected_included:
        assert "✓ MANPATH already includes ~/.local/share/man" in outcome.out
    else:
        assert "⚠ MANPATH does not include ~/.local/share/man" in outcome.out


def test_man_existing_symlink_through_symlinked_prefix(
    tox_project: ToxProjectCreator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    if sys.platform == "win32":
        pytest.skip("creating symlinks needs privileges on Windows")
    real_prefix = tmp_path / "real_prefix"
    man_page = real_prefix / "share" / "man" / "man1" / "tox.1"
    man_page.parent.mkdir(parents=True)
    man_page.touch()
    link_prefix = tmp_path / "link_prefix"
    link_prefix.symlink_to(real_prefix, target_is_directory=True)
    monkeypatch.setattr(sys, "prefix", str(link_prefix))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MANPATH", raising=False)
    mocker.patch("tox.session.cmd.man._check_man_accessible", return_value=False)

    project = tox_project({"tox.toml": ""})
    project.run("man").assert_success()
    second = project.run("man")
    second.assert_success()
    assert "✓ Symlink already exists:" in second.out
